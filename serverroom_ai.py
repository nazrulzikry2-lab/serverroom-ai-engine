import os
import time
import datetime
import requests
import pandas as pd
import numpy as np
import tensorflow as tf
from sklearn.ensemble import IsolationForest
import matplotlib.pyplot as plt
import firebase_admin
from firebase_admin import credentials, db
import schedule

# -------------------------------
# Configuration (from environment)
# -------------------------------
BOT_TOKEN = os.environ.get("BOT_TOKEN")
CHAT_ID = os.environ.get("CHAT_ID")
FIREBASE_DB_URL = os.environ.get("FIREBASE_DB_URL")

# thresholds / cooldowns
TEMP_THRESHOLD = float(os.environ.get("TEMP_THRESHOLD", 28))
GAS_THRESHOLD = float(os.environ.get("GAS_THRESHOLD", 1000))
MOTION_DETECTED = int(os.environ.get("MOTION_DETECTED", 1))
ALERT_COOLDOWN_MIN = int(os.environ.get("ALERT_COOLDOWN_MIN", 30))  # minutes

# -------------------------------
# Telegram helper
# -------------------------------
def send_telegram(msg, image_path=None):
    """Send text (and optional image) to Telegram chat."""
    if not BOT_TOKEN or not CHAT_ID:
        print("Telegram credentials missing (BOT_TOKEN or CHAT_ID). Skipping Telegram send.")
        return
    try:
        url_msg = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
        data = {"chat_id": CHAT_ID, "text": msg, "parse_mode": "HTML"}
        requests.post(url_msg, data=data, timeout=15)
    except Exception as e:
        print("Telegram text send error:", e)
    if image_path:
        try:
            url_photo = f"https://api.telegram.org/bot{BOT_TOKEN}/sendPhoto"
            files = {"photo": open(image_path, "rb")}
            requests.post(url_photo, data={"chat_id": CHAT_ID}, files=files, timeout=30)
        except Exception as e:
            print("Telegram photo send error:", e)

# -------------------------------
# Firebase init
# -------------------------------
cred_path = "serverroommonitoring-89511-firebase-adminsdk-fbsvc-f776c68ed4.json"
if not os.path.exists(cred_path):
    raise FileNotFoundError(f"Firebase key not found at {cred_path}. Upload your service account JSON with this filename.")

if not FIREBASE_DB_URL:
    raise ValueError("FIREBASE_DB_URL environment variable not set.")

cred = credentials.Certificate(cred_path)
firebase_admin.initialize_app(cred, {"databaseURL": FIREBASE_DB_URL})

# -------------------------------
# Data helpers
# -------------------------------
def get_sensor_data():
    """Fetch all records under /serverRoom/history and return a DataFrame sorted by timestamp."""
    ref = db.reference("/serverRoom/history")
    data = ref.get()
    if not data:
        return pd.DataFrame()
    # Firebase returns dict of dicts; transpose to rows
    df = pd.DataFrame(data).T
    # ensure expected columns exist
    if "timestamp" in df.columns:
        df["timestamp"] = pd.to_datetime(df["timestamp"])
    else:
        # if timestamps are keys, they are in index already after transpose
        try:
            df = df.reset_index().rename(columns={"index": "timestamp"})
            df["timestamp"] = pd.to_datetime(df["timestamp"])
        except Exception:
            pass
    for col in ["temperature", "gas", "motion"]:
        if col in df.columns:
            # coerce to numeric
            df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.dropna(subset=["timestamp"])
    df = df.sort_values("timestamp").reset_index(drop=True)
    return df

# -------------------------------
# AI model (simple Dense)
# -------------------------------
def train_model(df):
    X = np.arange(len(df)).reshape(-1,1)
    y = df["temperature"].values
    model = tf.keras.Sequential([
        tf.keras.layers.Dense(16, activation="relu", input_shape=(1,)),
        tf.keras.layers.Dense(8, activation="relu"),
        tf.keras.layers.Dense(1)
    ])
    model.compile(optimizer="adam", loss="mse")
    model.fit(X, y, epochs=30, verbose=0)
    return model

# -------------------------------
# Anomaly detection (lightweight)
# -------------------------------
def is_anomalous(latest, history):
    """Return True if latest reading is anomalous compared to recent history.
    Uses simple z-score check + threshold checks."""
    temp = latest.get("temperature")
    gas = latest.get("gas")
    # threshold check
    if temp is not None and temp > TEMP_THRESHOLD:
        return True, f"Temp > {TEMP_THRESHOLD}°C ({temp:.1f}°C)"
    if gas is not None and gas > GAS_THRESHOLD:
        return True, f"Gas > {GAS_THRESHOLD} ({int(gas)})"
    # z-score based on last N history
    if len(history) >= 10:
        temps = history["temperature"].dropna()
        if len(temps) >= 5:
            mean = temps.tail(30).mean()
            std = temps.tail(30).std()
            if std and abs(temp - mean) > 3 * std:
                return True, f"Temp z-score anomaly (val={temp:.1f}, mean={mean:.1f}, std={std:.2f})"
    return False, None

# -------------------------------
# Alert memory to avoid spam
# -------------------------------
last_alert_times = {
    "temperature": None,
    "gas": None,
    "motion": None,
    "anomaly": None
}

def can_send(alert_key):
    """Return True if enough time passed since last alert of this type."""
    now = datetime.datetime.utcnow()
    last = last_alert_times.get(alert_key)
    if last is None:
        return True
    elapsed = (now - last).total_seconds() / 60.0
    return elapsed >= ALERT_COOLDOWN_MIN

def mark_sent(alert_key):
    last_alert_times[alert_key] = datetime.datetime.utcnow()

# -------------------------------
# Main analysis & reporting
# -------------------------------
def run_forecast_and_report():
    df = get_sensor_data()
    if df.empty:
        print("No data available in Firebase.")
        return

    # latest reading
    latest = df.iloc[-1].to_dict()

    # anomaly check
    anomalous, reason = is_anomalous(latest, df)
    if anomalous and can_send("anomaly"):
        msg = (f"🚨 <b>Anomaly detected!</b>\n"
               f"🌡 Temp: {latest.get('temperature', 'N/A'):.1f}°C\n"
               f"💨 Gas: {int(latest.get('gas', 0))}\n"
               f"🕒 {latest.get('timestamp')}\n"
               f"📝 Reason: {reason}")
        send_telegram(msg)
        mark_sent("anomaly")

    # train model and forecast 5 steps (hours)
    try:
        model = train_model(df)
        X_future = np.arange(len(df), len(df) + 5).reshape(-1, 1)
        forecast = model.predict(X_future).flatten()
    except Exception as e:
        print("Model training/predict error:", e)
        return

    # daily summary stats
    avg_temp = df["temperature"].mean()
    max_temp = df["temperature"].max()
    min_temp = df["temperature"].min()
    avg_gas = df["gas"].mean() if "gas" in df.columns else None
    motion_count = int(df["motion"].sum()) if "motion" in df.columns else 0

    # build message
    msg = "<b>🌙 Daily Server Room Forecast Report</b>\n"
    msg += f"🗓 Date: {datetime.datetime.now().strftime('%Y-%m-%d %H:%M')}\n"
    msg += f"📊 Avg Temp: {avg_temp:.1f}°C | Max: {max_temp:.1f}°C | Min: {min_temp:.1f}°C\n"
    if avg_gas is not None:
        msg += f"💨 Avg Gas: {avg_gas:.0f}\n"
    msg += f"👣 Motion Count: {motion_count}\n"
    msg += "📈 Forecast (next 5 hours) attached below."

    # plot graph
    future_timestamps = pd.date_range(start=df["timestamp"].iloc[-1] + pd.Timedelta(hours=1), periods=5, freq="h")
    plt.figure(figsize=(10, 5))
    plt.plot(df["timestamp"], df["temperature"], label="Realtime Temp", color="blue")
    plt.plot(future_timestamps, forecast, linestyle="--", marker="o", color="red", label="Forecast Temp")
    plt.xlabel("Timestamp")
    plt.ylabel("Temperature (°C)")
    plt.title("Server Room Temperature - Forecast (5 hours)")
    plt.legend()
    plt.grid(True)
    plt.tight_layout()
    img_path = "/tmp/forecast.png"
    plt.savefig(img_path)
    plt.close()

    # send to telegram
    send_telegram(msg, image_path=img_path)

# -------------------------------
# Lightweight continuous anomaly watcher
# -------------------------------
def anomaly_watcher_loop():
    """Check latest reading every minute and send immediate alerts (if needed)."""
    df = get_sensor_data()
    if df.empty:
        return
    latest = df.iloc[-1].to_dict()
    anomalous, reason = is_anomalous(latest, df)
    if anomalous and can_send("anomaly"):
        msg = (f"🚨 <b>Anomaly detected (live)!</b>\n"
               f"🌡 Temp: {latest.get('temperature', 'N/A'):.1f}°C\n"
               f"💨 Gas: {int(latest.get('gas', 0))}\n"
               f"🕒 {latest.get('timestamp')}\n"
               f"📝 Reason: {reason}")
        send_telegram(msg)
        mark_sent("anomaly")

# -------------------------------
# Scheduler & main loop
# -------------------------------
# schedule daily forecast at 23:59 local time
schedule.every().day.at("23:59").do(run_forecast_and_report)

# also run anomaly watcher every 60 seconds
def periodic_tasks():
    try:
        anomaly_watcher_loop()
    except Exception as e:
        print("Error in anomaly watcher:", e)

# Start: inform admin
send_telegram("✅ Server AI deployed: will send daily forecast at 23:59 and watch anomalies live.")

# main loop
while True:
    schedule.run_pending()
    periodic_tasks()
    time.sleep(60)

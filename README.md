Server Room AI - Deploy Package
=================================

Files in this package:
- serverroom_ai.py     -> main script (daily forecast + realtime anomaly watcher)
- requirements.txt     -> pip dependencies
- README.md            -> this file
- serverroommonitoring-89511-firebase-adminsdk-fbsvc-f776c68ed4.json -> (upload your Firebase Service Account JSON)

Before deploying:
1. Put your Firebase service account JSON in the same folder and name it exactly:
   serverroommonitoring-89511-firebase-adminsdk-fbsvc-f776c68ed4.json

2. Set environment variables on your hosting platform (Render/PythonAnywhere/other):
   - BOT_TOKEN : Telegram Bot token from @BotFather
   - CHAT_ID   : Your Telegram chat id or group id (e.g. -100...)
   - FIREBASE_DB_URL : your Firebase Realtime Database URL
   Optional:
   - TEMP_THRESHOLD (default 28)
   - GAS_THRESHOLD  (default 1000)
   - ALERT_COOLDOWN_MIN (default 30)

Deploy on Render (quick):
- Create a new Web Service (or Worker) on Render
- Connect your repo or upload the files (serverroom_ai.py + requirements.txt + json)
- Set start command: `python serverroom_ai.py`
- Add environment variables in Render dashboard
- Deploy. The service will run continuously and send daily forecast at 23:59.

Security:
- Keep your Firebase service account JSON private.
- Use environment variables in cloud service; do NOT hard-code secrets.


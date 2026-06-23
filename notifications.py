"""
Notification Manager
====================
Writes trade events to a JSON file. A Hermes cron job reads and delivers to Telegram.
"""
import json
import os
import time

NOTIF_FILE = "pending_notifications.json"

def notify(event_type: str, message: str):
    """Append a notification event to the pending file."""
    notifs = []
    try:
        with open(NOTIF_FILE) as f:
            notifs = json.load(f)
    except:
        pass
    
    notifs.append({
        "time": time.strftime("%H:%M:%S %d/%m/%Y"),
        "type": event_type,
        "message": message
    })
    
    with open(NOTIF_FILE, "w") as f:
        json.dump(notifs, f)

def read_and_clear() -> list:
    """Read all pending notifications and clear the file."""
    notifs = []
    try:
        with open(NOTIF_FILE) as f:
            notifs = json.load(f)
        # Clear after read
        with open(NOTIF_FILE, "w") as f:
            json.dump([], f)
    except:
        pass
    return notifs

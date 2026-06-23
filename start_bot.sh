#!/bin/bash
set -e
BOT_DIR="/home/ubuntu/trading-bot"
PID_FILE="/tmp/trading_bot.pid"
LOG_FILE="${BOT_DIR}/logs/live_trading.log"
CONFIG="${BOT_DIR}/config.yaml"
mkdir -p "${BOT_DIR}/logs"
if [ -f "$PID_FILE" ]; then
    OLD_PID=$(cat "$PID_FILE")
    if kill -0 "$OLD_PID" 2>/dev/null; then
        kill "$OLD_PID" 2>/dev/null
        sleep 2
        kill -0 "$OLD_PID" 2>/dev/null && kill -9 "$OLD_PID" 2>/dev/null
    fi
    rm -f "$PID_FILE"
fi
pkill -f "python3.*bot\\.py.*config\\.yaml" 2>/dev/null || true
sleep 1
cd "$BOT_DIR"
setsid nohup /usr/bin/python3 -u bot.py "$CONFIG" >> "$LOG_FILE" 2>&1 </dev/null &
BOT_PID=$!
echo $BOT_PID > "$PID_FILE"
sleep 2
if kill -0 "$BOT_PID" 2>/dev/null; then
    echo "OK PID=$BOT_PID"
else
    echo "FAIL"
    tail -3 "$LOG_FILE"
    exit 1
fi

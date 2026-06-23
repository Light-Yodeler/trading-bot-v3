#!/bin/bash
# ============================================================
# stop_bot.sh — Stop trading bot gracefully
# ============================================================

PID_FILE="/tmp/trading_bot.pid"

if [ -f "$PID_FILE" ]; then
    PID=$(cat "$PID_FILE")
    echo "Stopping bot (PID $PID)..."
    kill "$PID" 2>/dev/null && echo "SIGTERM sent ✓"
    sleep 3
    if kill -0 "$PID" 2>/dev/null; then
        echo "Force killing..."
        kill -9 "$PID" 2>/dev/null
    fi
    rm -f "$PID_FILE"
else
    echo "No PID file found. Trying pkill..."
    pkill -f "python3.*bot\.py.*config\.yaml" 2>/dev/null && echo "Killed ✓" || echo "No bot process found"
fi

echo "Bot stopped."

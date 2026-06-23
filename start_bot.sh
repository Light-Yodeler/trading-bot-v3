#!/bin/bash
# ============================================================
# start_bot.sh — Start trading bot INDEPENDENT of Hermes session
# Uses setsid to create a new session so SIGTERM from Hermes
# won't kill the bot.
# ============================================================
set -e

BOT_DIR="/opt/data/trading-bot"
PID_FILE="/tmp/trading_bot.pid"
LOG_FILE="${BOT_DIR}/logs/live_trading.log"
VENV_PYTHON="/tmp/ccxt_env/bin/python3"
CONFIG="${BOT_DIR}/config.yaml"

# Kill existing bot if running
if [ -f "$PID_FILE" ]; then
    OLD_PID=$(cat "$PID_FILE")
    if kill -0 "$OLD_PID" 2>/dev/null; then
        echo "Killing existing bot (PID $OLD_PID)..."
        kill "$OLD_PID" 2>/dev/null
        sleep 2
        kill -0 "$OLD_PID" 2>/dev/null && kill -9 "$OLD_PID" 2>/dev/null
    fi
    rm -f "$PID_FILE"
fi

# Clean up any remaining bot processes
pkill -f "python3.*bot\.py.*config\.yaml" 2>/dev/null || true
sleep 1

cd "$BOT_DIR"

# Launch in NEW session via setsid — completely independent
# File descriptors closed (</dev/null) so Hermes can't signal us
setsid nohup "$VENV_PYTHON" -u bot.py "$CONFIG" >> "$LOG_FILE" 2>&1 </dev/null &

BOT_PID=$!
echo $BOT_PID > "$PID_FILE"

echo "✅ Bot started with PID $BOT_PID (session leader, independent)"
echo "   Log: $LOG_FILE"
echo "   PID file: $PID_FILE"

# Verify it started
sleep 2
if kill -0 "$BOT_PID" 2>/dev/null; then
    echo "   Status: RUNNING ✓"
else
    echo "   Status: FAILED ✗ — check log"
    cat "$LOG_FILE" | tail -5
    exit 1
fi

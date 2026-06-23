#!/usr/bin/env python3
"""Bacaan bot_state.json -> output notifikasi jika ada trade baru."""
import json
import os
from datetime import datetime

LOG_DIR = "/opt/data/trading-bot/logs"
STATE_FILE = os.path.join(LOG_DIR, "bot_state.json")
TRACKER_FILE = os.path.join(LOG_DIR, ".last_trade_count")

# Format notifikasi Telegram
EMOJI_BUY = "🟢"
EMOJI_SELL = "🔴"
EMOJI_TP = "💰"
EMOJI_SL = "🛑"
EMOJI_SWITCH = "🔄"
EMOJI_HIBERNATE = "💤"

def format_notification(trade):
    action = trade.get("action", "").lower()
    symbol = trade.get("symbol", "?")
    price = trade.get("price", 0)
    qty = trade.get("qty", 0)
    pnl = trade.get("pnl", 0)
    reason = trade.get("reason", "")
    ts = trade.get("timestamp", datetime.now().isoformat())

    emoji = {
        "buy": EMOJI_BUY,
        "sell": EMOJI_SELL,
        "tp": EMOJI_TP,
        "sl": EMOJI_SL,
        "switch": EMOJI_SWITCH,
        "hibernate": EMOJI_HIBERNATE,
    }.get(action, "ℹ️")

    lines = [
        f"━━━ {emoji} TRADE {action.upper()} {emoji} ━━━",
        f"• Pair: {symbol}",
        f"• Harga: ${price:.4f}",
    ]
    if qty:
        lines.append(f"• Qty: {qty:.6f}")
    if pnl:
        lines.append(f"• PnL: ${pnl:+.2f}")
    if reason:
        lines.append(f"• Alasan: {reason}")
    lines.append(f"• Waktu: {ts[:19]}")
    lines.append("━" * 30)
    return "\n".join(lines)

def main():
    if not os.path.exists(STATE_FILE):
        print(f"[DEBUG] State file belum ada: {STATE_FILE}")
        return

    with open(STATE_FILE) as f:
        state = json.load(f)

    trades = state.get("trades", [])
    current_count = len(trades)
    last_count = 0

    if os.path.exists(TRACKER_FILE):
        with open(TRACKER_FILE) as f:
            try:
                last_count = int(f.read().strip())
            except ValueError:
                last_count = 0

    # Update tracker
    with open(TRACKER_FILE, "w") as f:
        f.write(str(current_count))

    # Jika tidak ada perubahan
    if current_count <= last_count:
        return  # diam, tidak kirim notifikasi

    # Ada trade baru — kirim notifikasi
    new_trades = trades[last_count:]
    balance = state.get("balance", 0)
    total = balance + state.get("pos_qty", 0) * state.get("last_price", 0)
    total_str = f"\n\n📊 Total: ${total:.2f} | PnL: ${total - state.get('initial', 10):+.2f}"

    for trade in new_trades:
        msg = format_notification(trade)
        print(msg)

    print(total_str)

if __name__ == "__main__":
    main()

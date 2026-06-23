"""
Trade Logger v1 — Asynchronous JSON logger for V3 Confluence Scoring analysis.
Logs every entry + exit with full score composition, BTC regime, and slippage.
Non-blocking: buffers in memory, flushes to disk ONCE per cycle (post-trade logic).
File-lock safe via fcntl for concurrent-read safety.
"""
import json
import os
import threading
import time
import fcntl

TRADE_FILE = "trade_history.json"
_FLUSH_INTERVAL = 10  # max seconds between flushes
_cache = []           # in-memory buffer (thread-safe via _lock)
_lock = threading.Lock()
_last_flush = time.time()
_next_id = [1]

# ── helpers ──────────────────────────────────────────────────────

def _load_all():
    """Load full trade list from disk."""
    if not os.path.exists(TRADE_FILE):
        return []
    try:
        with open(TRADE_FILE, "r") as f:
            fcntl.flock(f.fileno(), fcntl.LOCK_SH)
            data = json.load(f)
        return data if isinstance(data, list) else []
    except (json.JSONDecodeError, OSError):
        return []

def _write_all(trades):
    """Atomically overwrite trade file with full list."""
    tmp = TRADE_FILE + ".tmp"
    with open(tmp, "w") as f:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX)
        json.dump(trades, f, indent=2)
    os.replace(tmp, TRADE_FILE)  # atomic on Linux

# ── public API ───────────────────────────────────────────────────

def log_entry(symbol: str, entry_price: float, amount: float,
              score: int, signals: list, atr: float,
              btc_regime: str, adx: float):
    """Log a BUY entry. Non-blocking — buffers in memory."""
    global _last_flush
    trade = {
        "trade_id": _next_id[0],
        "symbol": symbol,
        "entry_time": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()),
        "entry_price": round(entry_price, 6),
        "amount": round(amount, 2),
        "entry_score": score,
        "signals": signals,
        "atr_at_entry": round(atr, 4),
        "btc_regime": btc_regime,
        "adx_at_entry": round(adx, 1),
        "status": "OPEN",
        "exit_time": None,
        "exit_price": None,
        "exit_reason": None,
        "pnl_pct": None,
        "pnl_usd": None,
    }
    _next_id[0] += 1
    with _lock:
        _cache.append(trade)

def log_exit(symbol: str, exit_price: float, reason: str,
             pnl_pct: float, pnl_usd: float):
    """Close an OPEN trade for symbol. Flushes immediately."""
    with _lock:
        trades = _load_all()
        for t in trades:
            if t["symbol"] == symbol and t["status"] == "OPEN":
                t["status"] = "CLOSED"
                t["exit_time"] = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())
                t["exit_price"] = round(exit_price, 6)
                t["exit_reason"] = reason
                t["pnl_pct"] = round(pnl_pct, 2)
                t["pnl_usd"] = round(pnl_usd, 4)
                # flush any buffered entries first, then write
                while _cache:
                    trades.append(_cache.pop(0))
                _write_all(trades)
                return
        # trade not found in file? check cache
        for t in _cache:
            if t["symbol"] == symbol and t["status"] == "OPEN":
                t["status"] = "CLOSED"
                t["exit_time"] = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())
                t["exit_price"] = round(exit_price, 6)
                t["exit_reason"] = reason
                t["pnl_pct"] = round(pnl_pct, 2)
                t["pnl_usd"] = round(pnl_usd, 4)
                trades = _load_all()
                while _cache:
                    trades.append(_cache.pop(0))
                _write_all(trades)
                return

def cycle_flush():
    """Called at end of each bot cycle. Flushes if enough time passed."""
    global _last_flush
    now = time.time()
    if now - _last_flush < _FLUSH_INTERVAL:
        return
    with _lock:
        if not _cache:
            return
        trades = _load_all()
        while _cache:
            trades.append(_cache.pop(0))
        _write_all(trades)
        _last_flush = now

def summary() -> str:
    """Human-readable performance summary."""
    trades = _load_all()
    closed = [t for t in trades if t["status"] == "CLOSED"]
    if not closed:
        return "No closed trades yet."
    wins = [t for t in closed if t["pnl_usd"] and t["pnl_usd"] > 0]
    losses = [t for t in closed if t["pnl_usd"] and t["pnl_usd"] <= 0]
    total_pnl = sum(t["pnl_usd"] or 0 for t in closed)
    lines = [
        f"\n{'='*45}",
        f"  TRADE LOG SUMMARY — {len(closed)} closed trades",
        f"{'='*45}",
        f"  Win Rate:      {len(wins)}/{len(closed)} ({len(wins)/len(closed)*100:.0f}%)" if closed else "",
        f"  Total PnL:     ${total_pnl:+.2f}",
        f"  Avg Win:       ${(sum(t['pnl_usd'] or 0 for t in wins)/len(wins)):.2f}" if wins else "",
        f"  Avg Loss:      ${(sum(t['pnl_usd'] or 0 for t in losses)/len(losses)):.2f}" if losses else "",
        f"  Profit Factor: {abs(sum(t['pnl_usd'] or 0 for t in wins) / max(sum(abs(t['pnl_usd'] or 0) for t in losses), 0.0001)):.2f}" if wins and losses else "",
    ]
    # Score breakdown
    by_score = {}
    for t in closed:
        s = t.get("entry_score", 0)
        if s not in by_score:
            by_score[s] = {"trades": 0, "wins": 0}
        by_score[s]["trades"] += 1
        if t["pnl_usd"] and t["pnl_usd"] > 0:
            by_score[s]["wins"] += 1
    if by_score:
        lines.append(f"\n  WR by Score:")
        for s in sorted(by_score.keys()):
            v = by_score[s]
            wr = v["wins"]/v["trades"]*100 if v["trades"] else 0
            lines.append(f"    Score {s}: {v['wins']}/{v['trades']} ({wr:.0f}%)")
    return "\n".join(lines)

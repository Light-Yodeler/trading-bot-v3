# Hybrid Smart V3 — Trading Bot

**Automated crypto trading bot** for Tokocrypto exchange (Indonesia).  
Systemd-managed, production-grade architecture.

## Overview

- **Strategy:** Confluence scoring (min 3/6 signals) on 4H + 5M timeframe
- **Risk:** One bullet per target, R:R 1:4, max 2 positions, max 40% exposure
- **Exit:** Hard SL (-8%) → Trailing (+1%/-1%) → TP1 (+2%) → TP2 (+4%)
- **Entry filters:** ADX ≥ 20, EMA50 > EMA200, RSI < 55, volume confirmation
- **Security:** Spread monitor, BTC correlation filter, time filter (UTC), circuit breaker

## Requirements

- Python 3.10+
- ccxt, numpy, pandas, pyyaml
- Tokocrypto account + API keys

## Installation

```bash
git clone https://github.com/yourusername/trading-bot-v3.git
cd trading-bot-v3
python3 -m venv venv
source venv/bin/activate
pip install ccxt numpy pandas pyyaml
cp config.sample.yaml config.yaml
# Edit config.yaml with your API keys
```

## Systemd Setup (Production)

```bash
sudo cp trading-bot.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable trading-bot
sudo systemctl start trading-bot
sudo systemctl status trading-bot
```

## File Structure

| File | Purpose |
|---|---|
| `bot.py` | Main loop — cycle, entry, exit execution |
| `strategies.py` | Analysis — RSI, ADX, ATR, confluence scoring |
| `risk_manager.py` | Exposure, peak equity, loss cooldown |
| `toko_api.py` | Tokocrypto API wrapper |
| `notifications.py` | Trade event notifications |
| `config.sample.yaml` | Configuration template |
| `trading-bot.service` | systemd unit file |

## Strategy

### Hard Filters (must pass)
1. ADX > 20 (trend strength)
2. EMA50 > EMA200 (bullish trend)
3. Price < EMA50 × 1.01 (not extended)
4. RSI 30–55 (not overbought)
5. Volume > 1.0x average

### Confluence Scoring (min 3/6)
| Signal | Score |
|---|---|
| RSI < 45 (oversold) | +1 |
| Bullish divergence | +2 |
| Volume spike > 1.5x | +1 |
| Price > EMA9 | +1 |
| Reversal candle | +1 |

### Exit Priority
1. **Hard SL** — Market order, force fill (no checks)
2. **Trailing Stop** — +1% trigger, -1% trail
3. **TP1** — +2% profit (spread check)
4. **TP2** — +4% profit (spread check)

## Safety Systems

- **Spread monitor** — 0.3% threshold triggers freeze (entry only)
- **BTC correlation** — Blocks entry if BTC 1H < -2% or 5M < -1%
- **Time filter** — Skips 00:00–02:00 and 22:00–24:00 UTC
- **Circuit breaker** — Global shutdown on loss threshold
- **Graceful shutdown** — Saves positions on SIGTERM

## Notifications

Trade events delivered to Telegram every 60s via Hermes cron:
- 🟢 BUY | Amount: $3.50
- 🛑 HARD SL | PnL: -8.00% | Slippage: 1.85% (-$0.06)
- 🟡 Trailing active | Price: $0.2152
- 🔴 TRAILING STOP | PnL: +0.50%
- 🎯 TP2 HIT | PnL: +4.00%

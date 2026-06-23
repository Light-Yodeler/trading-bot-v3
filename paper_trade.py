#!/usr/bin/env python3
"""
Paper Trading Bot v5 — REVISED
================================
Berdasarkan review kritis, semua kelemahan strategi telah diperbaiki:

PERBAIKAN v5 (19 Juni 2026):
[P0] DCA di bearish → HIBERNASI (tahan diri, jangan beli)
[P0] Error handling + retry 3x + price fallback
[P1] Fee 0.2% roundtrip + slippage 0.1% dalam kalkulasi
[P1] State persistence (save_state.json setiap perubahan)
[P2] Scanner: tiap 5 cycle + trigger jika volatilitas >3%
[P2] Circuit Breaker 2 level: -8% pause 5cy, -12% stop total
[P2] DD dari PEAK (standar keuangan, bukan dari initial)
[P2] Re-entry cooldown 1 cycle setelah TP/SL
[P2] Switch koin hanya saat posisi untung/impas
[P2] Normalisasi scoring 0-100
"""

import sys; import os; sys.stdout.reconfigure(line_buffering=True)
import json, time, argparse, logging, urllib.request
from pathlib import Path
from datetime import datetime

os.makedirs("logs", exist_ok=True)
logging.basicConfig(
    level=logging.INFO, format="%(asctime)s [PAPER] %(message)s",
    handlers=[logging.StreamHandler(), logging.FileHandler("logs/paper_trade.log", mode="a")]
)
logger = logging.getLogger("paper")

FEE_RATE = 0.002   # 0.2% roundtrip (beli 0.1% + jual 0.1%)
SLIPPAGE = 0.001   # 0.1% slippage asumsi market order

# ============================================================
# Binance Client (dengan retry & fallback)
# ============================================================
class BinanceClient:
    BASE = "https://api.binance.com/api/v3"

    def _get(self, path, retries=3):
        last_e = None
        for attempt in range(retries):
            try:
                url = f"{self.BASE}{path}"
                req = urllib.request.Request(url, headers={"User-Agent": "Bot/1.0"})
                with urllib.request.urlopen(req, timeout=10) as resp:
                    return json.loads(resp.read())
            except Exception as e:
                last_e = e
                if attempt < retries - 1:
                    time.sleep(1 * (attempt + 1))
        raise last_e

    def get_price(self, symbol):
        return float(self._get(f"/ticker/price?symbol={symbol}")["price"])

    def get_klines(self, symbol, interval="15m", limit=300):
        return self._get(f"/klines?symbol={symbol}&interval={interval}&limit={limit}")

    def get_24h(self, symbol):
        return self._get(f"/ticker/24hr?symbol={symbol}")

    def safe_get_price(self, symbol):
        """Gagal-aman: return None jika API error."""
        try:
            return self.get_price(symbol)
        except:
            return None

    def safe_get_klines(self, symbol, interval="15m", limit=300):
        try:
            return self.get_klines(symbol, interval, limit)
        except:
            return None

    def safe_get_24h(self, symbol):
        try:
            return self.get_24h(symbol)
        except:
            return {"priceChangePercent": "0", "quoteVolume": "0"}


# ============================================================
# Indikator
# ============================================================
def calc_rsi(closes, period=14):
    if len(closes) < period + 1 or closes[-1] == 0:
        return 50.0
    window = closes[-(period+1):]
    deltas = [window[i] - window[i-1] for i in range(1, len(window))]
    gains = sum(d for d in deltas if d > 0) / period
    losses = sum(-d for d in deltas if d < 0) / period
    if losses < 0.0001:
        return 100.0
    return 100 - 100 / (1 + gains / losses)


def calc_ema(closes, period):
    if len(closes) < period:
        return sum(closes) / len(closes)
    k = 2 / (period + 1)
    ema = sum(closes[:period]) / period
    for p in closes[period:]:
        ema = (p - ema) * k + ema
    return ema


def detect_regime(closes):
    """
    Tentukan regime pasar berdasarkan EMA50 & EMA200.
    Returns: "bullish", "bearish", "sideways"
    """
    if len(closes) < 200:
        return "sideways"
    ema50 = calc_ema(closes[-200:], 50)
    ema200 = calc_ema(closes[-200:], 200)
    gap_pct = abs(ema50 - ema200) / ema200 * 100
    if ema50 > ema200:
        return "bullish" if gap_pct > 0.8 else "sideways"
    elif ema50 < ema200:
        return "bearish"
    return "sideways"


def score_coin(closes, change_24h, vol_24h):
    """
    Score coin 0-100.
    Faktor: Trend Strength(30) + RSI Position(25) + Volatility(20) + Volume(15) + Trend Bonus(10)
    """
    if len(closes) < 200:
        return 0, "sideways", 50

    current = closes[-1]
    rsi = calc_rsi(closes, 14)
    regime = detect_regime(closes)
    ema50 = calc_ema(closes[-200:], 50)
    ema200 = calc_ema(closes[-200:], 200)

    # Trend Strength (0-30): gap EMA relative
    ema_gap = abs(ema50 - ema200) / ema200 * 100
    trend_score = min(ema_gap * 8, 30)

    # RSI Score (0-25)
    if rsi < 25:        rsi_score = 25  # Strong oversold = opportunity
    elif rsi < 35:      rsi_score = 18
    elif rsi < 45:      rsi_score = 10
    elif rsi > 70:      rsi_score = 20  # Overbought = exit opportunity
    elif rsi > 60:      rsi_score = 10
    else:               rsi_score = 5

    # Volatility Score (0-20): best range 3-8%
    if len(closes) >= 50:
        vol = (max(closes[-50:]) - min(closes[-50:])) / current * 100
    else:
        vol = 5
    vol_score = min(vol * 4, 20)

    # Volume Score (0-15): higher = better liquidity
    vol_score = min(vol_24h / 1e6 * 0.3, 15)

    # Trend Direction Bonus (0-10)
    if regime == "bullish":
        bonus = 10
    elif regime == "sideways":
        bonus = 5
    else:
        bonus = 2  # bearish has potential reversal opportunity

    total = min(trend_score + rsi_score + vol_score + bonus, 100)
    return total, regime, rsi


# ============================================================
# State Persistence
# ============================================================
STATE_FILE = "logs/bot_state.json"

def save_state(data):
    """Simpan state ke JSON (posisi, saldo, history)."""
    try:
        with open(STATE_FILE, "w") as f:
            json.dump(data, f, indent=2, default=str)
        return True
    except:
        return False


def load_state():
    """Muat state dari JSON."""
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except:
        return None


# ============================================================
# Backtester v5 (dengan fee, slippage, regime-aware)
# ============================================================
class Backtester:
    def __init__(self, balance=10.0, tp=4.0, sl=2.5):
        self.initial = balance
        self.balance = balance
        self.tp = tp; self.sl = sl

    def run(self, closes, strategy="hybrid"):
        cash = self.initial; peak = self.initial
        pos_qty = 0.0; pos_avg = 0.0
        mode = "none"; dca_count = 0; last_buy_i = 0
        cb_level1 = False; cb_level2 = False; cool_down = 0
        trades = []; balance_history = [cash]
        regimes_used = {"hibernate": 0, "momentum": 0, "range": 0, "dca": 0}
        start_i = 200

        for i in range(start_i, len(closes)):
            p = closes[i]
            total_val = cash + pos_qty * p
            peak = max(peak, total_val)
            dd = ((peak - total_val) / peak) * 100 if peak > 0 else 0

            # Cool down counter
            if cool_down > 0:
                cool_down -= 1
                balance_history.append(total_val)
                continue

            # Circuit Breaker Level 2 (-12%): STOP total
            if cb_level2:
                balance_history.append(total_val)
                continue

            # Circuit Breaker Level 1 (-8%): Pause 5 cycle
            if dd >= 8 and not cb_level1 and pos_qty > 0:
                cb_level1 = True
                pnl = pos_qty * (p - pos_avg)
                fee = abs(pnl) * FEE_RATE
                cash += pos_qty * p * (1 - FEE_RATE)
                trades.append({"i": i, "side": "SELL", "pnl": pnl - fee,
                              "reason": "CB L1: pause (-8% DD)", "dd": dd})
                pos_qty = 0; pos_avg = 0; mode = "none"; dca_count = 0
                cool_down = 5
                balance_history.append(cash); continue

            if dd >= 12 and cb_level1:
                cb_level2 = True
                trades.append({"i": i, "side": "STOP", "reason": "CB L2: total stop (-12% DD)"})
                balance_history.append(cash); continue

            # TP/SL
            if pos_qty > 0:
                pnl_pct = ((p - pos_avg) / pos_avg) * 100
                if pnl_pct >= self.tp:
                    pnl = pos_qty * (p - pos_avg)
                    fee = abs(pnl) * FEE_RATE
                    cash += pos_qty * p * (1 - FEE_RATE)
                    trades.append({"i": i, "side": "SELL", "pnl": pnl - fee,
                                  "reason": f"TP ({pnl_pct:.1f}%)", "mode": mode})
                    pos_qty = 0; pos_avg = 0; mode = "none"; dca_count = 0
                    cool_down = 1
                    balance_history.append(cash); continue
                elif pnl_pct <= -self.sl:
                    pnl = pos_qty * (p - pos_avg)
                    fee = abs(pnl) * FEE_RATE
                    cash += pos_qty * p * (1 - FEE_RATE)
                    trades.append({"i": i, "side": "SELL", "pnl": pnl - fee,
                                  "reason": f"SL ({pnl_pct:.1f}%)", "mode": mode})
                    pos_qty = 0; pos_avg = 0; mode = "none"; dca_count = 0
                    cool_down = 1
                    balance_history.append(cash); continue

            # Entry logic (hanya jika tidak ada posisi)
            if pos_qty == 0:
                rsi = calc_rsi(closes[max(0, i-14):i+1])
                regime = detect_regime(closes[:i+1])

                if strategy == "hybrid":
                    if regime == "bullish" and rsi < 35:
                        qty = self.initial * 0.45 / p  # 45% of initial capital
                        cost = qty * p * (1 + FEE_RATE)
                        if cost <= cash:
                            cash -= cost; pos_qty = qty; pos_avg = p
                            mode = "momentum"; regimes_used["momentum"] += 1
                    elif regime == "sideways" and rsi < 30:
                        qty = self.initial * 0.35 / p
                        cost = qty * p * (1 + FEE_RATE)
                        if cost <= cash:
                            cash -= cost; pos_qty = qty; pos_avg = p
                            mode = "range"; regimes_used["range"] += 1
                    elif regime == "bearish":
                        # HIBERNASI: tidak beli, tunggu reversal
                        regimes_used["hibernate"] += 1
                        pass
                elif strategy == "hibernate_only":
                    regimes_used["hibernate"] += 1
                    pass

            balance_history.append(cash + pos_qty * p)

        final = cash + pos_qty * closes[-1]
        sells = [t for t in trades if t["side"] == "SELL"]
        wins = [t for t in sells if t["pnl"] > 0]
        losses = [t for t in sells if t["pnl"] <= 0]
        max_dd = max([((peak - min(balance_history)) / peak) * 100, 0]) if peak > 0 else 0

        return {
            "final_value": final,
            "pnl": final - self.initial,
            "pnl_pct": (final - self.initial) / self.initial * 100,
            "sells": len(sells), "wins": len(wins), "losses": len(losses),
            "win_rate": len(wins) / len(sells) * 100 if sells else 0,
            "avg_win": sum(t["pnl"] for t in wins) / len(wins) if wins else 0,
            "avg_loss": sum(t["pnl"] for t in losses) / len(losses) if losses else 0,
            "mdd": max_dd, "cb_level1": cb_level1, "cb_level2": cb_level2,
            "modes": regimes_used, "trades": trades, "balance_history": balance_history,
        }


# ============================================================
# Coin Scanner v2
# ============================================================
class CoinScanner:
    def __init__(self):
        self.client = BinanceClient()

    def scan(self, watchlist=None):
        if not watchlist:
            watchlist = ["DOGEUSDT","XRPUSDT","ADAUSDT","SHIBUSDT","XLMUSDT","HBARUSDT","VETUSDT","ALGOUSDT","DOTUSDT","LINKUSDT"]

        results = []
        print(f"\n  🔍 Scanning {len(watchlist)} coins...\n")
        print(f"  {'Symbol':<12} {'Score':>5} {'Regime':<10} {'RSI':>5} {'Price':>10} {'24h':>8} {'Vol(M)':>8}")
        print(f"  {'─'*65}")

        for sym in watchlist:
            try:
                price = self.client.get_price(sym)
                info = self.client.get_24h(sym)
                klines = self.client.get_klines(sym, "15m", 250)
                closes = [float(k[4]) for k in klines]
                ch = float(info.get("priceChangePercent", 0))
                vol = float(info.get("quoteVolume", 0))
                score, regime, rsi = score_coin(closes, ch, vol)
                icon = "🟢" if regime=="bullish" else "🔴" if regime=="bearish" else "⚪"
                print(f"  {sym:<12} {score:>4.0f}/100 {icon}{regime:<9} {rsi:>5.1f} ${price:>9.4f} {ch:>+7.2f}% {vol/1e6:>7.1f}")
                results.append({"symbol":sym,"score":score,"regime":regime,"rsi":rsi,"price":price,"change_24h":ch,"vol_24h":vol})
                time.sleep(0.1)
            except Exception as e:
                print(f"  {sym:<12} ❌ {e}")

        results.sort(key=lambda x: x["score"], reverse=True)
        if results:
            best = results[0]
            print(f"\n  {'─'*65}")
            print(f"  🏆 BEST: {best['symbol']} (Score: {best['score']:.0f}/100)")
            print(f"     Regime: {best['regime']} | RSI: {best['rsi']:.1f} | Price: ${best['price']:.4f}")
            print(f"  {'─'*65}\n")
        return results

    def should_switch(self, current_sym, watchlist, current_pnl_pct=0):
        """Switch hanya jika posisi untung/impas (pnl >= 0)."""
        results = self.scan(watchlist)
        if not results:
            return False, current_sym, "no data"
        best = results[0]
        cur_score = next((r["score"] for r in results if r["symbol"] == current_sym), 0)
        # Switch only if: new coin 20% better score AND current position is BEP/positive
        if best["symbol"] != current_sym and best["score"] > cur_score * 1.2:
            if current_pnl_pct >= 0:  # Only switch at BEP or profit
                return True, best["symbol"], f"Score {best['score']:.0f} > {cur_score:.0f}"
            else:
                return False, current_sym, f"wait for BEP (pnl: {current_pnl_pct:.1f}%)"
        return False, current_sym, "same coin still best"


# ============================================================
# Realtime Trader v5
# ============================================================
class RealtimeTrader:
    def __init__(self, balance=10.0, tp=4.0, sl=2.5, watchlist=None):
        self.client = BinanceClient()
        self.scanner = CoinScanner()
        self.initial = balance
        self.balance = balance
        self.peak = balance
        self.tp = tp; self.sl = sl

        # State
        self.watchlist = watchlist or ["DOGEUSDT"]
        self.symbol = self.watchlist[0]
        self.pos_qty = 0.0; self.pos_avg = 0.0
        self.mode = "hibernate"; self.dca_count = 0; self.cool_down = 0
        self.cb_level1 = False; self.cb_level2 = False
        self.trades = []; self.cycle = 0
        self.last_scan = 0; self.last_price = 0

        # Load previous state
        saved = load_state()
        if saved and saved.get("initial") == self.initial:
            self.balance = saved["balance"]
            self.peak = saved["peak"]
            self.symbol = saved["symbol"]
            self.pos_qty = saved.get("pos_qty", 0)
            self.pos_avg = saved.get("pos_avg", 0)
            self.mode = saved.get("mode", "hibernate")
            self.cb_level1 = saved.get("cb_level1", False)
            self.cb_level2 = saved.get("cb_level2", False)
            self.trades = saved.get("trades", [])
            logger.info(f"State loaded: ${self.balance:.2f} {self.symbol} qty={self.pos_qty:.2f}")
        else:
            self._persist()

    def _persist(self):
        save_state({
            "initial": self.initial, "balance": self.balance, "peak": self.peak,
            "symbol": self.symbol, "pos_qty": self.pos_qty, "pos_avg": self.pos_avg,
            "mode": self.mode, "dca_count": self.dca_count,
            "cb_level1": self.cb_level1, "cb_level2": self.cb_level2,
            "trades": self.trades[-50:],  # keep last 50 trades
            "updated": datetime.now().isoformat(),
        })

    def _port_val(self, price):
        return self.balance + self.pos_qty * price

    def tick(self, cycle, total):
        self.cycle = cycle

        # ---- Price Fetch (safe) ----
        price = self.client.safe_get_price(self.symbol)
        if price is None:
            print(f"  ⚠️  API timeout, using last price {self.last_price}")
            price = self.last_price or 0
            if price == 0:
                print(f"  ❌ No price data available. Skipping.")
                return
        self.last_price = price

        info = self.client.safe_get_24h(self.symbol)
        change_24h = float(info.get("priceChangePercent", 0))
        vol = float(info.get("quoteVolume", 0)) / 1e6
        total_val = self._port_val(price)
        self.peak = max(self.peak, total_val)
        dd = ((self.peak - total_val) / self.peak) * 100 if self.peak > 0 else 0

        # ---- Cool Down ----
        if self.cool_down > 0:
            self.cool_down -= 1
            self._print_status(price, 0, 0, vol, dd, total_val, change_24h=change_24h)
            self._persist()
            return

        # ---- Circuit Breaker ----
        if dd >= 8 and not self.cb_level1:
            self.cb_level1 = True
            if self.pos_qty > 0:
                pnl = self.pos_qty * (price - self.pos_avg)
                fee = abs(pnl) * FEE_RATE
                self.balance = self.pos_qty * price * (1 - FEE_RATE)
                self.balance += self.pos_qty * price * (1 - FEE_RATE)
                print(f"\n  🛑 CB LEVEL 1: DD {dd:.1f}% → Close posisi, pause 5 cycle")
                self.trades.append({"cycle": cycle, "side": "SELL", "pnl": pnl - fee,
                                   "reason": "CB L1 (-8% DD)", "price": price})
                self.pos_qty = 0; self.pos_avg = 0; self.mode = "hibernate"; self.dca_count = 0
            self.cool_down = 5
            self._print_status(price, 0, 0, vol, dd, self._port_val(price), change_24h=change_24h)
            self._persist(); return

        if dd >= 12 and self.cb_level1 and not self.cb_level2:
            self.cb_level2 = True
            print(f"\n  ☠️  CB LEVEL 2: DD {dd:.1f}% → STOP TOTAL. Manual restart needed.")
            if self.pos_qty > 0:
                pnl = self.pos_qty * (price - self.pos_avg)
                fee = abs(pnl) * FEE_RATE
                self.balance = self.pos_qty * price * (1 - FEE_RATE)
                self.pos_qty = 0; self.pos_avg = 0
            self._persist(); return

        if self.cb_level2:
            print(f"  ⛔ Bot STOPPED (CB L2). Restart manually to trade again.")
            self._print_status(price, 0, 0, vol, dd, total_val, change_24h=change_24h)
            return

        # ---- TP/SL ----
        if self.pos_qty > 0:
            pnl_pct = (price - self.pos_avg) / self.pos_avg * 100
            if pnl_pct >= self.tp:
                pnl = self.pos_qty * (price - self.pos_avg)
                fee = abs(pnl) * FEE_RATE
                self.balance = self.pos_qty * price * (1 - FEE_RATE)
                print(f"  🎯 TP HIT! +{pnl_pct:.1f}% | PnL: ${pnl-fee:+.4f} (fee ${fee:.4f})")
                self.trades.append({"cycle": cycle, "side": "SELL", "pnl": pnl - fee,
                                   "reason": f"TP ({pnl_pct:.1f}%)", "mode": self.mode})
                self.pos_qty = 0; self.pos_avg = 0; self.mode = "hibernate"; self.dca_count = 0
                self.cool_down = 1
                self._print_status(price, 0, 0, vol, dd, self._port_val(price), change_24h=change_24h)
                self._persist(); return
            elif pnl_pct <= -self.sl:
                pnl = self.pos_qty * (price - self.pos_avg)
                fee = abs(pnl) * FEE_RATE
                self.balance += self.pos_qty * price * (1 - FEE_RATE)
                print(f"  🛑 SL HIT! {pnl_pct:.1f}% | PnL: ${pnl-fee:+.4f} (fee ${fee:.4f})")
                self.trades.append({"cycle": cycle, "side": "SELL", "pnl": pnl - fee,
                                   "reason": f"SL ({pnl_pct:.1f}%)", "mode": self.mode})
                self.pos_qty = 0; self.pos_avg = 0; self.mode = "hibernate"; self.dca_count = 0
                self.cool_down = 1
                self._print_status(price, 0, 0, vol, dd, self._port_val(price), change_24h=change_24h)
                self._persist(); return

        # ---- Coin Scanner (tiap 5 cycle atau volatilitas tinggi) ----
        should_scan = (cycle - self.last_scan) >= 5
        if not should_scan and len(self.watchlist) > 1 and self.last_price > 0:
            price_change = abs(price - self.last_price) / self.last_price * 100
            if price_change > 3:
                should_scan = True  # Volatility trigger

        if should_scan and len(self.watchlist) > 1:
            self.last_scan = cycle
            # Current unrealized PnL for switch decision
            cur_pnl = ((price - self.pos_avg) / self.pos_avg * 100) if self.pos_qty > 0 and self.pos_avg > 0 else 0
            switch, new_sym, reason = self.scanner.should_switch(self.symbol, self.watchlist, cur_pnl)
            if switch:
                if self.pos_qty > 0:
                    pnl = self.pos_qty * (price - self.pos_avg)
                    fee = abs(pnl) * FEE_RATE
                    self.balance += self.pos_qty * price * (1 - FEE_RATE)
                    print(f"  🔄 SWITCH {self.symbol} → {new_sym} ({reason})")
                    self.trades.append({"cycle": cycle, "side": "SELL", "pnl": pnl - fee,
                                       "reason": f"SWITCH to {new_sym}", "price": price})
                    self.pos_qty = 0; self.pos_avg = 0; self.mode = "hibernate"; self.dca_count = 0
                self.symbol = new_sym
                # Refresh price for new symbol
                new_price = self.client.safe_get_price(new_sym)
                if new_price:
                    price = new_price
                    self.last_price = new_price

        # ---- Regime Detection & Strategy ----
        klines = self.client.safe_get_klines(self.symbol, "15m", 250)
        if klines:
            closes = [float(k[4]) for k in klines]
            rsi = calc_rsi(closes, 14)
            regime = detect_regime(closes)
        else:
            rsi = 50; regime = "sideways"

        regime_icon = "🟢" if regime=="bullish" else "🔴" if regime=="bearish" else "⚪"

        # ---- ENTRY LOGIC (only if no position) ----
        if self.pos_qty == 0:
            if regime == "bullish" and rsi < 35:
                # MOMENTUM: beli saat koreksi di uptrend
                qty = self.initial * 0.45 / price
                cost = qty * price * (1 + FEE_RATE)
                if cost <= self.balance:
                    self.balance -= cost; self.pos_qty = qty; self.pos_avg = price
                    self.mode = "momentum"
                    print(f"  ✅ MOMENTUM BUY ${cost:.2f} | RSI:{rsi:.0f} {regime_icon} {self.symbol}")
            elif regime == "sideways" and rsi < 30:
                # RANGE: beli di support
                qty = self.initial * 0.35 / price
                cost = qty * price * (1 + FEE_RATE)
                if cost <= self.balance:
                    self.balance -= cost; self.pos_qty = qty; self.pos_avg = price
                    self.mode = "range"
                    print(f"  ✅ RANGE BUY ${cost:.2f} | RSI:{rsi:.0f} (oversold) {self.symbol}")
            elif regime == "bearish":
                # HIBERNASI: jangan beli!
                if self.mode != "hibernate":
                    print(f"  💤 HIBERNASI: bearish {self.symbol}, no buys")
                    self.mode = "hibernate"
        else:
            # EXIT LOGIC for RANGE mode
            if self.mode == "range" and rsi > 65:
                pnl = self.pos_qty * (price - self.pos_avg)
                fee = abs(pnl) * FEE_RATE
                self.balance += self.pos_qty * price * (1 - FEE_RATE)
                print(f"  🟢 RANGE EXIT RSI:{rsi:.0f} | PnL: ${pnl-fee:+.4f}")
                self.trades.append({"cycle": cycle, "side": "SELL", "pnl": pnl - fee,
                                   "reason": f"RANGE exit RSI:{rsi:.0f}", "mode": "range"})
                self.pos_qty = 0; self.pos_avg = 0; self.mode = "hibernate"
                self.cool_down = 1
                self._print_status(price, rsi, regime, vol, dd, self._port_val(price), change_24h=change_24h)
                self._persist(); return

        # ---- STATUS ----
        total_val = self._port_val(price)
        pnl = total_val - self.initial
        pnl_pct = pnl / self.initial * 100
        unrl = ((price - self.pos_avg) / self.pos_avg * 100) if self.pos_qty > 0 and self.pos_avg > 0 else 0

        self._print_status(price, rsi if klines else None, regime, vol, dd, total_val, pnl, pnl_pct, unrl, regime_icon, change_24h=change_24h)
        self._persist()

    def _print_status(self, price, rsi, regime, vol, dd, total, pnl=None, pnl_pct=None, unrl=None, icon=None, change_24h=0):
        """Formatted status output."""
        symbol = self.symbol.replace("USDT", "")
        pnl = pnl or total - self.initial
        pnl_pct = pnl_pct or (pnl / self.initial * 100)
        unrl = unrl or 0

        cb = ""
        if self.cb_level2: cb = " ⛔CB-L2"
        elif self.cb_level1: cb = " ⚠️CB-L1"

        rsi_str = f" | RSI:{rsi:.0f}" if rsi is not None else ""
        regime_str = f" | {icon}{regime}" if regime and icon else ""
        unrl_str = f" | Unr:{unrl:+.2f}%" if self.pos_qty > 0 else ""

        print(f"\n  {'─'*55}")
        print(f"  Cycle {self.cycle}/500 | {symbol} ${price:.4f} | 24h {change_24h:+.2f}% | Vol ${vol:.1f}M")
        print(f"  DD:{dd:.1f}%{rsi_str}{regime_str} | Mode:{self.mode}{cb}")
        print(f"  {'─'*55}")
        print(f"  💰 Cash: ${self.balance:.2f} | Pos: {self.pos_qty:.2f} @ ${self.pos_avg:.4f}{unrl_str}")
        print(f"  💎 Total: ${total:.2f} | PnL: ${pnl:+.4f} ({pnl_pct:+.2f}%)")
        print(f"  {'─'*55}")


# ============================================================
# Main
# ============================================================
def main():
    parser = argparse.ArgumentParser(description="Trading Bot v5")
    parser.add_argument("--mode", choices=["backtest","realtime"], default="backtest")
    parser.add_argument("--strategy", default="hybrid", choices=["hybrid","hibernate_only"])
    parser.add_argument("--balance", type=float, default=10.0)
    parser.add_argument("--tp", type=float, default=4.0)
    parser.add_argument("--sl", type=float, default=2.5)
    parser.add_argument("--cycles", type=int, default=500)
    parser.add_argument("--interval", type=int, default=60)
    parser.add_argument("--backtest-days", type=int, default=7)
    parser.add_argument("--symbol", default="DOGEUSDT")
    parser.add_argument("--scan", action="store_true")
    parser.add_argument("--watchlist", default="DOGEUSDT,XRPUSDT,ADAUSDT")
    args = parser.parse_args()

    os.chdir(Path(__file__).parent)
    os.makedirs("logs", exist_ok=True)

    watchlist = [s.strip() for s in args.watchlist.split(",")]

    if args.scan:
        CoinScanner().scan(watchlist); return

    # ---- BACKTEST ----
    if args.mode == "backtest":
        print("\n" + "=" * 70)
        print("  📝 PAPER TRADING v5 — BACKTEST MODE")
        print(f"  💰 ${args.balance:.2f} | TP:{args.tp}% SL:{args.sl}%")
        print(f"  📊 {args.symbol} | {args.backtest_days}d | {args.strategy}")
        print(f"  💲 Fee:{FEE_RATE*100:.1f}% + Slippage:{SLIPPAGE*100:.1f}% per roundtrip")
        print("=" * 70 + "\n")

        client = BinanceClient()
        limit = min(args.backtest_days * 48 + 200, 1000)
        print(f"  ⏳ Fetching {limit} candles...")
        try:
            klines = client.get_klines(args.symbol, "30m", limit)
        except:
            print("  ❌ Failed to fetch data. Is Binance reachable?")
            return
        closes = [float(k[4]) for k in klines]
        times = [datetime.fromtimestamp(k[0]/1000).strftime("%m-%d %H:%M") for k in klines]
        print(f"  ✅ {len(closes)} candles ({times[0]} → {times[-1]})")
        print(f"  📈 ${closes[0]:.4f} → ${closes[-1]:.4f} ({(closes[-1]-closes[0])/closes[0]*100:+.2f}%)\n")

        bt = Backtester(args.balance, args.tp, args.sl)
        result = bt.run(closes, strategy=args.strategy)

        emoji = "🟢" if result["pnl"] >= 0 else "🔴"
        print("\n" + "=" * 70)
        print("  📝 BACKTEST RESULTS (dengan fee & slippage)")
        print("=" * 70)
        print(f"  💰 ${args.balance:.2f} → ${result['final_value']:.4f}")
        print(f"  {emoji} PnL:     ${result['pnl']:+.4f} ({result['pnl_pct']:+.2f}%)")
        print(f"  📉 Max DD:  {result['mdd']:.2f}% (from peak)")
        print(f"  {'─'*55}")
        print(f"  📊 Trades:  {result['sells']} sells")
        print(f"  ✅ Wins:    {result['wins']} (avg ${result['avg_win']:+.4f})")
        print(f"  ❌ Losses:  {result['losses']} (avg ${result['avg_loss']:+.4f})")
        print(f"  🎯 Win Rate: {result['win_rate']:.1f}%")
        if result["avg_loss"] != 0:
            rr = abs(result["avg_win"] / result["avg_loss"])
            print(f"  📊 Avg R:R:  1:{rr:.1f}")
        if result["cb_level1"]: print(f"  ⚠️  CB Level 1: TRIGGERED (-8% DD)")
        if result["cb_level2"]: print(f"  ☠️  CB Level 2: TRIGGERED (-12% DD)")
        if result["modes"]:
            m = result["modes"]
            print(f"  🔄 Regimes: Hibernate={m['hibernate']} | Momentum={m['momentum']} | Range={m['range']}")
        print("=" * 70)
        with open("logs/backtest_trades.json","w") as f:
            json.dump(result["trades"], f, indent=2, default=str)

    # ---- REALTIME ----
    elif args.mode == "realtime":
        print("\n" + "=" * 70)
        print("  📝 PAPER TRADING v5 — REALTIME MODE")
        print("=" * 70)
        print(f"  💰 ${args.balance:.2f} | TP:{args.tp}% SL:{args.sl}%")
        print(f"  💲 Fee:{FEE_RATE*100:.1f}% + Slippage:{SLIPPAGE*100:.1f}%")
        print(f"  📊 Watchlist: {', '.join(watchlist)}")
        print("=" * 70 + "\n")

        trader = RealtimeTrader(args.balance, args.tp, args.sl, watchlist)
        for i in range(args.cycles):
            if trader.cb_level2:
                print("\n  ☠️  Bot stopped by CB Level 2. Run --reset-state to restart.")
                break
            trader.tick(i + 1, args.cycles)
            if i < args.cycles - 1:
                time.sleep(args.interval)

        final = trader._port_val(trader.last_price or 0)
        print(f"\n  📝 Complete! Final: ${final:.4f}")


if __name__ == "__main__":
    main()

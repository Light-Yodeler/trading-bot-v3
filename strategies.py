import logging
import time
import numpy as np
from dataclasses import dataclass
from notifications import notify

logger = logging.getLogger("strategy")

@dataclass
class Position:
    symbol: str
    quantity: float
    entry_price: float
    entry_time: float
    highest_price: float
    trailing_active: bool = False

class HybridSmartStrategyV2:
    def __init__(self, client, config):
        self.client = client
        self.config = config
        self.positions = self._load_positions()
        self.params = config["strategy"]["v2_params"]
        self.exposure_blocked = False

    def _load_positions(self):
        """Recover existing positions from exchange balance + saved state."""
        pos = {}
        state_file = "position_state.json"
        watchlist = self.config.get("trading", {}).get("watchlist", [])
        
        saved = {}
        try:
            import json
            with open(state_file) as f:
                saved = json.load(f)
        except:
            pass
        
        try:
            bal = self.client.exchange.fetch_balance()
            for asset, amount in bal.get("total", {}).items():
                if asset == "USDT" or float(amount) <= 0:
                    continue
                symbol = f"{asset}USDT"
                
                if symbol not in watchlist:
                    logger.warning(f"Skipping non-watchlist position {symbol}: {amount} coins. Sell manually.")
                    continue
                    
                qty = float(amount)
                try:
                    current_price = self.client.get_market_price(symbol)
                    notional_value = qty * current_price
                except:
                    current_price = 0
                    notional_value = 0

                # RECOVERY TRACKING: threshold $1.00 (dust), BUKAN $5.00 (entry minimum).
                # Posisi existing harus dilacak meskipun nilainya di bawah min order.
                # Jika di bawah $1, anggap dust dan skip.
                if notional_value < 1.0:
                    logger.info(f"[SKIP] Mengabaikan {symbol} karena nilai ${notional_value:.2f} terlalu kecil (dust)")
                    continue
                if qty < 0.01:
                    logger.info(f"[SKIP] Mengabaikan {symbol}: kuantitas {qty} coin terlalu kecil (dust)")
                    continue

                # current_price sudah didapat di atas, gunakan langsung
                if symbol in saved:
                    entry_price = saved[symbol]["entry_price"]
                    highest = saved[symbol].get("highest_price", current_price)
                    trailing = saved[symbol].get("trailing_active", False)
                else:
                    entry_price = current_price
                    highest = current_price
                    trailing = False
                    logger.warning(f"Position {symbol} has no saved state. Using current price as entry.")

                logger.info(f"[RECOVERY] Berhasil melacak kembali {symbol}: {qty:.6f} coins × ${current_price:.4f} = ${notional_value:.2f}")
                pos[symbol] = Position(
                    symbol=symbol, quantity=qty,
                    entry_price=entry_price, entry_time=time.time(),
                    highest_price=max(highest, current_price),
                    trailing_active=trailing
                )
        except Exception as e:
            logger.error(f"Failed to load positions: {e}")
        return pos
    
    def add_position(self, symbol, quantity, price):
        """Add a tracked position after successful buy."""
        self.positions[symbol] = Position(
            symbol=symbol, quantity=quantity,
            entry_price=price, entry_time=time.time(),
            highest_price=price
        )
        self._save_positions()
        logger.info(f"Position tracked {symbol}: {quantity:.6f} @ {price:.4f}")
    
    def _save_positions(self):
        """Persist position state to file."""
        try:
            import json
            state = {}
            for sym, pos in self.positions.items():
                state[sym] = {
                    "entry_price": pos.entry_price,
                    "highest_price": pos.highest_price,
                    "trailing_active": pos.trailing_active
                }
            with open("position_state.json", "w") as f:
                json.dump(state, f)
        except Exception as e:
            logger.error(f"Failed to save positions: {e}")

    def analyze(self, symbol, candles):
        closes = np.array([c[4] for c in candles])
        highs = np.array([c[2] for c in candles])
        lows = np.array([c[3] for c in candles])
        volumes = np.array([c[5] for c in candles])

        adx = self._calc_adx(closes, highs, lows)
        atr = self._calc_atr(highs, lows, closes)
        rsi = self._calc_rsi(closes)
        ema50 = self._calc_ema(closes, 50)
        ema200 = self._calc_ema(closes, 200)
        vol_ma = self._calc_sma(volumes, 20)

        current_price = closes[-1]

        # Check existing position
        if symbol in self.positions:
            return self._manage_exit(symbol, current_price, adx, atr)

        # Entry Logic - V3 Confluence Scoring
        
        # === HARD FILTERS (must pass) ===
        
        # Filter 1D: ADX > 20
        if adx < 20:
            logger.debug(f"{symbol}: SKIP ADX={adx:.1f} (<20)")
            return "HOLD", 0, ""
        
        # Filter 1D: Trend bullish
        is_bull = ema50 > ema200
        if not is_bull:
            logger.debug(f"{symbol}: SKIP BEAR EMA50={ema50:.4f} < EMA200={ema200:.4f}")
            return "HOLD", 0, ""
        
        # Filter 4H: Price near EMA50 (not extended)
        if current_price > ema50 * 1.01:
            logger.debug(f"{symbol}: SKIP PRICE={current_price:.4f} > EMA50*1.01={ema50*1.01:.4f}")
            return "HOLD", 0, ""
        
        # Filter 4H: RSI not overbought/oversold
        if rsi >= 55 or rsi <= 30:
            logger.debug(f"{symbol}: SKIP RSI={rsi:.1f} (need 30-55)")
            return "HOLD", 0, ""
        
        # Filter 4H: Volume
        vol_ratio = volumes[-1] / vol_ma if vol_ma > 0 else 0
        if vol_ratio < self.params["vol_multiplier"]:
            logger.debug(f"{symbol}: SKIP VOL={vol_ratio:.2f}x < {self.params['vol_multiplier']}x")
            return "HOLD", 0, ""
        
        # === CONFLUENCE SCORING (5M Timing) ===
        score = 0
        score_details = []
        
        # 1. RSI oversold bounce (score +1)
        if rsi < 45:
            score += 1
            score_details.append("RSI<45")
        
        # 2. Bullish divergence on 5M (score +2 - leading indicator)
        if self._check_bull_divergence(closes, highs, lows):
            score += 2
            score_details.append("BULL_DIV")
        
        # 3. Volume spike (score +1)
        if vol_ratio > 1.5:
            score += 1
            score_details.append("VOL_SPIKE")
        
        # 4. Price above EMA9 (short-term momentum) (score +1)
        ema9 = self._calc_ema(closes, 9)
        if current_price > ema9:
            score += 1
            score_details.append("PRICE>EMA9")
        
        # 5. Reversal candle pattern (score +1)
        if self._check_reversal_candle(closes, highs, lows):
            score += 1
            score_details.append("REVERSAL")
        
        # Confluence threshold
        MIN_SCORE = 3
        
        if score < MIN_SCORE:
            logger.debug(f"{symbol}: SKIP SCORE={score}/{MIN_SCORE} [{','.join(score_details)}]")
            return "HOLD", 0, ""
        
        # === ENTRY ===
        risk_amt = self.config["trading"]["trade_size"]
        if 20 <= adx < 25: risk_amt *= 0.5
        elif 40 <= adx < 50: risk_amt *= 1.25
        elif adx >= 50: risk_amt *= 1.5
        
        risk_amt = max(risk_amt, 5.0)
        
        sl_price = current_price * (1 - self.config["trading"].get("stop_loss_pct", 8.0) / 100)
        logger.info(f"BUY Signal {symbol}: Price {current_price:.4f}, SL {sl_price:.4f}, ADX {adx:.1f}, RSI {rsi:.1f}, Score {score}/6 [{','.join(score_details)}]")
        return "BUY", risk_amt, {"score": score, "signals": score_details, "adx": float(adx), "atr": float(atr), "rsi": float(rsi)}

    def _check_bull_divergence(self, closes, highs, lows):
        """Check for bullish divergence: price lower low, RSI higher low."""
        try:
            # Simplified: check last 10 candles
            if len(closes) < 20:
                return False
            
            # Price making lower low
            price_ll = closes[-1] < closes[-5]
            
            # RSI making higher low (momentum strengthening)
            gains = np.maximum(np.diff(closes[-15:]), 0)
            losses = np.maximum(-np.diff(closes[-15:]), 0)
            rsi_prev = 100 - (100 / (1 + np.mean(gains[:7]) / max(np.mean(losses[:7]), 0.0001)))
            rsi_now = 100 - (100 / (1 + np.mean(gains[7:]) / max(np.mean(losses[7:]), 0.0001)))
            rsi_hl = rsi_now > rsi_prev
            
            return price_ll and rsi_hl
        except:
            return False
    
    def _check_reversal_candle(self, closes, highs, lows):
        """Check for hammer or engulfing pattern."""
        try:
            if len(closes) < 3:
                return False
            
            # Last candle
            body = abs(closes[-1] - closes[-2])
            lower_wick = min(closes[-1], closes[-2]) - lows[-1]
            upper_wick = highs[-1] - max(closes[-1], closes[-2])
            
            # Hammer: small body, long lower wick
            is_hammer = lower_wick > body * 2 and upper_wick < body
            
            # Bullish engulfing: current green, previous red, current body engulfs previous
            prev_body = abs(closes[-2] - closes[-3])
            is_engulfing = (closes[-1] > closes[-2] and  # current green
                           closes[-2] < closes[-3] and  # previous red
                           body > prev_body)  # engulfs
            
            return is_hammer or is_engulfing
        except:
            return False

    def _manage_exit(self, symbol, price, adx, atr):
        """V3 Exit Logic: Hard SL → Trailing → TP1 → TP2"""
        pos = self.positions[symbol]
        old_highest = pos.highest_price
        pos.highest_price = max(pos.highest_price, price)

        # Read V3 params from config
        hard_sl_pct = self.config["trading"].get("stop_loss_pct", 8.0) / 100.0
        tp1_pct = self.params.get("tp1_pct", 0.02)
        tp2_pct = self.params.get("tp2_pct", 0.04)
        trail_trigger = self.params.get("trailing_trigger", 0.01)
        trail_dist = self.params.get("trailing_sl_dist", 0.01)

        dist_pct = (price - pos.entry_price) / pos.entry_price * 100
        logger.debug(f"EXIT CHECK {symbol}: price={price:.6f} entry={pos.entry_price:.6f} dist={dist_pct:.2f}% trail={pos.trailing_active}")

        # === PRIORITY 1: HARD STOP LOSS (always active) ===
        hard_sl_price = pos.entry_price * (1 - hard_sl_pct)
        if price <= hard_sl_price:
            pnl_pct = dist_pct
            logger.critical(f"HARD SL HIT {symbol}: price={price:.4f} entry={pos.entry_price:.4f} PnL={pnl_pct:.2f}%")
            return "SELL", pos.quantity, "HARD SL"

        # === PRIORITY 2: TRAILING STOP ===
        # Activation: price must reach entry + trigger
        if not pos.trailing_active and price >= pos.entry_price * (1 + trail_trigger):
            pos.trailing_active = True
            logger.info(f"TRAILING ACTIVATED {symbol}: Price {price:.4f}, Entry {pos.entry_price:.4f}, Dist +{dist_pct:.2f}%")
            notify("TRAILING", f"🟡 TRAILING AKTIF {symbol} | Price: {price:.4f} | Entry: {pos.entry_price:.4f}")

        if pos.trailing_active:
            trail_sl = pos.highest_price * (1 - trail_dist)
            # Only sell if trailing SL is above entry (protect profit)
            if trail_sl > pos.entry_price and price <= trail_sl:
                pnl_pct = (trail_sl - pos.entry_price) / pos.entry_price * 100
                logger.info(f"TRAILING STOP HIT {symbol}: Sell at {trail_sl:.4f}, Highest {pos.highest_price:.4f}, PnL {pnl_pct:.2f}%")
                return "SELL", pos.quantity, "TRAILING STOP"

        # === PRIORITY 3: TP2 (+4%) ===
        if dist_pct >= tp2_pct * 100:
            logger.info(f"TP2 HIT {symbol}: price={price:.4f} entry={pos.entry_price:.4f} PnL={dist_pct:.2f}%")
            return "SELL", pos.quantity, "TP2"

        # === PRIORITY 4: TP1 (+2%) ===
        if dist_pct >= tp1_pct * 100:
            logger.info(f"TP1 HIT {symbol}: price={price:.4f} entry={pos.entry_price:.4f} PnL={dist_pct:.2f}%")
            return "SELL", pos.quantity, "TP1"
        
        # Persist highest_price if changed
        if pos.highest_price != old_highest:
            self._save_positions()
            trail_status = f"trailSL={pos.highest_price * (1 - trail_dist):.4f}" if pos.trailing_active else "trail=OFF"
            logger.info(f"POSITION UPDATE {symbol}: Price {price:.4f}, Entry {pos.entry_price:.4f}, Dist {dist_pct:+.2f}%, Highest {pos.highest_price:.4f}, {trail_status}, HardSL {hard_sl_price:.4f}, TP1 {pos.entry_price * (1 + tp1_pct):.4f}")
        
        return "HOLD", 0, ""

    def _calc_adx(self, closes, highs, lows, period=14):
        """Calculate proper ADX (average of DX values)."""
        if len(closes) < period + 1: return 20.0

        up_move = np.diff(highs)
        down_move = -np.diff(lows)

        plus_dm = np.where((up_move > down_move) & (up_move > 0), up_move, 0.0)
        minus_dm = np.where((down_move > up_move) & (down_move > 0), down_move, 0.0)

        tr = np.maximum(highs[1:] - lows[1:], np.maximum(np.abs(highs[1:] - closes[:-1]), np.abs(lows[1:] - closes[:-1])))

        dx_values = []
        for i in range(period, len(tr)):
            atr_s = np.mean(tr[i-period:i])
            if atr_s <= 0: continue
            pdi = 100 * np.mean(plus_dm[i-period:i]) / atr_s
            ndi = 100 * np.mean(minus_dm[i-period:i]) / atr_s
            denom = pdi + ndi
            dx = 100 * abs(pdi - ndi) / denom if denom > 0 else 0.0
            dx_values.append(dx)

        return float(np.mean(dx_values[-period:])) if dx_values else 20.0

    def _calc_atr(self, highs, lows, closes, period=14):
        if len(closes) < period + 1: return 0.0
        tr = np.maximum(highs[1:] - lows[1:], np.maximum(np.abs(highs[1:] - closes[:-1]), np.abs(lows[1:] - closes[:-1])))
        return np.mean(tr[-period:])

    def _calc_rsi(self, closes, period=14):
        if len(closes) < period + 1: return 50.0
        delta = np.diff(closes)
        gains = np.where(delta > 0, delta, 0.0)
        losses = np.where(delta < 0, -delta, 0.0)
        
        avg_gain = np.mean(gains[:period])
        avg_loss = np.mean(losses[:period])
        for i in range(period, len(gains)):
            avg_gain = (avg_gain * (period - 1) + gains[i]) / period
            avg_loss = (avg_loss * (period - 1) + losses[i]) / period
        
        if avg_loss == 0:
            return 100.0
        rs = avg_gain / avg_loss
        return 100.0 - (100.0 / (1.0 + rs))

    def _calc_ema(self, closes, period):
        if len(closes) < period: return closes[-1]
        k = 2 / (period + 1)
        ema = closes[0]
        for p in closes[1:]: ema = p * k + ema * (1 - k)
        return ema

    def _calc_sma(self, arr, period):
        return np.mean(arr[-period:]) if len(arr) >= period else np.mean(arr)

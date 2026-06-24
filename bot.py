import sys
import os
import time
import signal
import logging
import yaml
from toko_api import TokocryptoClient, TokoAPIError
from risk_manager import RiskManager
from strategies import HybridSmartStrategyV2
from notifications import notify
from trade_logger import log_entry, log_exit, cycle_flush

logging.basicConfig(level=logging.INFO, format='%(asctime)s [%(name)s] %(levelname)s: %(message)s', handlers=[logging.StreamHandler(sys.stdout)])
logger = logging.getLogger("bot")
logging.getLogger("strategy").setLevel(logging.DEBUG)

class TradingBot:
    def __init__(self, config: dict):
        self.config = config
        api_key = os.environ.get("TOKO_API_KEY", config["api"]["key"])
        api_secret = os.environ.get("TOKO_API_SECRET", config["api"]["secret"])
        self.client = TokocryptoClient(api_key, api_secret)
        self.risk = RiskManager(config)
        self.strategy = HybridSmartStrategyV2(self.client, config)
        self.watchlist = config["trading"]["watchlist"]
        self._cycle = 0
        self.spread_history = []  # [(timestamp, symbol, spread_pct)]
        self.spread_anomaly_freeze_until = 0

    def verify_system_accountability(self):
        """V3: Self-audit diagnostic — prints config & infrastructure health at startup."""
        import os, json
        log = logger.info
        log("=== SERTIFIKAT AKUNTABILITAS V3 ===")

        # 1. Verifikasi Parameter Risiko
        trade_size = self.config.get("trading", {}).get("trade_size", "MISSING")
        max_dd = self.config.get("risk", {}).get("max_30d_drawdown_pct", "MISSING")
        log(f"[RISK] Base Trade Size  : {trade_size} USDT")
        log(f"[RISK] Stop Loss Pct    : {self.config.get('trading', {}).get('stop_loss_pct', 'MISSING')}%")
        log(f"[RISK] Max Positions    : {self.config.get('trading', {}).get('max_positions', 'MISSING')}")
        log(f"[RISK] Max 30D Drawdown  : {max_dd}%")
        log(f"[RISK] Max Exposure     : {self.config.get('risk', {}).get('max_exposure_pct', 'MISSING')}%")

        # 2. Verifikasi Infrastruktur Berkas
        files_to_check = ["position_state.json", "daily_tracker.json", "peak_equity.json"]
        for f in files_to_check:
            exists = os.path.exists(f)
            writable = os.access(f, os.W_OK) if exists else False
            if exists and writable:
                log(f"[I/O] Akses Tulis {f} : OK")
            elif exists and not writable:
                log(f"[I/O] Akses Tulis {f} : LOCKED (read-only)")
            else:
                log(f"[I/O] Akses Tulis {f} : MISSING (akan dibuat saat dibutuhkan)")

        # 3. Verifikasi Sinkronisasi Bursa
        try:
            server_time = self.client.exchange.fetch_time()
            offset = abs(server_time / 1000 - time.time())
            log(f"[SYNC] API Bursa merespons. Waktu server offset: {offset:.1f}s")
        except Exception as e:
            log(f"[SYNC] API GAGAL: {e}")

        # 4. Verifikasi Filter Kritis
        v2 = self.config.get("strategy", {}).get("v2_params", {})
        allow_bear = v2.get("allow_bear_long", "MISSING")
        slp_tp = v2.get("slippage_tolerance_tp", "MISSING")
        slp_sl = v2.get("slippage_tolerance_sl", "MISSING")
        log(f"[FILTER] Bear Long Allowed    : {allow_bear}")
        log(f"[FILTER] Slippage TP Tolerance : {slp_tp}")
        log(f"[FILTER] Slippage SL Tolerance : {slp_sl}")
        log(f"[FILTER] btc_1h_threshold     : {v2.get('btc_1h_threshold', 'MISSING')}%")
        log(f"[FILTER] btc_5m_threshold     : {v2.get('btc_5m_threshold', 'MISSING')}%")

        # 5. Verifikasi Posisi Aktif (dari exchange)
        pos_count = len(self.strategy.positions)
        log(f"[POSISI] Tracked: {pos_count}")
        for sym, p in self.strategy.positions.items():
            log(f"[POSISI]   {sym}: {p.quantity:.6f} @ ${p.entry_price:.4f}")

        # 6. Verifikasi Watchlist
        log(f"[WATCHLIST] {len(self.watchlist)} pair: {', '.join(self.watchlist)}")

        log("===================================")

    def run(self):
        logger.info("Bot starting with Hybrid Smart V3")
        def _shutdown(signum, frame):
            logger.info(f"Received signal {signum}, shutting down gracefully...")
            self.strategy._save_positions()
            logger.info("Positions saved. Exiting.")
            sys.exit(0)
        signal.signal(signal.SIGTERM, _shutdown)
        signal.signal(signal.SIGINT, _shutdown)

        # Cetak Sertifikat Akuntabilitas sebelum siklus dimulai
        self.verify_system_accountability()
        
        while True:
            self.run_cycle()
            time.sleep(self.config["strategy"]["interval_seconds"])

    def _fetch_candles(self, ccxt_symbol: str) -> list:
        try:
            import signal as sig
            class TimeoutError(Exception): pass
            def handler(signum, frame):
                raise TimeoutError("fetch_ohlcv timed out")
            old_handler = sig.signal(sig.SIGALRM, handler)
            sig.alarm(25)
            try:
                candles = self.client.exchange.fetch_ohlcv(
                    ccxt_symbol,
                    self.config["strategy"]["v2_params"]["main_tf"],
                    limit=200
                )
                return candles
            finally:
                sig.alarm(0)
                sig.signal(sig.SIGALRM, old_handler)
        except Exception as e:
            logger.warning(f"OHLCV fetch failed for {ccxt_symbol}: {e}")
            return []

    def _check_btc_correlation(self):
        """V3: Real-time BTC correlation filter."""
        try:
            btc_1h = self.client.exchange.fetch_ohlcv('BTC/USDT', '1h', limit=3)
            btc_1h_change = (btc_1h[-1][4] - btc_1h[-2][4]) / btc_1h[-2][4] * 100
            
            btc_5m = self.client.exchange.fetch_ohlcv('BTC/USDT', '5m', limit=3)
            btc_5m_change = (btc_5m[-1][4] - btc_5m[-2][4]) / btc_5m[-2][4] * 100
            
            btc_1h_thresh = self.config["strategy"]["v2_params"].get("btc_1h_threshold", -2.0)
            btc_5m_thresh = self.config["strategy"]["v2_params"].get("btc_5m_threshold", -1.0)
            
            if btc_1h_change < btc_1h_thresh:
                logger.warning(f"BTC 1H DROP {btc_1h_change:.1f}% < {btc_1h_thresh}% — BLOCK ALL ENTRIES")
                return False
            if btc_5m_change < btc_5m_thresh:
                logger.warning(f"BTC 5M DROP {btc_5m_change:.1f}% < {btc_5m_thresh}% — PAUSE ENTRIES")
                return False
            if btc_1h_change < -1.0 and btc_5m_change < -0.5:
                logger.warning(f"BTC BEARISH CONFLUENCE 1H:{btc_1h_change:.1f}% 5M:{btc_5m_change:.1f}%")
                return False
            return True
        except Exception as e:
            logger.error(f"BTC correlation check failed: {e}")
            return True

    def _monitor_spread(self, symbol):
        """Continuous spread tracking. Returns spread_pct."""
        try:
            ccxt_symbol = self.client._to_ccxt_symbol(symbol)
            orderbook = self.client.exchange.fetch_order_book(ccxt_symbol, limit=5)
            
            if not orderbook['bids'] or not orderbook['asks']:
                return None
            
            bid = orderbook['bids'][0][0]
            ask = orderbook['asks'][0][0]
            spread_pct = (ask - bid) / bid * 100
            total_bid = sum([b[1] for b in orderbook['bids'][:5]])
            total_ask = sum([a[1] for a in orderbook['asks'][:5]])
            
            self.spread_history.append((time.time(), symbol, spread_pct))
            if len(self.spread_history) > 60:
                self.spread_history = self.spread_history[-60:]
            
            if spread_pct > 0.3:
                logger.warning(f"⚠️ SPREAD {symbol}: {spread_pct:.3f}% | Bid {bid:.4f} Ask {ask:.4f} | BidVol {total_bid:.1f} AskVol {total_ask:.1f}")
                
                if spread_pct > 2.0:
                    freeze_secs = 120
                    self.spread_anomaly_freeze_until = time.time() + freeze_secs
                    logger.critical(f"🛑 SPREAD FREEZE {symbol}: {spread_pct:.3f}% > 2.0% — Trading paused {freeze_secs}s")
            else:
                logger.info(f"📊 Spread {symbol}: {spread_pct:.3f}% | BidVol {total_bid:.1f} AskVol {total_ask:.1f}")
            
            return spread_pct
        except Exception as e:
            logger.error(f"Spread monitor error {symbol}: {e}")
            return None

    def _is_frozen(self):
        """Check if trading is frozen due to spread anomaly."""
        if time.time() < self.spread_anomaly_freeze_until:
            remaining = self.spread_anomaly_freeze_until - time.time()
            return True, remaining
        return False, 0

    def _check_time_filter(self):
        """Check if current time is safe for trading (exchange UTC time)."""
        import datetime
        # Get UTC hour from exchange server time
        try:
            server_time = self.client.exchange.fetch_time()  # milliseconds
            utc_hour = datetime.datetime.utcfromtimestamp(server_time / 1000).hour
        except:
            utc_hour = datetime.datetime.utcnow().hour
        
        # Bad hours in UTC (exchange time)
        # 00:00-02:00 UTC = Asia low liquidity
        # 22:00-24:00 UTC = US session close
        bad_hours = [0, 1, 22, 23]
        
        if utc_hour in bad_hours:
            logger.info(f"⏰ TIME FILTER: UTC {utc_hour}:00 — Low liquidity hours, skip entries")
            return False
        return True

    def run_cycle(self):
        self._cycle += 1
        logger.info(f"--- Cycle #{self._cycle} ---")
        
        # Equity
        try:
            usdt_bal = self.client.get_balance("USDT")
            equity = usdt_bal
            for sym, pos in self.strategy.positions.items():
                try:
                    cur_price = self.client.get_market_price(sym)
                    equity += pos.quantity * cur_price
                except:
                    equity += pos.quantity * pos.entry_price
        except Exception as e:
            logger.error(f"Equity fetch error: {e}")
            notify("ERROR", f"Equity fetch error: {e}")
            return

        # Risk check
        pos_value = 0
        for s, p in self.strategy.positions.items():
            try:
                pos_value += p.quantity * self.client.get_market_price(s)
            except:
                pos_value += p.quantity * p.entry_price
        
        can_trade, reason = self.risk.can_trade(equity, pos_value)
        exposure_blocked = not can_trade
        
        max_pos = self.config["trading"].get("max_positions", 2)
        pos_count = len(self.strategy.positions)
        if pos_count >= max_pos:
            exposure_blocked = True
            logger.warning(f"Max positions reached ({pos_count}/{max_pos})")
        if exposure_blocked:
            logger.warning(f"Trading blocked: {reason}")

        # BTC correlation
        btc_ok = self._check_btc_correlation()
        if not btc_ok:
            exposure_blocked = True

        # Time filter (exchange UTC)
        time_ok = self._check_time_filter()
        if not time_ok:
            exposure_blocked = True

        # Spread anomaly freeze check
        frozen, freeze_remaining = self._is_frozen()
        if frozen:
            logger.warning(f"🛑 FROZEN: spread anomaly — {freeze_remaining:.0f}s remaining")
            exposure_blocked = True

        # === SMART BUY RANKING: collect all candidates, pick the BEST ===
        buy_candidates = []  # [(symbol, amount, meta_dict)]
        
        # Determine BTC regime once per cycle
        btc_regime = "UNKNOWN"
        try:
            btc_candles = self._fetch_candles("BTC/USDT")
            if btc_candles:
                btc_closes = [x[4] for x in btc_candles]
                btc_ema50 = self.strategy._calc_ema(btc_closes, 50)
                btc_ema200 = self.strategy._calc_ema(btc_closes, 200)
                btc_regime = "BULL" if btc_ema50 > btc_ema200 else "BEAR"
        except:
            pass
        
        for symbol in self.watchlist:
            try:
                ccxt_symbol = self.client._to_ccxt_symbol(symbol)
                candles = self._fetch_candles(ccxt_symbol)
                if not candles:
                    continue
                
                self.strategy.exposure_blocked = exposure_blocked
                signal_result, amount, meta = self.strategy.analyze(symbol, candles)
                
                # V3: Spread monitor for active positions
                if symbol in self.strategy.positions:
                    self._monitor_spread(symbol)
                
                if signal_result == "BUY":
                    meta["btc_regime"] = btc_regime
                    buy_candidates.append((symbol, amount, meta))
                elif signal_result == "SELL":
                    exit_reason = meta  # for SELL, meta is the reason string (e.g. "HARD SL")
                    # Execute exit and get slippage
                    result = self._execute_exit_safe(symbol, amount, reason=exit_reason)
                    # Log exit to trade logger
                    if result and "fill_price" in result:
                        pos = self.strategy.positions.get(symbol)
                        if pos:
                            pnl_pct = (result["fill_price"] - pos.entry_price) / pos.entry_price * 100
                            pnl = (result["fill_price"] - pos.entry_price) * pos.quantity
                            log_exit(symbol, result["fill_price"], exit_reason, pnl_pct, pnl)
                    # Notification with slippage
                    if result and "slippage_pct" in result:
                        slp = result["slippage_pct"]
                        slp_usd = result.get("slippage_usd", 0)
                        notify("EXIT", f"{'🛑' if 'HARD' in exit_reason else '🔴' if 'TRAIL' in exit_reason else '🎯'} {exit_reason} {symbol} | Price: ${result['fill_price']:.4f} | Slippage: {slp:.2f}% (${slp_usd:.2f})")
                    elif result:
                        notify("EXIT", f"{'🛑' if 'HARD' in exit_reason else '🔴' if 'TRAIL' in exit_reason else '🎯'} {exit_reason} {symbol} | Executed OK")
            except Exception as e:
                logger.error(f"Error processing {symbol}: {e}")
        
        # Execute the BEST buy candidate (highest score)
        if buy_candidates and not exposure_blocked:
            buy_candidates.sort(key=lambda x: x[2].get("score", 0), reverse=True)  # sort by score desc
            best = buy_candidates[0]
            symbol, amount, meta = best
            score = meta.get("score", 0)
            logger.info(f"🏆 BEST BUY: {symbol} (score {score}) — selected from {len(buy_candidates)} candidate(s)")
            self._execute_buy(symbol, amount, meta=meta)
        elif buy_candidates and exposure_blocked:
            for sym, amt, meta in buy_candidates:
                logger.info(f"BUY signal {sym} (score {meta.get('score',0)}) but blocked")
        
        # Flush trade log buffer to disk (non-blocking, once per cycle)
        cycle_flush()

    def _execute_buy(self, symbol, amount, meta=None):
        if amount < 5.0: return
        
        try:
            free_usdt = self.client.get_balance("USDT")
            if free_usdt < amount:
                logger.info(f"SKIP BUY {symbol}: Insufficient USDT ({free_usdt:.2f} < {amount:.2f})")
                return
        except:
            pass
        
        try:
            asset = symbol.replace("USDT", "")
            existing = self.client.get_balance(asset)
            current_price = self.client.get_market_price(symbol)
            if existing * current_price >= 1.0:
                logger.info(f"SKIP BUY {symbol}: Already hold {existing:.6f} coins")
                return
        except:
            pass
        
        # Spread check for entry
        try:
            ccxt_symbol = self.client._to_ccxt_symbol(symbol)
            ob = self.client.exchange.fetch_order_book(ccxt_symbol, limit=3)
            if ob['bids'] and ob['asks']:
                bid = ob['bids'][0][0]
                ask = ob['asks'][0][0]
                spread_pct = (ask - bid) / bid * 100
                max_spread = self.config["strategy"]["v2_params"].get("max_spread_entry", 0.5)
                if spread_pct > max_spread:
                    logger.info(f"SKIP BUY {symbol}: spread {spread_pct:.2f}% > {max_spread}%")
                    return
        except:
            pass
        
        try:
            res = self.client.buy_market(symbol, amount)
            logger.info(f"BUY {symbol}: {res}")
            notify("BUY", f"🟢 BUY {symbol} | Amount: {amount:.2f} USDT")
            
            asset = symbol.replace("USDT", "")
            time.sleep(1)
            actual_balance = self.client.get_balance(asset)
            actual_price = float(res.get("average", res.get("price", 0)))
            if actual_price <= 0:
                actual_price = self.client.get_market_price(symbol)
            
            self.strategy.add_position(symbol, actual_balance, actual_price)
            logger.info(f"Position recorded {symbol}: {actual_balance} @ {actual_price}")
            
            # Log to trade logger
            if meta:
                log_entry(
                    symbol=symbol,
                    entry_price=actual_price,
                    amount=amount,
                    score=meta.get("score", 0),
                    signals=meta.get("signals", []),
                    atr=meta.get("atr", 0),
                    btc_regime=meta.get("btc_regime", "UNKNOWN"),
                    adx=meta.get("adx", 0),
                )
        except Exception as e:
            logger.error(f"BUY Failed {symbol}: {e}")
            notify("ERROR", f"❌ BUY Failed {symbol}: {e}")

    def _execute_exit_safe(self, symbol, amount, reason=""):
        """V3: Full exit, NO partial fill. Market order + retry. Returns slippage data."""
        MAX_RETRIES = self.config["strategy"]["v2_params"].get("retry_count", 3)
        RETRY_DELAY = self.config["strategy"]["v2_params"].get("retry_delay", 1.0)
        is_critical = "HARD SL" in reason or "TRAILING STOP" in reason
        
        # 🔴 Pre-check: position value must be >= 5 USDT (Tokocrypto min notional)
        try:
            current_price = self.client.get_market_price(symbol)
            pos_value = amount * current_price
            MIN_NOTIONAL = 5.0
            if pos_value < MIN_NOTIONAL:
                msg = f"POSITION TOO SMALL {symbol}: {amount:.6f} × ${current_price:.4f} = ${pos_value:.2f} < ${MIN_NOTIONAL} (min notional). Bot can't sell via API!"
                logger.critical(msg)
                notify("ERROR", f"🚨 {msg} — Manual action required!")
                # Try anyway — exchange might accept it on some pairs
                logger.warning("Attempting sell despite min notional — may fail.")
        except Exception as e:
            logger.warning(f"Could not check position value for {symbol}: {e}")
        
        for attempt in range(MAX_RETRIES):
            try:
                ccxt_symbol = self.client._to_ccxt_symbol(symbol)
                
                # Spread check only for non-critical exits
                if not is_critical:
                    try:
                        ob = self.client.exchange.fetch_order_book(ccxt_symbol, limit=3)
                        if ob['bids'] and ob['asks']:
                            spread_pct = (ob['asks'][0][0] - ob['bids'][0][0]) / ob['bids'][0][0] * 100
                            if spread_pct > 2.0:
                                logger.warning(f"WIDE SPREAD {symbol}: {spread_pct:.2f}%")
                                if attempt < MAX_RETRIES - 1:
                                    time.sleep(1)
                                    continue
                    except:
                        pass
                
                if is_critical:
                    logger.critical(f"FORCE EXIT {symbol}: {amount:.6f} | {reason} | attempt={attempt+1}")
                
                # Execute with latency tracking
                exec_start = time.time()
                res = self.client.place_order(symbol, "SELL", "MARKET", amount)
                exec_end = time.time()
                exec_latency_ms = (exec_end - exec_start) * 1000
                
                fill_price = float(res.get("price", 0))
                if fill_price <= 0:
                    time.sleep(0.5)
                    fill_price = self.client.get_market_price(symbol)
                
                # Calculate slippage
                slippage_pct = 0
                slippage_usd = 0
                try:
                    ob = self.client.exchange.fetch_order_book(ccxt_symbol, limit=1)
                    if ob['bids']:
                        expected = ob['bids'][0][0]
                        slippage_pct = (expected - fill_price) / expected * 100
                        slippage_usd = amount * (expected - fill_price)
                        logger.info(f"EXIT OK {symbol}: {amount:.6f} @ {fill_price:.4f} | Slippage {slippage_pct:.2f}% (${slippage_usd:.2f}) | Latency {exec_latency_ms:.0f}ms | {reason}")
                    else:
                        logger.info(f"EXIT OK {symbol}: {amount:.6f} @ {fill_price:.4f} | Latency {exec_latency_ms:.0f}ms | {reason}")
                except:
                    logger.info(f"EXIT OK {symbol}: {amount:.6f} @ {fill_price:.4f} | Latency {exec_latency_ms:.0f}ms | {reason}")
                
                return {
                    "fill_price": fill_price,
                    "slippage_pct": slippage_pct,
                    "slippage_usd": slippage_usd,
                    "latency_ms": exec_latency_ms,
                    "reason": reason
                }
            except Exception as e:
                logger.error(f"Exit attempt {attempt+1} FAILED {symbol}: {e}")
                notify("ERROR", f"❌ EXIT FAILED {symbol} (attempt {attempt+1}/{MAX_RETRIES}): {e}")
                if attempt < MAX_RETRIES - 1:
                    time.sleep(RETRY_DELAY if not is_critical else 0.5)
                else:
                    logger.critical(f"EXIT FAILED {symbol} after {MAX_RETRIES} attempts — MANUAL ACTION REQUIRED")
                    notify("ERROR", f"🚨 CRITICAL: EXIT FAILED {symbol} — CHECK NOW!")
                    return None
        return None

if __name__ == "__main__":
    if len(sys.argv) < 2: sys.exit(1)
    config = yaml.safe_load(open(sys.argv[1]))
    bot = TradingBot(config)
    bot.run()

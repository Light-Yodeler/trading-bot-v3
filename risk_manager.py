import time
import logging

logger = logging.getLogger("risk_manager")

class RiskManager:
    def __init__(self, config: dict):
        risk = config.get("risk", {})
        self.max_daily_loss_pct = risk.get("max_daily_loss_pct", 5.0)
        self.max_30d_drawdown_pct = risk.get("max_30d_drawdown_pct", 10.0)
        self.max_exposure_pct = risk.get("max_exposure_pct", 70.0)
        self.loss_cooldown_minutes = risk.get("loss_cooldown_minutes", 30)
        
        self.daily_pnl = 0.0
        self._day_start_balance = 0.0
        self._day_start = 0
        self.peak_equity = 0.0
        self._last_loss_time = 0  # timestamp of last realized loss
        self._load_daily_stats()

    def _get_day_start(self):
        """Get start of trading day in WITA (UTC+8)."""
        import datetime
        wita = datetime.timezone(datetime.timedelta(hours=8))
        now = datetime.datetime.now(wita)
        day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        return day_start.timestamp()

    def can_trade(self, equity: float, total_positions_value: float) -> tuple[bool, str]:
        # Reset daily
        day_start = self._get_day_start()
        if day_start > self._day_start:
            self._day_start = day_start
            self._day_start_balance = equity
            self.daily_pnl = 0.0
            logger.info("New trading day (WITA), daily metrics reset")

        # Loss cooldown check
        if self._last_loss_time > 0:
            cooldown_secs = self.loss_cooldown_minutes * 60
            if time.time() - self._last_loss_time < cooldown_secs:
                remaining = int((cooldown_secs - (time.time() - self._last_loss_time)) / 60)
                return False, f"Loss cooldown ({remaining}m remaining)"

        # Drawdown logic
        if self._day_start_balance > 0:
            daily_loss = abs(self.daily_pnl) / self._day_start_balance * 100
            if daily_loss >= self.max_daily_loss_pct:
                return False, f"Daily DD hit ({daily_loss:.1f}%)"

        if equity > self.peak_equity:
            self.peak_equity = equity
            self._save_peak()  # persist peak
        
        if self.peak_equity > 0:
            drawdown = (self.peak_equity - equity) / self.peak_equity * 100
            if drawdown >= self.max_30d_drawdown_pct:
                return False, f"30D Drawdown hit ({drawdown:.1f}%)"

        # Exposure limit
        exposure = (total_positions_value / equity * 100) if equity > 0 else 0
        if exposure >= self.max_exposure_pct:
            return False, f"Max exposure hit ({exposure:.1f}%)"

        return True, "OK"

    def update_pnl(self, realized_pnl: float):
        self.daily_pnl += realized_pnl
        if realized_pnl < 0:
            self._last_loss_time = time.time()
        # Persist daily PnL to file
        self._save_daily_stats()

    def _save_daily_stats(self):
        try:
            import json
            data = {
                "daily_pnl": self.daily_pnl,
                "start_balance": self._day_start_balance,
                "last_reset": self._day_start,
                "peak_equity": self.peak_equity,
                "last_loss_time": self._last_loss_time
            }
            with open("daily_tracker.json", "w") as f:
                json.dump(data, f)
        except:
            pass

    def _save_peak(self):
        """Persist peak_equity separately for fast load."""
        try:
            import json
            with open("peak_equity.json", "w") as f:
                json.dump({"peak_equity": self.peak_equity}, f)
        except:
            pass

    def _load_daily_stats(self):
        try:
            import json
            with open("daily_tracker.json") as f:
                data = json.load(f)
                self.daily_pnl = data.get("daily_pnl", 0.0)
                self._day_start_balance = data.get("start_balance", 0.0)
                self._day_start = data.get("last_reset", 0)
                self.peak_equity = data.get("peak_equity", 0.0)
                self._last_loss_time = data.get("last_loss_time", 0)
        except:
            pass
        # Also try loading peak from separate file (backward compat)
        if self.peak_equity == 0:
            try:
                import json
                with open("peak_equity.json") as f:
                    self.peak_equity = json.load(f).get("peak_equity", 0.0)
            except:
                pass

"""
Tokocrypto API Client (CCXT Wrapper)
=====================================
Uses CCXT under the hood to ensure correct signature and API paths.
"""

import logging
import ccxt
from dataclasses import dataclass

logger = logging.getLogger("toko_api")


class TokoAPIError(Exception):
    """Raised when Tokocrypto API returns an error."""

@dataclass
class Ticker:
    symbol: str
    price: float
    volume: float
    high: float
    low: float
    change_24h: float


class TokocryptoClient:
    def __init__(self, api_key: str, secret: str, base_url: str = None):
        # We initialize CCXT tokocrypto
        self.exchange = ccxt.tokocrypto({
            "apiKey": api_key,
            "secret": secret,
            "timeout": 30000,  # 30s timeout per request
            "options": {
                "defaultType": "spot",
                "createMarketBuyOrderRequiresPrice": False
            }
        })
        # Override URL if customized
        if base_url:
            if isinstance(self.exchange.urls["api"], dict):
                self.exchange.urls["api"]["rest"] = base_url
                self.exchange.urls["api"]["public"] = base_url
            else:
                self.exchange.urls["api"] = base_url

    def get_account(self) -> dict:
        """Get account info formatted to match bot expectations."""
        bal = self.exchange.fetch_balance()
        # Format back to match Binance/Tokocrypto raw struct if needed:
        # { "balances": [ { "asset": "USDT", "free": "9.0" } ] }
        balances_list = []
        for asset, amount in bal.get("free", {}).items():
            balances_list.append({
                "asset": asset,
                "free": str(amount),
                "locked": str(bal.get("used", {}).get(asset, 0.0))
            })
        return {"balances": balances_list}

    def get_balance(self, asset: str = "USDT") -> float:
        """Get free balance of a specific asset."""
        bal = self.exchange.fetch_balance()
        return float(bal.get("free", {}).get(asset, 0.0))

    def get_ticker(self, symbol: str = "") -> dict:
        """Get 24hr ticker."""
        # CCXT symbols are like BTC/USDT. Convert from BTCUSDT.
        ccxt_symbol = self._to_ccxt_symbol(symbol)
        ticker = self.exchange.fetch_ticker(ccxt_symbol)
        # Format back to match API expectations
        return {
            "lastPrice": ticker["last"],
            "priceChangePercent": ticker["percentage"],
            "volume": ticker["baseVolume"],
            "highPrice": ticker["high"],
            "lowPrice": ticker["low"]
        }

    def get_market_price(self, symbol: str) -> float:
        ccxt_symbol = self._to_ccxt_symbol(symbol)
        ticker = self.exchange.fetch_ticker(ccxt_symbol)
        return float(ticker["last"])

    def place_order(
        self,
        symbol: str,
        side: str,          # "BUY" or "SELL"
        order_type: str,    # "LIMIT", "MARKET"
        quantity: float,
        price: float = None,
        time_in_force: str = "GTC",
    ) -> dict:
        ccxt_symbol = self._to_ccxt_symbol(symbol)
        side = side.lower()
        order_type = order_type.lower()
        
        # Always load markets before checking precision
        if not self.exchange.markets:
            self.exchange.load_markets()
            
        market = self.exchange.market(ccxt_symbol)
        
        # For market buy, we must use quoteOrderQty if specified in params,
        # but CCXT handles quoteOrderQty via params.
        params = {}
        if side == "buy" and order_type == "market":
            # Use total USDT amount to buy (quoteOrderQty)
            # Format according to quote precision
            precision = market.get('precision', {}).get('price', 2)
            quantity_str = self.exchange.price_to_precision(ccxt_symbol, quantity)
            params["quoteOrderQty"] = float(quantity_str)
            quantity = None
        else:
            # Selling or Limit order: format base currency quantity
            quantity_str = self.exchange.amount_to_precision(ccxt_symbol, quantity)
            quantity = float(quantity_str)

        if order_type == "market":
            res = self.exchange.create_order(ccxt_symbol, order_type, side, quantity, price, params)
        else:
            res = self.exchange.create_order(ccxt_symbol, order_type, side, quantity, price, params)
        
        return {
            "orderId": res["id"],
            "status": res["status"].upper(),
            "symbol": symbol,
            "price": float(res.get("average", res.get("price", price or 0.0)))
        }

    def cancel_order(self, symbol: str, order_id: int) -> dict:
        ccxt_symbol = self._to_ccxt_symbol(symbol)
        res = self.exchange.cancel_order(str(order_id), ccxt_symbol)
        return res

    def buy_market(self, symbol: str, usdt_amount: float) -> dict:
        """Market buy using USDT amount (quoteOrderQty)."""
        return self.place_order(symbol, "BUY", "MARKET", usdt_amount)

    def sell_market(self, symbol: str, coin_quantity: float) -> dict:
        """Market sell using coin quantity."""
        return self.place_order(symbol, "SELL", "MARKET", coin_quantity)

    def get_open_orders(self, symbol: str = "") -> list:
        ccxt_symbol = self._to_ccxt_symbol(symbol) if symbol else None
        orders = self.exchange.fetch_open_orders(ccxt_symbol)
        return [{"orderId": o["id"], "symbol": symbol} for o in orders]

    def _to_ccxt_symbol(self, symbol: str) -> str:
        if not symbol:
            return None
        if "/" in symbol:
            return symbol
        # E.g. DOGEUSDT -> DOGE/USDT
        if symbol.endswith("USDT"):
            return symbol[:-4] + "/USDT"
        if symbol.endswith("USDC"):
            return symbol[:-4] + "/USDC"
        if symbol.endswith("IDR"):
            return symbol[:-3] + "/IDR"
        return symbol

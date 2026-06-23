#!/usr/bin/env python3
"""Detect "pump" coins: Binance 24h ticker >30% price change.
Output top 10 by change percent.
"""
import json, sys, urllib.request

API_URL = "https://api.binance.com/api/v3/ticker/24hr"
THRESHOLD = 30.0  # percent
TOP_N = 10

def fetch():
    with urllib.request.urlopen(API_URL, timeout=10) as resp:
        data = resp.read().decode()
    return json.loads(data)

def main():
    try:
        tickers = fetch()
    except Exception as e:
        print(f"Error fetching data: {e}")
        sys.exit(1)
    pumps = []
    for t in tickers:
        try:
            change = float(t.get("priceChangePercent", "0"))
            if change >= THRESHOLD:
                pumps.append({
                    "symbol": t.get("symbol"),
                    "price": float(t.get("lastPrice", "0")),
                    "change": change,
                    "volume": float(t.get("quoteVolume", "0"))
                })
        except Exception:
            continue
    if not pumps:
        print("Tidak ada koin dengan kenaikan >30% dalam 24h.")
        return
    pumps.sort(key=lambda x: x["change"], reverse=True)
    print(f"Koin pump > {THRESHOLD}% (top {TOP_N}):")
    for p in pumps[:TOP_N]:
        print(f"{p['symbol']:<12} price ${p['price']:.6f} change {p['change']:+.2f}% volume {p['volume'] / 1e6:.1f}M")

if __name__ == "__main__":
    main()

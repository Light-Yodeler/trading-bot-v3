#!/usr/bin/env python3
"""Query Tokocrypto account balance — direct signed API calls."""
import hmac, hashlib, json, time, urllib.request, urllib.parse

API_KEY="a468f7d0fB2c67Da44841C1e0c8365e5livP52Y20K0qT7YeUD09TuMoFOFfhkxd"
API_SECRET="c0Ca0b5Ff3FcCa2ac8b4208C3FBDBA45pJ8rgzdi0lykIpIXGARHsRCWDIDL4IG5"
BASE = "https://www.tokocrypto.com"

def sign(endpoint, params=None):
    if params is None:
        params = {}
    params['timestamp'] = int(time.time() * 1000)
    qs = '&'.join(f"{k}={v}" for k, v in sorted(params.items()))
    sig = hmac.new(API_SECRET.encode(), qs.encode(), hashlib.sha256).hexdigest()
    url = f"{BASE}{endpoint}?{qs}&signature={sig}"
    req = urllib.request.Request(url, headers={"X-MBX-APIKEY": API_KEY})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read().decode())

def get(endpoint, params=None):
    url = f"{BASE}{endpoint}"
    if params:
        url += '?' + urllib.parse.urlencode(params)
    req = urllib.request.Request(url)
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read().decode())

# 1) Account info (private, signed)
print("=== ACCOUNT INFO ===")
acct = sign("/sapi/v1/account")
print(f"Can trade: {acct.get('canTrade')}")

# Filter non-zero
balances = [b for b in acct.get('balances', []) if float(b.get('free',0)) > 0 or float(b.get('locked',0)) > 0]

print(f"\n{'Asset':<8} {'Free':<18} {'Locked':<18} {'Total':<18}")
print("-"*62)
for b in sorted(balances, key=lambda x: float(x['free'])+float(x['locked']), reverse=True):
    t = float(b['free']) + float(b['locked'])
    print(f"{b['asset']:<8} {b['free']:<18} {b['locked']:<18} {t:<18.8f}")

# 2) Wallet exposure
print("\n\n=== WALLET EXPOSURE (USDT Value) ===")
# Get prices for assets we hold
ticker = get("/api/v3/ticker/price")
prices = {}
for t in ticker:
    prices[t['symbol']] = float(t['price'])

total_usdt = 0.0
exposures = []
for b in balances:
    asset = b['asset']
    total = float(b['free']) + float(b['locked'])
    if total == 0:
        continue

    if asset == 'USDT':
        usdt_val = total
    elif asset == 'USDC':
        usdt_val = total  # ~1:1 with USDT
    else:
        pair = f"{asset}USDT"
        if pair in prices:
            usdt_val = total * prices[pair]
        elif f"{asset}USDC" in prices:
            usdt_val = total * prices[f"{asset}USDC"]
        else:
            usdt_val = 0.0

    total_usdt += usdt_val
    exposures.append((asset, total, usdt_val))

print(f"{'Asset':<8} {'Balance':<18} {'USDT Val':<14} {'% Wallet':<10}")
print("-"*50)
for asset, bal, val in sorted(exposures, key=lambda x: x[2], reverse=True):
    pct = (val / total_usdt * 100) if total_usdt > 0 else 0
    print(f"{asset:<8} {bal:<18.8f} {val:<14.2f} {pct:<10.2f}")
print("-"*50)
print(f"{'TOTAL':<8} {'':<18} {total_usdt:<14.2f} {'100%':<10}")

# 3) Open positions
print("\n\n=== OPEN POSITIONS (non-USDT/USDC) ===")
positions = [x for x in exposures if x[0] not in ('USDT','USDC') and x[2] > 0]
if positions:
    for asset, bal, val in positions:
        pct = val / total_usdt * 100
        print(f"  {asset:<8} {bal:<14.8f} = {val:<12.2f} USDT  ({pct:.2f}% of wallet)")
else:
    print("  No open positions (only stablecoins held)")

# 4) Open orders
print("\n\n=== OPEN ORDERS ===")
try:
    orders = sign("/api/v3/openOrders")
    if orders:
        for o in orders:
            print(f"  #{o['orderId']} | {o['symbol']} | {o['side']} {o['type']} | qty={o['origQty']} @ {o.get('price','?')}")
    else:
        print("  No open orders.")
except Exception as e:
    print(f"  Error: {e}")

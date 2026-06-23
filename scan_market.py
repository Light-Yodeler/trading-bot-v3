#!/usr/bin/env python3
"""Scan top 25 volume coins for entry signals."""
import ccxt, numpy as np, time, json, sys

exchange = ccxt.tokocrypto({'enableRateLimit': True, 'options': {'defaultType': 'spot'}})
tickers = exchange.fetch_tickers()
usdt = {s: t for s, t in tickers.items() if s.endswith('/USDT') and t.get('quoteVolume', 0) and t['quoteVolume'] > 500_000}
top = sorted(usdt.items(), key=lambda x: x[1]['quoteVolume'], reverse=True)[:25]
syms = [s for s, _ in top]
wl = ['DOGE/USDT','XLM/USDT','AVAX/USDT','ENA/USDT','BTC/USDT','XRP/USDT','SOL/USDT']

results = []
for s in syms:
    try:
        time.sleep(0.3)
        candles = exchange.fetch_ohlcv(s, '5m', limit=200)
        if len(candles) < 100: continue
        c = np.array([x[4] for x in candles])
        h = np.array([x[2] for x in candles])
        l = np.array([x[3] for x in candles])
        v = np.array([x[5] for x in candles])
        
        up = np.diff(h); dn = -np.diff(l)
        pdm = np.where((up > dn) & (up > 0), up, 0)
        ndm = np.where((dn > up) & (dn > 0), dn, 0)
        tr = np.maximum(h[1:]-l[1:], np.maximum(np.abs(h[1:]-c[:-1]), np.abs(l[1:]-c[:-1])))
        s14 = np.mean(tr[-14:])
        pd = 100*np.mean(pdm[-14:])/s14 if s14 > 0 else 0
        nd = 100*np.mean(ndm[-14:])/s14 if s14 > 0 else 0
        d = pd+nd
        adx = 100*abs(pd-nd)/d if d > 0 else 0
        
        d2 = np.diff(c); g = np.where(d2>0,d2,0); ls = np.where(d2<0,-d2,0)
        ag = np.mean(g[-14:]); al = np.mean(ls[-14:])
        rsi = 100-100/(1+ag/al) if al > 0 else 100
        
        k50 = 2/51; e50 = c[0]
        for x in c[1:]: e50 = x*k50 + e50*(1-k50)
        k200 = 2/201; e200 = c[0]
        for x in c[1:]: e200 = x*k200 + e200*(1-k200)
        
        vr = v[-1]/np.mean(v[-20:]) if np.mean(v[-20:]) > 0 else 0
        price = c[-1]; bull = e50 > e200
        vol_m = usdt[s]['quoteVolume'] / 1e6
        
        passed = adx >= 20 and 30 < rsi < 55 and bull and price <= e50*1.01 and vr >= 1.0
        soft = adx >= 25 and 30 < rsi < 60 and bull and vr >= 0.8
        
        results.append({
            'sym': s, 'adx': round(adx,1), 'rsi': round(rsi,1),
            'bull': bull, 'price': round(price,4), 'e50': round(e50,4),
            'vr': round(vr,2), 'vol_m': round(vol_m,1),
            'passed': passed, 'soft': soft, 'wl': s in wl
        })
    except Exception as e:
        pass

results.sort(key=lambda x: x['adx'], reverse=True)
for r in results:
    star = "⭐" if r['wl'] else "  "
    trend = "BULL" if r['bull'] else "BEAR"
    if r['passed']: status = "✅ PASS"
    elif r['soft']: status = "🟡 CLOSE"
    else: status = "❌"
    print(f"{star} {r['sym']:<12} ADX={r['adx']:>5.1f} RSI={r['rsi']:>5.1f} {trend:>4} Vol={r['vr']:.2f}x ${r['vol_m']:.1f}M | {status}")

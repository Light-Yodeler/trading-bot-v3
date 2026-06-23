#!/usr/bin/env python3
import ccxt, numpy as np, time
exchange = ccxt.tokocrypto({'enableRateLimit': True, 'options': {'defaultType': 'spot'}})
watchlist = ['DOGE/USDT','XLM/USDT','AVAX/USDT','ENA/USDT','BTC/USDT','XRP/USDT','SOL/USDT']

def adx_calc(h,l,c,p=14):
    if len(c)<p+1: return 0
    up=np.diff(h);dn=-np.diff(l)
    pdm=np.where((up>dn)&(up>0),up,0);ndm=np.where((dn>up)&(dn>0),dn,0)
    tr=np.maximum(h[1:]-l[1:],np.maximum(np.abs(h[1:]-c[:-1]),np.abs(l[1:]-c[:-1])))
    s=np.mean(tr[-p:])
    pd=100*np.mean(pdm[-p:])/s if s>0 else 0;nd=100*np.mean(ndm[-p:])/s if s>0 else 0
    d=pd+nd;return 100*abs(pd-nd)/d if d>0 else 0

def ema(d,p):
    k=2/(p+1);e=d[0]
    for x in d[1:]:e=x*k+e*(1-k)
    return e

print("KAPAN ENTRY BARU?")
print("="*50)

for s in watchlist:
    try:
        time.sleep(0.3)
        ticker = exchange.fetch_ticker(s)
        candles = exchange.fetch_ohlcv(s, '5m', limit=200)
        if len(candles) < 100: continue
        c = np.array([x[4] for x in candles]);h = np.array([x[2] for x in candles]);l = np.array([x[3] for x in candles]);v = np.array([x[5] for x in candles])
        adx = adx_calc(h,l,c)
        d=np.diff(c);g=np.where(d>0,d,0);ls=np.where(d<0,-d,0)
        ag=np.mean(g[-14:]);al=np.mean(ls[-14:])
        rsi=100-100/(1+ag/al) if al>0 else 100
        e50=ema(c,50);e200=ema(c,200)
        vr=v[-1]/np.mean(v[-20:]) if np.mean(v[-20:])>0 else 0
        price=ticker['last'];bull=e50>e200
        asset = s.replace('/USDT','')

        f_adx = adx >= 20
        f_rsi = 30 < rsi < 55
        f_bull = bull
        f_vol = vr >= 1.0
        passed = f_adx and f_rsi and f_bull and f_vol

        blockers = []
        if not f_adx: blockers.append("ADX low")
        if not f_rsi:
            if rsi <= 30: blockers.append("RSI oversold")
            else: blockers.append("RSI high")
        if not f_bull: blockers.append("BEAR trend")
        if not f_vol: blockers.append("Volume low")

        status = "READY" if passed else "BLOCKED: " + " + ".join(blockers)
        adx_mark = "ok" if f_adx else "X"
        rsi_mark = "ok" if f_rsi else "X"
        bull_mark = "ok" if f_bull else "X"
        vol_mark = "ok" if f_vol else "X"

        print(f"\n{asset}: ${price:.4f}")
        print(f"  ADX={adx:.1f}[{adx_mark}] RSI={rsi:.1f}[{rsi_mark}] {'BULL' if bull else 'BEAR'}[{bull_mark}] Vol={vr:.2f}x[{vol_mark}]")
        print(f"  -> {status}")
    except Exception as e:
        print(f"\n{s}: ERROR - {e}")

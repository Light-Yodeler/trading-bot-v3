import ccxt
import yaml
import json
import os
import datetime

def get_today_pnl():
    cfg = yaml.safe_load(open('config.yaml'))
    ex = ccxt.tokocrypto({'apiKey': cfg['api']['key'], 'secret': cfg['api']['secret']})
    bal = ex.fetch_balance()
    
    # Calculate current equity
    equity = bal['free'].get('USDT', 0.0) + bal['used'].get('USDT', 0.0)
    for asset, amount in bal.get('total', {}).items():
        if asset != 'USDT' and float(amount) > 0.01:
            try:
                ticker = ex.fetch_ticker(f"{asset}/USDT")
                equity += float(amount) * ticker['last']
            except:
                pass
                
    # Track starting equity in JSON
    today_str = datetime.date.today().isoformat()
    tracker_path = 'daily_tracker.json'
    
    tracker = {}
    if os.path.exists(tracker_path):
        try:
            tracker = json.load(open(tracker_path))
        except:
            pass
            
    # If no record for today, set current equity as start (or use yesterday's end)
    if today_str not in tracker:
        tracker[today_str] = equity
        with open(tracker_path, 'w') as f:
            json.dump(tracker, f)
            
    start_equity = tracker[today_str]
    pnl = equity - start_equity
    pnl_pct = (pnl / start_equity * 100) if start_equity > 0 else 0.0
    return pnl, pnl_pct, equity

if __name__ == '__main__':
    pnl, pnl_pct, equity = get_today_pnl()
    print(f"Equity: {equity:.4f} USDT | Today PnL: {pnl:+.4f} USDT ({pnl_pct:+.2f}%)")

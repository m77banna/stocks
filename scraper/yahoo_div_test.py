"""One-off experiment: Yahoo dividend history (adjusted), splits and last close for every ticker."""
import json
import time
import datetime
from pathlib import Path

import yfinance as yf

ROOT = Path(__file__).resolve().parent.parent
tickers = json.loads((ROOT / "data" / "tickers.json").read_text(encoding="utf-8"))
out = {"ran_at": datetime.datetime.now(datetime.timezone.utc).isoformat(), "stocks": {}}
cut = datetime.datetime.now() - datetime.timedelta(days=800)
for t in tickers:
    sym = t["symbol"]
    time.sleep(0.25)
    try:
        tk = yf.Ticker(sym + ".CA")
        d = tk.dividends
        divs = [{"date": str(i.date()), "amount": round(float(v), 4)} for i, v in d.items() if i.to_pydatetime().replace(tzinfo=None) >= cut] if d is not None and len(d) else []
        sp = tk.splits
        spl = [{"date": str(i.date()), "ratio": float(v)} for i, v in sp.items() if i.to_pydatetime().replace(tzinfo=None) >= cut - datetime.timedelta(days=700)] if sp is not None and len(sp) else []
        h = tk.history(period="5d", auto_adjust=False)
        last = round(float(h["Close"].iloc[-1]), 3) if len(h) else None
        out["stocks"][sym] = {"divs": divs, "splits": spl, "last_close": last}
    except Exception as e:  # noqa: BLE001
        out["stocks"][sym] = {"error": str(e)[:100]}
(ROOT / "data" / "yahoo_div_test.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
print("done", len(out["stocks"]))

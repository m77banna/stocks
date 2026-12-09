"""
Fetches everything shown on the portfolio page for the tickers in data/tickers.json
and writes data/latest.json. Nothing in the output is typed by hand:

* price, daily and 1-year change, market cap, growth / margin / ROE / debt / cash, 52-week range, names (English and Arabic), P/E, EPS, PEG, analyst targets and dividends come from TradingView's public EGX scanner (delayed ~15 minutes);
* dividend records TradingView lacks are filled from Yahoo Finance.
Only values shown on the page are collected.

If the main TradingView request fails, the existing latest.json is left untouched.
"""
import json
import re
import sys
import time
import datetime
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
TICKERS_FILE = ROOT / "data" / "tickers.json"
OUTPUT_FILE = ROOT / "data" / "latest.json"

URL = "https://scanner.tradingview.com/egypt/scan"
HEADERS = {
    "Content-Type": "application/json",
    "Origin": "https://www.tradingview.com",
    "Referer": "https://www.tradingview.com/",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
}
COLUMN_SETS = [
    ["close", "market_cap_basic", "description", "price_earnings_ttm"],
    ["close", "market_cap_basic", "description"],
    ["close", "market_cap_basic"],
    ["close"],
]
EXTRA_COLUMNS = [
    "earnings_per_share_basic_ttm", "earnings_per_share_diluted_fy", "net_income_ttm", "net_income_fy",
    "price_target_average", "price_target_high", "price_target_low", "recommendation_total",
    "dividend_ex_date_recent", "dividend_payment_date_recent", "dividend_amount_recent", "dividends_yield_current",
    "earnings_per_share_diluted_yoy_growth_ttm", "earnings_per_share_diluted_yoy_growth_fy", "net_income_yoy_growth_fy",
]


def post(body, timeout=30):
    return requests.post(URL, json=body, headers=HEADERS, timeout=timeout)


def symbols_body(tickers, columns):
    return {"symbols": {"tickers": ["EGX:" + t["symbol"] for t in tickers], "query": {"types": []}}, "columns": columns}


def fetch(tickers):
    for cols in COLUMN_SETS:
        r = post(symbols_body(tickers, cols))
        if r.status_code == 200:
            return cols, r.json().get("data", [])
        print(f"[warn] columns {cols}: HTTP {r.status_code} {r.text[:150]}")
    return None, None


def fetch_columns(tickers, columns, label, options=None):
    """Optional data in a separate request, so a failure never affects prices."""
    try:
        body = symbols_body(tickers, columns)
        if options:
            body["options"] = options
        r = post(body)
        if r.status_code != 200:
            print(f"[warn] {label}: HTTP {r.status_code}")
            return {}
        return {row["s"].split(":", 1)[1]: dict(zip(columns, row["d"])) for row in r.json().get("data", [])}
    except Exception as e:  # noqa: BLE001
        print(f"[warn] {label} failed: {e}")
        return {}


FUND_FIELDS = [
    "total_revenue_yoy_growth_ttm", "total_revenue_yoy_growth_fy", "net_margin_ttm", "total_revenue_fy",
    "debt_to_equity_fq", "debt_to_equity_fy", "return_on_equity_fq", "total_equity_fy",
    "price_52_week_high", "price_52_week_low",
    "cash_n_short_term_invest_fq", "cash_n_short_term_invest_fy",
]


def fetch_fundamentals(tickers):
    """One request per field, so a field TradingView does not support can never break the others."""
    out = {}
    for f in FUND_FIELDS:
        got = fetch_columns(tickers, [f], f"fundamental {f}")
        for sym, row in got.items():
            out.setdefault(sym, {})[f] = row.get(f)
    return out


def ts_to_date(v):
    if v is None:
        return None
    try:
        return datetime.datetime.fromtimestamp(float(v), datetime.timezone.utc).strftime("%Y-%m-%d")
    except (ValueError, OSError, OverflowError):
        return None


def pick_pe(price, cap, ex, pe_ttm):
    """Best available P/E and where it came from (most current basis first)."""
    if pe_ttm is not None and pe_ttm > 0:
        return float(pe_ttm), "ttm"
    eps_ttm, eps_fy = ex.get("earnings_per_share_basic_ttm"), ex.get("earnings_per_share_diluted_fy")
    ni_ttm, ni_fy = ex.get("net_income_ttm"), ex.get("net_income_fy")
    if eps_ttm is not None and eps_ttm > 0 and price:
        return price / eps_ttm, "eps_ttm"
    if ni_ttm is not None and ni_ttm > 0 and cap:
        return cap * 1e9 / ni_ttm, "ni_ttm"
    if eps_fy is not None and eps_fy > 0 and price:
        return price / eps_fy, "eps_fy"
    if ni_fy is not None and ni_fy > 0 and cap:
        return cap * 1e9 / ni_fy, "ni_fy"
    return None, None


def yahoo_dividends(symbols):
    """Last dividend per symbol from Yahoo Finance, only for the symbols TradingView has no record for."""
    out = {}
    if not symbols:
        return out
    try:
        import yfinance as yf
    except Exception as e:  # noqa: BLE001
        print(f"[warn] yfinance unavailable: {e}")
        return out
    for sym in symbols:
        time.sleep(0.5)
        try:
            d = yf.Ticker(sym + ".CA").dividends
            if d is not None and len(d):
                idx, val = list(d.items())[-1]
                out[sym] = (str(idx.date()), round(float(val), 3))
        except Exception as e:  # noqa: BLE001
            print(f"[warn] yahoo dividends {sym}: {e}")
    return out


def main():
    tickers = json.loads(TICKERS_FILE.read_text(encoding="utf-8"))
    cols, data = fetch(tickers)
    if data is None:
        print("TradingView request failed; keeping the existing latest.json")
        sys.exit(1)
    rows = {row["s"].split(":", 1)[1]: dict(zip(cols, row["d"])) for row in data}
    change = fetch_columns(tickers, ["change"], "daily change")
    perf = fetch_columns(tickers, ["Perf.Y"], "1-year performance")
    arabic = fetch_columns(tickers, ["description"], "Arabic names", {"lang": "ar"})
    fund = fetch_fundamentals(tickers)
    extra = fetch_columns(tickers, EXTRA_COLUMNS, "extra fields")

    stocks = []
    for t in tickers:
        sym = t["symbol"]
        r = rows.get(sym)
        if not r or r.get("close") is None:
            stocks.append({"symbol": sym, "error": "no_data"})
            continue
        item = {"symbol": sym, "price": round(float(r["close"]), 3)}
        cap = round(r["market_cap_basic"] / 1e9, 2) if r.get("market_cap_basic") else None
        if cap:
            item["cap_bn"] = cap
        if r.get("description"):
            item["name"] = r["description"]
        ex = extra.get(sym, {})

        pe, src = pick_pe(item["price"], cap, ex, r.get("price_earnings_ttm"))
        if pe is not None:
            item["pe"], item["pe_src"] = round(pe, 2), src
            item["eps"] = round(item["price"] / pe, 3)  # same earnings basis as the P/E
            growth, gbasis = None, None
            for key, tag in (("ttm", "last 12 months"), ("fy", "last fiscal year")):
                v = ex.get(f"earnings_per_share_diluted_yoy_growth_{key}")
                if v is not None:
                    growth, gbasis = float(v), tag
                    break
            if growth is not None:
                item["eps_growth"], item["eps_growth_basis"] = round(growth, 1), gbasis
                if growth > 0:  # PEG is meaningless when earnings are not growing
                    item["peg"] = round(pe / growth, 2)
        if ex.get("price_target_average"):
            item["target"] = round(float(ex["price_target_average"]), 2)
            if ex.get("price_target_low"):
                item["target_lo"] = round(float(ex["price_target_low"]), 2)
            if ex.get("price_target_high"):
                item["target_hi"] = round(float(ex["price_target_high"]), 2)
            if ex.get("recommendation_total"):
                item["target_n"] = int(ex["recommendation_total"])
        if ex.get("net_income_fy") is not None:
            item["ni_fy"] = round(float(ex["net_income_fy"]))
            if ex.get("net_income_yoy_growth_fy") is not None:
                item["ni_growth"] = round(float(ex["net_income_yoy_growth_fy"]), 1)
        if ex.get("dividend_amount_recent") and ts_to_date(ex.get("dividend_ex_date_recent")):
            item["div_amt"] = round(float(ex["dividend_amount_recent"]), 3)
            item["div_date"] = ts_to_date(ex["dividend_ex_date_recent"])
            item["div_src"] = "TradingView"
            if ts_to_date(ex.get("dividend_payment_date_recent")):
                item["div_pay"] = ts_to_date(ex["dividend_payment_date_recent"])
            if ex.get("dividends_yield_current") is not None:
                item["div_yield"] = round(float(ex["dividends_yield_current"]), 2)
        if sym in change and change[sym].get("change") is not None:
            item["change_pct"] = round(float(change[sym]["change"]), 2)
        if sym in perf and perf[sym].get("Perf.Y") is not None:
            item["perf_y"] = round(float(perf[sym]["Perf.Y"]), 2)
        fd = fund.get(sym, {})
        rg, rg_basis = fd.get("total_revenue_yoy_growth_ttm"), "last 12 months"
        if rg is None:
            rg, rg_basis = fd.get("total_revenue_yoy_growth_fy"), "last fiscal year"
        if rg is not None:
            item["rev_growth"], item["rev_growth_basis"] = round(float(rg), 2), rg_basis
        nm, nm_basis = fd.get("net_margin_ttm"), "last 12 months"
        if nm is None and ex.get("net_income_fy") is not None and fd.get("total_revenue_fy"):
            nm, nm_basis = ex["net_income_fy"] / fd["total_revenue_fy"] * 100, "last fiscal year"
        if nm is not None:
            item["net_margin"], item["net_margin_basis"] = round(float(nm), 2), nm_basis
        roe, roe_basis = fd.get("return_on_equity_fq"), "latest reported period"
        if roe is None and ex.get("net_income_fy") is not None and fd.get("total_equity_fy"):
            roe, roe_basis = ex["net_income_fy"] / fd["total_equity_fy"] * 100, "last fiscal year profit / equity"
        if roe is not None:
            item["roe"], item["roe_basis"] = round(float(roe), 2), roe_basis
        de = fd.get("debt_to_equity_fq") if fd.get("debt_to_equity_fq") is not None else fd.get("debt_to_equity_fy")
        if de is not None:
            item["de"] = round(float(de), 2)
        cash, cash_basis = fd.get("cash_n_short_term_invest_fq"), "latest reported period"
        if cash is None:
            cash, cash_basis = fd.get("cash_n_short_term_invest_fy"), "last fiscal year"
        if cash is not None:
            item["cash"], item["cash_basis"] = round(float(cash)), cash_basis
        if fd.get("price_52_week_high") is not None and fd.get("price_52_week_low") is not None:
            item["hi52"], item["lo52"] = round(float(fd["price_52_week_high"]), 3), round(float(fd["price_52_week_low"]), 3)
        name_ar = (arabic.get(sym) or {}).get("description")
        if name_ar and re.search(r"[\u0600-\u06FF]", name_ar):
            item["name_ar"] = name_ar
        stocks.append(item)

    missing = [s["symbol"] for s in stocks if "error" not in s and "div_amt" not in s]
    ydiv = yahoo_dividends(missing)
    for s in stocks:
        if s["symbol"] in ydiv:
            s["div_date"], s["div_amt"] = ydiv[s["symbol"]]
            s["div_src"] = "Yahoo Finance"

    out = {
        "updated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "source": "TradingView (delayed ~15 min); dividends gaps from Yahoo Finance",
        "stocks": stocks,
    }
    OUTPUT_FILE.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    ok = sum(1 for s in stocks if "error" not in s)
    print(f"Wrote {OUTPUT_FILE} - {ok}/{len(stocks)} tickers")


if __name__ == "__main__":
    main()

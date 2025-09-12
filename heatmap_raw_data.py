#!/usr/bin/env python3
"""
Coinglass Model-2 heatmap monitor — SNAPSHOT MODE
(Wide rows; one spreadsheet per coin; Imb + AboveUSD + BelowUSD per (TF × window)).

- One row per minute per coin: [Date, Time, Price, (Imb/Above/Below for each TF×window)...]
- Uses ONLY the *latest time slice* (max x_index) from liquidation_leverage_data.
- Creates headers on first run; uses append_rows (no huge pre-allocation).
- One Google Sheets append per coin per loop.

ENV expected:
  COINGLASS_API_KEY
  GOOGLE_SA_JSON
  GOOGLE_SHEETS_ID_BTC
  GOOGLE_SHEETS_ID_ETH
  GOOGLE_SHEETS_ID_SOL
  GOOGLE_SHEETS_ID_XRP
  (optional) GOOGLE_SHEETS_TAB   # default "Data"

Requirements:
  pip install requests python-dotenv gspread google-auth
"""

import os, time, math, argparse, requests, datetime as dt
from collections import defaultdict

# Optional: load .env
try:
    from dotenv import load_dotenv
    load_dotenv(override=True)
except Exception:
    pass

# ========== CONFIG ==========
API_HOST = "https://open-api-v4.coinglass.com"
COIN_ENDPOINT = "/api/futures/liquidation/aggregated-heatmap/model2"
PAIR_ENDPOINT = "/api/futures/liquidation/heatmap/model2"

WATCH_COINS = ["BTC", "ETH", "SOL", "XRP"]
TIMEFRAMES  = ["12h", "24h", "72h", "7d"]  # extend as needed

# Windows to compute (you can override via --windows or --window)
DEFAULT_WINDOW_PCTS = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 12, 14, 16, 18, 20]

# Snapshot cell filter (ignore tiny cells in the latest column). Set to 0 to disable.
SNAPSHOT_MIN_CELL_USD = float(os.getenv("SNAPSHOT_MIN_CELL_USD", "0"))

PER_REQUEST_PAUSE   = 0.5   # seconds between API calls (politeness)
DEFAULT_INTERVAL_S  = 60    # seconds between loops

# ========== Headers / Schema ==========
HEADER_ROW = 1

def build_headers(windows, timeframes):
    """
    Base: Date, Time, Price
    Then for each timeframe & window: Imb_{tf}_±w, AboveUSD_{tf}_±w, BelowUSD_{tf}_±w
    """
    base = ["Date", "Time", "Price"]
    cols = []
    for tf in timeframes:
        for w in windows:
            w_i = int(w)
            cols.extend([
                f"Imb_{tf}_±{w_i}",
                f"AboveUSD_{tf}_±{w_i}",
                f"BelowUSD_{tf}_±{w_i}",
            ])
    return base + cols

SHEET_HEADERS = build_headers(DEFAULT_WINDOW_PCTS, TIMEFRAMES)

# ========== Google Sheets Helpers ==========
def _get_gspread_client():
    creds_path = os.getenv("GOOGLE_SA_JSON")
    if not creds_path:
        raise RuntimeError("Missing GOOGLE_SA_JSON")
    if not os.path.exists(creds_path):
        raise RuntimeError(f"GOOGLE_SA_JSON not found: {creds_path}")
    from google.oauth2.service_account import Credentials
    import gspread
    scopes = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive",
    ]
    creds = Credentials.from_service_account_file(creds_path, scopes=scopes)
    return gspread.authorize(creds)

def _sheet_id_for_coin(coin: str) -> str:
    env_map = {
        "BTC": "GOOGLE_SHEETS_ID_BTC",
        "ETH": "GOOGLE_SHEETS_ID_ETH",
        "SOL": "GOOGLE_SHEETS_ID_SOL",
        "XRP": "GOOGLE_SHEETS_ID_XRP",
    }
    var = env_map.get(coin.upper())
    sid = os.getenv(var or "")
    if not sid:
        raise RuntimeError(f"Missing {var} for coin {coin}")
    return sid

def _open_ws_for_coin(coin: str):
    import gspread  # ensured by _get_gspread_client()
    gc = _get_gspread_client()
    sh = gc.open_by_key(_sheet_id_for_coin(coin))
    tab = os.getenv("GOOGLE_SHEETS_TAB", "Data")
    try:
        ws = sh.worksheet(tab)
    except Exception:
        ws = sh.add_worksheet(title=tab, rows=2, cols=len(SHEET_HEADERS))
    # Ensure headers on row 1
    values = ws.get_values(f"A{HEADER_ROW}:ZZ{HEADER_ROW}")
    current = (values[0] if values else [])
    if current[:len(SHEET_HEADERS)] != SHEET_HEADERS:
        ws.update(range_name="A1", values=[SHEET_HEADERS])
    return ws

def append_row_for_coin(coin: str, row_values: list):
    ws = _open_ws_for_coin(coin)
    ws.append_rows([row_values], value_input_option="RAW")

# ========== API / Computation Helpers ==========
def now_utc() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)

def get_api_key() -> str:
    k = os.getenv("COINGLASS_API_KEY")
    if not k:
        raise RuntimeError("Missing COINGLASS_API_KEY in env")
    return k

def timeframe_variants(tf: str):
    """Generate acceptable range/interval variants for the API."""
    tf = tf.strip().lower()
    variants = {tf}
    if tf.endswith("h"):
        n = int(tf[:-1])
        variants |= {f"{n}hour", f"{n} hours"}
        if n % 24 == 0:
            d = n // 24
            variants |= {f"{d}d", f"{d}day", f"{d} days"}
    # Common aliases
    order = ["12h","24h","72h","7d","1d","3d","12hour","24hour","72hour",
             "12 hours","24 hours","72 hours","7day","7 day","1day","3day"]
    return [v for v in order if v in variants]

def try_fetch(url, headers, params):
    r = requests.get(url, headers=headers, params=params, timeout=25)
    try:
        j = r.json()
    except Exception:
        j = {}
    return r, j

def fetch_coin_model2_raw(currency: str, timeframe: str):
    headers = {"CG-API-KEY": get_api_key(), "accept": "application/json"}
    url = f"{API_HOST}{COIN_ENDPOINT}"
    param_options = []
    for v in timeframe_variants(timeframe):
        param_options += [
            {"currency": currency, "range": v},
            {"symbol":  currency,  "range": v},
            {"coin":    currency,  "range": v},
            {"currency": currency, "interval": v},
        ]
    last = None
    for params in param_options:
        r, j = try_fetch(url, headers, params)
        if r.status_code == 200 and str(j.get("code")) == "0" and "data" in j:
            return j["data"], params, "coin"
        last = f"coin fail: http={r.status_code}, code={j.get('code')}, msg={j.get('msg')}, params={params}"
    raise RuntimeError(last or "coin endpoint failed")

def fetch_pair_model2_raw(symbol_pair: str, timeframe: str):
    headers = {"CG-API-KEY": get_api_key(), "accept": "application/json"}
    url = f"{API_HOST}{PAIR_ENDPOINT}"
    param_options = []
    for v in timeframe_variants(timeframe):
        param_options += [
            {"symbol": symbol_pair, "range": v},
            {"symbol": symbol_pair, "interval": v},
        ]
    last = None
    for params in param_options:
        r, j = try_fetch(url, headers, params)
        if r.status_code == 200 and str(j.get("code")) == "0" and "data" in j:
            return j["data"], params, "pair"
        last = f"pair fail: http={r.status_code}, code={j.get('code')}, msg={j.get('msg')}, params={params}"
    raise RuntimeError(last or "pair endpoint failed")

def fetch_any(currency: str, timeframe: str):
    try:
        return fetch_coin_model2_raw(currency, timeframe)
    except Exception:
        pair = currency.upper().strip() + "USDT"
        return fetch_pair_model2_raw(pair, timeframe)

def last_close(price_candles):
    if not price_candles or len(price_candles[-1]) < 5:
        raise RuntimeError("price_candlesticks missing/short")
    return float(price_candles[-1][4])

# -------- SNAPSHOT aggregation (LATEST TIME SLICE ONLY) --------
def aggregate_totals_by_level_snapshot(y_axis, triples, min_cell_usd: float = 0.0):
    """
    Use ONLY the latest time slice (max x_index) and sum *magnitudes* per y-level.
    min_cell_usd: ignore tiny cells in the snapshot (0 disables).
    Returns list[(level_price, total_usd_for_that_level)].
    """
    # Build price levels
    levels = []
    for v in (y_axis or []):
        try:
            levels.append(float(v))
        except Exception:
            levels.append(float("nan"))
    if not levels:
        return []

    # Find latest x_index present
    latest_x = None
    for row in (triples or []):
        if isinstance(row, (list, tuple)) and len(row) >= 3:
            try:
                x = int(row[0])
                latest_x = x if latest_x is None else max(latest_x, x)
            except Exception:
                continue
    if latest_x is None:
        return []

    # Sum only cells from that latest x_index
    sums = defaultdict(float)
    for row in (triples or []):
        if not isinstance(row, (list, tuple)) or len(row) < 3:
            continue
        x, yi, amt = row[:3]
        try:
            x = int(x); yi = int(yi); amt = float(amt)
        except Exception:
            continue
        if x == latest_x and 0 <= yi < len(levels) and math.isfinite(amt):
            mag = abs(amt)
            if mag >= float(min_cell_usd):
                sums[yi] += mag

    return [(lvl, sums.get(i, 0.0)) for i, lvl in enumerate(levels) if math.isfinite(lvl)]

def split_window(levels, price, pct):
    tol = pct / 100.0
    inwin = [(lvl, amt) for (lvl, amt) in levels if price and abs(lvl - price)/price <= tol]
    below = sorted([(lvl, amt) for (lvl, amt) in inwin if lvl < price], key=lambda x: price - x[0])
    above = sorted([(lvl, amt) for (lvl, amt) in inwin if lvl > price], key=lambda x: x[0] - price)
    return below, above

def calc_window_metrics(levels, price, pct):
    """Return (imbalance, ta, tb) for window pct, snapshot mode."""
    below, above = split_window(levels, price, pct)
    tb = sum(amt for _, amt in below)
    ta = sum(amt for _, amt in above)
    denom = ta + tb
    imb = ((ta - tb)/denom if denom else 0.0)
    return imb, ta, tb

# ========== One Loop ==========
def run_once(windows):
    utc_now_dt = now_utc()
    date_str = utc_now_dt.strftime("%Y-%m-%d")
    time_str = utc_now_dt.strftime("%H:%M:%S")

    for coin in WATCH_COINS:
        price_snapshot = None
        vals = {}  # store metrics by header key

        for tf in TIMEFRAMES:
            try:
                data, params, source = fetch_any(coin, tf)
                time.sleep(PER_REQUEST_PAUSE)
                if price_snapshot is None:
                    price_snapshot = last_close(data.get("price_candlesticks", []))

                # --- SNAPSHOT aggregation: latest x_index only ---
                levels = aggregate_totals_by_level_snapshot(
                    data.get("y_axis", []),
                    data.get("liquidation_leverage_data", []),
                    min_cell_usd=SNAPSHOT_MIN_CELL_USD
                )
            except Exception as e:
                print(f"{date_str} {time_str} | {coin:<5} {tf:<4} | FETCH ERROR: {e}", flush=True)
                continue

            for w in windows:
                try:
                    imb, ta, tb = calc_window_metrics(levels, price_snapshot, float(w))
                    w_i = int(w)
                    vals[f"Imb_{tf}_±{w_i}"]       = round(imb, 6)
                    vals[f"AboveUSD_{tf}_±{w_i}"]  = round(ta, 2)
                    vals[f"BelowUSD_{tf}_±{w_i}"]  = round(tb, 2)
                except Exception as e:
                    print(f"{date_str} {time_str} | {coin:<5} {tf:<4} | win=±{w}% | SHAPE ERROR: {e}", flush=True)
                    # leave blanks

        # Build row in header order
        row = [date_str, time_str, (round(price_snapshot, 6) if price_snapshot is not None else "")]
        for h in SHEET_HEADERS[3:]:
            row.append(vals.get(h, ""))

        # Console summary (condensed)
        sample = [
            f"12h±6: imb={vals.get('Imb_12h_±6','')}, A={vals.get('AboveUSD_12h_±6','')}, B={vals.get('BelowUSD_12h_±6','')}",
            f"24h±6: imb={vals.get('Imb_24h_±6','')}, A={vals.get('AboveUSD_24h_±6','')}, B={vals.get('BelowUSD_24h_±6','')}",
            f"72h±6: imb={vals.get('Imb_72h_±6','')}, A={vals.get('AboveUSD_72h_±6','')}, B={vals.get('BelowUSD_72h_±6','')}",
            f"7d±6:  imb={vals.get('Imb_7d_±6','')},  A={vals.get('AboveUSD_7d_±6','')},  B={vals.get('BelowUSD_7d_±6','')}",
        ]
        print(f"{date_str} {time_str} | {coin:<5} price={row[2]} | " + " | ".join(sample), flush=True)

        # Append to sheet
        try:
            append_row_for_coin(coin, row)
        except Exception as e:
            print(f"[error] Sheets append failed for {coin}: {e}", flush=True)

# ========== CLI ==========
def parse_windows(args):
    if args.windows:
        out = []
        for w in args.windows.split(","):
            w = w.strip()
            if not w:
                continue
            try:
                out.append(float(w))
            except ValueError:
                pass
        return out or DEFAULT_WINDOW_PCTS
    if args.window is not None:
        return [float(args.window)]
    return DEFAULT_WINDOW_PCTS

def rebuild_headers_if_needed(windows, timeframes):
    global SHEET_HEADERS
    SHEET_HEADERS = build_headers(windows, timeframes)

def main():
    ap = argparse.ArgumentParser(description="Coinglass Model-2 monitor (SNAPSHOT; wide rows; per-coin Sheets; Imb+Above+Below)")
    ap.add_argument("--windows", type=str, help='comma-separated windows (e.g., "1,2,3,4,5,6,8,10,12,15")')
    ap.add_argument("--window", type=float, help="single window percent")
    ap.add_argument("--interval", type=int, default=DEFAULT_INTERVAL_S, help="seconds between checks")
    args = ap.parse_args()

    windows = parse_windows(args)
    rebuild_headers_if_needed(windows, TIMEFRAMES)

    print("=== Coinglass Model-2 (SNAPSHOT; wide rows; Imb+Above+Below; one sheet per coin) ===", flush=True)
    print(f"Coins: {', '.join(WATCH_COINS)} | TFs: {', '.join(TIMEFRAMES)} | Windows: " +
          ", ".join(f"±{int(w)}%" for w in windows), flush=True)
    print(f"Columns: {len(SHEET_HEADERS)} (e.g., {', '.join(SHEET_HEADERS[:9])} ... {', '.join(SHEET_HEADERS[-9:])})", flush=True)
    print("Ctrl-C to stop.", flush=True)

    try:
        while True:
            run_once(windows)
            time.sleep(args.interval)
    except KeyboardInterrupt:
        print("Stopped by user.", flush=True)

if __name__ == "__main__":
    main()

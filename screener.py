"""
퀀트 스크리닝 핵심 로직
==========================================================
코스피+코스닥 전체 종목을 대상으로 이동평균선/PER/PBR/배당수익률/거래량
필터를 AND로 결합해 스크리닝한다.

핵심 성능 전략: 종목별로 개별 조회하면 종목수x일수 만큼 호출해야 하지만,
날짜 기준 전종목 벌크 스냅샷(get_market_ohlcv/get_market_fundamental with
market="ALL")을 필요한 일수만큼만 받아 pivot하면 호출 횟수가 "일수"로 줄어든다.

주의: 전종목 벌크 스냅샷 조회는 KRX 로그인(KRX_ID/KRX_PW 환경변수)이 있어야
정상 동작한다 (.env 참고). 로그인 세션은 pykrx 모듈이 최초 import될 때
환경변수를 읽어 자동 구성되므로, 이 모듈을 쓰기 전에 반드시
dotenv.load_dotenv() 가 먼저 호출되어 있어야 한다.

Streamlit 위젯 코드는 포함하지 않는다 (pages/3_퀀트_스크리닝.py 담당).
"""

import datetime as dt
import os

import pandas as pd

import storage
from krx_fetch import pykrx_index, pykrx_name

CACHE_DIR = storage.CACHE_DIR


def _std_ohlcv_columns(df: pd.DataFrame) -> pd.DataFrame:
    mapping = {"시가": "open", "고가": "high", "저가": "low", "종가": "close", "거래량": "volume"}
    df = df.rename(columns=mapping)
    keep = [c for c in ["open", "high", "low", "close", "volume"] if c in df.columns]
    return df[keep]


def get_trading_days(as_of_date: str, n: int) -> list:
    """as_of_date 기준 최근 n개 거래일(YYYYMMDD, 오름차순)을 코스피지수 캘린더로 조회.
    코스피지수는 개별 종목 상장폐지/거래정지와 무관하게 항상 존재하므로
    '실제 개장일 목록' 오라클로 재사용한다 (krx_fetch.pykrx_index 재사용)."""
    end = dt.datetime.strptime(as_of_date, "%Y%m%d")
    buffer_days = int(n * 2.2) + 15  # 주말/공휴일 감안한 여유 버퍼
    start = (end - dt.timedelta(days=buffer_days)).strftime("%Y%m%d")
    idx_df = pykrx_index("1001", start, as_of_date)
    if len(idx_df) < n:
        raise ValueError(f"거래일 데이터가 부족합니다 (요청 {n}일, 확보 {len(idx_df)}일)")
    return [d.strftime("%Y%m%d") for d in idx_df.index[-n:]]


def fetch_bulk_ohlcv_snapshot(date: str) -> pd.DataFrame:
    """특정 날짜의 코스피+코스닥 전종목 OHLCV 스냅샷 (디스크 캐시)."""
    path = os.path.join(CACHE_DIR, f"ohlcv_{date}.csv")
    if os.path.exists(path):
        return pd.read_csv(path, dtype={"ticker": str}).set_index("ticker")

    from pykrx import stock
    df = stock.get_market_ohlcv(date, market="ALL")
    df = _std_ohlcv_columns(df)
    df.index.name = "ticker"
    os.makedirs(CACHE_DIR, exist_ok=True)
    df.to_csv(path, encoding="utf-8-sig")
    return df


def fetch_bulk_fundamental_snapshot(date: str) -> pd.DataFrame:
    """특정 날짜의 전종목 PER/PBR/EPS/DIV/DPS 스냅샷 (디스크 캐시)."""
    path = os.path.join(CACHE_DIR, f"fundamental_{date}.csv")
    if os.path.exists(path):
        return pd.read_csv(path, dtype={"ticker": str}).set_index("ticker")

    from pykrx import stock
    df = stock.get_market_fundamental(date, market="ALL")
    df.index.name = "ticker"
    os.makedirs(CACHE_DIR, exist_ok=True)
    df.to_csv(path, encoding="utf-8-sig")
    return df


def resolve_names_cached(tickers) -> dict:
    """필터링 후 좁혀진 종목에 대해서만 이름을 조회하고 영구 캐시한다."""
    names_cache = storage.load_ticker_names()
    result, dirty = {}, False
    for t in tickers:
        if t in names_cache:
            result[t] = names_cache[t]
            continue
        try:
            nm = pykrx_name(t)
        except Exception:
            nm = t
        names_cache[t] = nm
        result[t] = nm
        dirty = True
    if dirty:
        storage.save_ticker_names(names_cache)
    return result


def _compare(series: pd.Series, op: str, value: float) -> pd.Series:
    if op == "<":
        return series < value
    if op == ">":
        return series > value
    raise ValueError(f"지원하지 않는 연산자: {op}")


def run_screen(as_of_date: str, filters: dict, progress_cb=None) -> pd.DataFrame:
    """filters 예시:
    {
      "ma":     {"enabled": True, "window": 20, "direction": "above"},  # above|below
      "per":    {"enabled": True, "op": "<", "value": 10},
      "pbr":    {"enabled": False, "op": "<", "value": 1},
      "div":    {"enabled": True, "min_value": 2.0},
      "volume": {"enabled": True, "window": 20, "min_value": 100000},
    }
    반환: (filtered_df, effective_date) — filtered_df는 필터를 모두 만족(AND)하는
    종목의 종목코드/종목명/종가/PER/PBR/DIV 표, effective_date는 as_of_date가
    휴장일일 때 보정된 실제 마지막 거래일(YYYYMMDD).
    """
    ma_cfg = filters.get("ma", {})
    vol_cfg = filters.get("volume", {})
    n_needed = max(
        ma_cfg["window"] if ma_cfg.get("enabled") else 0,
        vol_cfg["window"] if vol_cfg.get("enabled") else 0,
        1,
    )
    trading_days = get_trading_days(as_of_date, n_needed)
    effective_date = trading_days[-1]  # as_of_date가 휴장일이어도 실제 마지막 거래일 기준으로 통일

    close_cols, volume_cols = {}, {}
    for i, day in enumerate(trading_days):
        snap = fetch_bulk_ohlcv_snapshot(day)
        close_cols[day] = snap["close"]
        volume_cols[day] = snap["volume"]
        if progress_cb:
            progress_cb(i + 1, len(trading_days))
    close_panel = pd.DataFrame(close_cols)
    volume_panel = pd.DataFrame(volume_cols)

    universe = close_panel.index
    mask = pd.Series(True, index=universe)

    need_fundamental = any(filters.get(k, {}).get("enabled") for k in ("per", "pbr", "div"))
    fundamental = fetch_bulk_fundamental_snapshot(effective_date) if need_fundamental else None

    if ma_cfg.get("enabled"):
        w = ma_cfg["window"]
        ma_val = close_panel.iloc[:, -w:].mean(axis=1)
        latest = close_panel.iloc[:, -1]
        cond = (latest > ma_val) if ma_cfg["direction"] == "above" else (latest < ma_val)
        mask &= cond.reindex(universe, fill_value=False)

    for key in ("per", "pbr"):
        cfg = filters.get(key, {})
        if cfg.get("enabled"):
            col = key.upper()
            cond = _compare(fundamental[col], cfg["op"], cfg["value"])
            mask &= cond.reindex(universe, fill_value=False)

    div_cfg = filters.get("div", {})
    if div_cfg.get("enabled"):
        cond = fundamental["DIV"] > div_cfg["min_value"]
        mask &= cond.reindex(universe, fill_value=False)

    avg_vol = None
    if vol_cfg.get("enabled"):
        w = vol_cfg["window"]
        avg_vol = volume_panel.iloc[:, -w:].mean(axis=1)
        cond = avg_vol >= vol_cfg["min_value"]
        mask &= cond.reindex(universe, fill_value=False)

    result_tickers = list(universe[mask.fillna(False)])
    names = resolve_names_cached(result_tickers)

    out = pd.DataFrame({"종목코드": result_tickers})
    out["종목명"] = out["종목코드"].map(names)
    out["종가"] = close_panel.loc[result_tickers].iloc[:, -1].values
    if fundamental is not None:
        for col in ("PER", "PBR", "DIV"):
            out[col] = fundamental.loc[result_tickers, col].values
    if avg_vol is not None:
        out[f"{vol_cfg['window']}일평균거래량"] = avg_vol.loc[result_tickers].values

    return out.reset_index(drop=True), effective_date

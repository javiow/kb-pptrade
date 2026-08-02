"""
KRX 일별 시세 수집기
==========================================================
backtest.py 의 --csv-dir 로 바로 넘길 수 있는 형식으로 저장합니다.

두 가지 경로를 지원합니다.
  [A] pykrx        : 권장. 안정적이고 수정주가 지원.
  [B] KRX 직접 호출 : 의존성 없음. 단, KRX가 엔드포인트를 바꾸면 깨집니다.

사용법:
  pip install pykrx pandas requests

  # 기본: 코스피지수 + 삼성전자 + SK하이닉스
  python krx_fetch.py --start 20240102 --end 20260731 --out ./data

  # 종목 추가
  python krx_fetch.py --stocks 005930 000660 035420 --index 1001 2001

  # pykrx 없이 KRX 직접 호출
  python krx_fetch.py --source krx

  # 캐시 무시하고 다시 받기
  python krx_fetch.py --refresh

  # 바로 백테스트로 연결
  python krx_fetch.py --out ./data && python backtest.py --csv-dir ./data

출력:
  ./data/kospi.csv, samsung.csv, hynix.csv   (backtest.py 호환 이름)
  ./data/raw_<ticker>.csv                    (원본 전체 컬럼)
  ./data/_cache/                             (재조회 방지용)
"""

import argparse
import json
import os
import sys
import time
from datetime import datetime, timedelta

import pandas as pd

# ==========================================================
# 설정
# ==========================================================
INDEX_CODES = {
    "1001": ("kospi", "코스피"),
    "2001": ("kosdaq", "코스닥"),
    "1028": ("kospi200", "코스피200"),
}

# backtest.py 가 기대하는 파일명 매핑
ALIAS = {"005930": "samsung", "000660": "hynix"}

STD_COLS = ["open", "high", "low", "close", "volume"]

KRX_URL = "http://data.krx.co.kr/comm/bldAttendant/getJsonData.cmd"
KRX_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                   "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"),
    "Referer": "http://data.krx.co.kr/contents/MDC/MDI/mdiLoader/index.cmd",
    "X-Requested-With": "XMLHttpRequest",
}


# ==========================================================
# 공통 유틸
# ==========================================================
def _to_num(s):
    """'1,234' / '-' / '' -> float"""
    return pd.to_numeric(
        s.astype(str).str.replace(",", "", regex=False).replace({"-": None, "": None}),
        errors="coerce")


def _year_chunks(start, end, years=1):
    """KRX는 장기간 요청 시 응답이 잘립니다. 연 단위로 쪼갭니다."""
    s = datetime.strptime(start, "%Y%m%d")
    e = datetime.strptime(end, "%Y%m%d")
    out = []
    while s <= e:
        nxt = min(datetime(s.year + years, 1, 1) - timedelta(days=1), e)
        out.append((s.strftime("%Y%m%d"), nxt.strftime("%Y%m%d")))
        s = nxt + timedelta(days=1)
    return out


def _cached(cache_dir, key, refresh, producer):
    """조회 결과를 CSV로 캐싱. KRX에 불필요한 요청을 반복하지 않기 위함."""
    os.makedirs(cache_dir, exist_ok=True)
    path = os.path.join(cache_dir, f"{key}.csv")
    if os.path.exists(path) and not refresh:
        try:
            df = pd.read_csv(path, index_col=0, parse_dates=True)
            print(f"  [cache] 재사용 ({len(df)}행) — 새로 받으려면 --refresh")
            return df
        except Exception:
            pass
    df = producer()
    if df is not None and len(df):
        df.to_csv(path, encoding="utf-8-sig")
    return df


# ==========================================================
# [A] pykrx 경로
# ==========================================================
def pykrx_stock(ticker, start, end, adjusted=True):
    from pykrx import stock
    df = stock.get_market_ohlcv(start, end, ticker, adjusted=adjusted)
    if df is None or df.empty:
        return pd.DataFrame()
    df = df.rename(columns={"시가": "open", "고가": "high", "저가": "low",
                            "종가": "close", "거래량": "volume",
                            "거래대금": "value", "등락률": "pct"})
    df.index = pd.to_datetime(df.index)
    df.index.name = "date"
    return df


def pykrx_index(code, start, end):
    from pykrx import stock
    df = stock.get_index_ohlcv(start, end, code)
    if df is None or df.empty:
        return pd.DataFrame()
    df = df.rename(columns={"시가": "open", "고가": "high", "저가": "low",
                            "종가": "close", "거래량": "volume",
                            "거래대금": "value", "상장시가총액": "mktcap"})
    df.index = pd.to_datetime(df.index)
    df.index.name = "date"
    return df


def pykrx_name(ticker):
    try:
        from pykrx import stock
        return stock.get_market_ticker_name(ticker)
    except Exception:
        return ticker


# ==========================================================
# [B] KRX 직접 호출 경로
# ==========================================================
def _krx_post(payload, session, retries=3):
    import requests
    last = None
    for i in range(retries):
        try:
            r = session.post(KRX_URL, data=payload, headers=KRX_HEADERS, timeout=20)
            r.raise_for_status()
            return r.json()
        except Exception as ex:
            last = ex
            wait = 2 ** i
            print(f"  [retry {i+1}/{retries}] {ex.__class__.__name__} — {wait}s 대기")
            time.sleep(wait)
    raise RuntimeError(f"KRX 요청 실패: {last}")


def krx_find_isu(short_code, session):
    """단축코드(005930) -> 표준코드(KR7005930003). 직접 호출 시 필수."""
    js = _krx_post({
        "bld": "dbms/comm/finder/finder_stkisu",
        "locale": "ko_KR",
        "mktsel": "ALL",
        "typeNo": "0",
        "searchText": short_code,
    }, session)
    for row in js.get("block1", []):
        if row.get("short_code") == short_code:
            return row.get("full_code"), row.get("codeName")
    raise ValueError(f"표준코드를 찾지 못했습니다: {short_code}")


def krx_stock(short_code, start, end, session):
    """개별종목 시세 추이 (MDCSTAT01701). 원주가 기준 — 수정주가 아님."""
    isu, name = krx_find_isu(short_code, session)
    frames = []
    for s, e in _year_chunks(start, end):
        js = _krx_post({
            "bld": "dbms/MDC/STAT/standard/MDCSTAT01701",
            "isuCd": isu, "strtDd": s, "endDd": e,
            "share": "1", "money": "1", "csvxls_isNo": "false",
        }, session)
        frames.append(pd.DataFrame(js.get("output", [])))
        time.sleep(0.6)                       # 과도한 요청 방지

    raw = pd.concat(frames, ignore_index=True)
    if raw.empty:
        return pd.DataFrame(), name

    df = pd.DataFrame({
        "date": pd.to_datetime(raw["TRD_DD"], format="%Y/%m/%d", errors="coerce"),
        "open": _to_num(raw["TDD_OPNPRC"]),
        "high": _to_num(raw["TDD_HGPRC"]),
        "low": _to_num(raw["TDD_LWPRC"]),
        "close": _to_num(raw["TDD_CLSPRC"]),
        "volume": _to_num(raw["ACC_TRDVOL"]),
    }).dropna(subset=["date"]).set_index("date").sort_index()
    return df, name


def krx_index(code, start, end, session):
    """지수 시세 추이 (MDCSTAT00301). 1001=코스피, 2001=코스닥."""
    idx_grp = "1" if code.startswith("1") else "2"
    name = INDEX_CODES.get(code, (code, code))[1]
    frames = []
    for s, e in _year_chunks(start, end):
        js = _krx_post({
            "bld": "dbms/MDC/STAT/standard/MDCSTAT00301",
            "indIdx": idx_grp, "indIdx2": code[1:], "codeNmindIdx_finder_equidx0_0": name,
            "tboxindIdx_finder_equidx0_0": name,
            "strtDd": s, "endDd": e, "share": "1", "money": "1", "csvxls_isNo": "false",
        }, session)
        frames.append(pd.DataFrame(js.get("output", [])))
        time.sleep(0.6)

    raw = pd.concat(frames, ignore_index=True)
    if raw.empty:
        return pd.DataFrame(), name

    df = pd.DataFrame({
        "date": pd.to_datetime(raw["TRD_DD"], format="%Y/%m/%d", errors="coerce"),
        "open": _to_num(raw["OPNPRC_IDX"]),
        "high": _to_num(raw["HGPRC_IDX"]),
        "low": _to_num(raw["LWPRC_IDX"]),
        "close": _to_num(raw["CLSPRC_IDX"]),
        "volume": _to_num(raw["ACC_TRDVOL"]),
    }).dropna(subset=["date"]).set_index("date").sort_index()
    return df, name


# ==========================================================
# 품질 검사 — 조용히 넘어가면 백테스트가 거짓말을 합니다
# ==========================================================
def validate(df, label):
    issues = []
    if df.empty:
        return [f"{label}: 데이터 없음"]

    for c in STD_COLS:
        if c not in df.columns:
            issues.append(f"{label}: '{c}' 컬럼 누락")

    n_na = df[STD_COLS].isna().sum().sum() if set(STD_COLS) <= set(df.columns) else 0
    if n_na:
        issues.append(f"{label}: 결측 {n_na}개")

    if "close" in df:
        z = int((df["close"] <= 0).sum())
        if z:
            issues.append(f"{label}: 종가 0 이하 {z}일 (거래정지 가능)")

    if set(["high", "low", "open", "close"]) <= set(df.columns):
        bad = int(((df["high"] < df["low"]) |
                   (df["high"] < df["open"]) | (df["high"] < df["close"]) |
                   (df["low"] > df["open"]) | (df["low"] > df["close"])).sum())
        if bad:
            issues.append(f"{label}: OHLC 정합성 위반 {bad}일")

    if "volume" in df:
        z = int((df["volume"].fillna(0) == 0).sum())
        if z:
            issues.append(f"{label}: 거래량 0 {z}일")

    if "close" in df and len(df) > 1:
        chg = df["close"].pct_change().abs()
        # 액면분할/병합 미반영 의심 (일간 ±40% 초과)
        spikes = chg[chg > 0.40]
        for d, v in spikes.items():
            issues.append(f"{label}: {d:%Y-%m-%d} 일간 {v:.0%} 변동 — "
                          f"수정주가 미반영 또는 실제 급변 확인 필요")

    gaps = df.index.to_series().diff().dt.days.fillna(0)
    long_gaps = gaps[gaps > 7]
    for d, g in long_gaps.items():
        issues.append(f"{label}: {d:%Y-%m-%d} 직전 {int(g)}일 공백")

    return issues


# ==========================================================
# 실행
# ==========================================================
def main():
    p = argparse.ArgumentParser()
    p.add_argument("--start", default="20240102")
    p.add_argument("--end", default=datetime.today().strftime("%Y%m%d"))
    p.add_argument("--stocks", nargs="*", default=["005930", "000660"])
    p.add_argument("--index", nargs="*", default=["1001"])
    p.add_argument("--out", default="./data")
    p.add_argument("--source", choices=["pykrx", "krx"], default="pykrx")
    p.add_argument("--no-adjust", action="store_true",
                   help="수정주가 미적용 (pykrx 전용)")
    p.add_argument("--refresh", action="store_true", help="캐시 무시")
    args = p.parse_args()

    os.makedirs(args.out, exist_ok=True)
    cache_dir = os.path.join(args.out, "_cache")

    session = None
    if args.source == "krx":
        try:
            import requests
        except ImportError:
            sys.exit("requests 미설치. `pip install requests`")
        session = requests.Session()

    print(f"[cfg] {args.start} ~ {args.end} / source={args.source} / "
          f"수정주가={'OFF' if args.no_adjust else 'ON'}")

    saved, all_issues = [], []

    # ---- 지수 ----
    for code in args.index:
        alias = INDEX_CODES.get(code, (f"index_{code}", code))[0]
        print(f"[fetch] 지수 {code} ({alias})")
        key = f"idx_{code}_{args.start}_{args.end}_{args.source}"

        def _get(code=code):
            if args.source == "pykrx":
                return pykrx_index(code, args.start, args.end)
            return krx_index(code, args.start, args.end, session)[0]

        df = _cached(cache_dir, key, args.refresh, _get)
        if df is None or df.empty:
            print(f"  [skip] 데이터 없음")
            continue

        all_issues += validate(df, alias)
        df.to_csv(os.path.join(args.out, f"raw_{code}.csv"), encoding="utf-8-sig")
        df[STD_COLS].to_csv(os.path.join(args.out, f"{alias}.csv"), encoding="utf-8-sig")
        saved.append((alias, len(df), df.index[0], df.index[-1]))

    # ---- 개별종목 ----
    for tk in args.stocks:
        alias = ALIAS.get(tk, tk)
        print(f"[fetch] 종목 {tk} ({alias})")
        key = f"stk_{tk}_{args.start}_{args.end}_{args.source}_{int(args.no_adjust)}"

        def _get(tk=tk):
            if args.source == "pykrx":
                return pykrx_stock(tk, args.start, args.end, adjusted=not args.no_adjust)
            return krx_stock(tk, args.start, args.end, session)[0]

        df = _cached(cache_dir, key, args.refresh, _get)
        if df is None or df.empty:
            print(f"  [skip] 데이터 없음")
            continue

        all_issues += validate(df, alias)
        df.to_csv(os.path.join(args.out, f"raw_{tk}.csv"), encoding="utf-8-sig")
        df[STD_COLS].to_csv(os.path.join(args.out, f"{alias}.csv"), encoding="utf-8-sig")
        saved.append((alias, len(df), df.index[0], df.index[-1]))

    # ---- 요약 ----
    print("\n" + "=" * 70)
    print("저장 완료")
    print("=" * 70)
    for a, n, d0, d1 in saved:
        print(f"  {a:12s} {n:5d}행  {d0:%Y-%m-%d} ~ {d1:%Y-%m-%d}")

    if all_issues:
        print("\n" + "!" * 70)
        print(f"품질 경고 {len(all_issues)}건 — 백테스트 전에 확인하십시오")
        print("!" * 70)
        for m in all_issues[:40]:
            print(f"  · {m}")
        if len(all_issues) > 40:
            print(f"  · ... 외 {len(all_issues)-40}건")
    else:
        print("\n품질 검사 통과")

    print(f"\n다음 단계:  python backtest.py --csv-dir {args.out}")


if __name__ == "__main__":
    main()

"""
KOSPI 전략 비교 백테스트
==========================================================
비교 대상 (동일 기간 / 동일 자본 / 동일 비용):
  1. 변동성 돌파 (Volatility Breakout, Larry Williams)
  2. 단기 평균회귀 (RSI-2 Mean Reversion)
  3. 오버나이트 갭 (Overnight Gap)
  4. 페어 트레이딩 (삼성전자 vs SK하이닉스)
  5. Buy & Hold (벤치마크)

각 전략은 목표변동성 오버레이 ON/OFF 두 버전으로 산출됩니다.

사용법:
  pip install pykrx pandas numpy matplotlib
  python backtest.py                      # pykrx로 실제 데이터 조회
  python backtest.py --synthetic          # 합성 데이터 (로직 점검용, 네트워크 불필요)
  python backtest.py --start 20240101 --end 20260731
  python backtest.py --csv-dir ./data     # 로컬 CSV 사용

주의:
  - 일봉 OHLC 기반 근사입니다. 장중 체결/슬리피지는 반영되지 않습니다.
  - 서킷브레이커로 인한 청산 불가 상황은 모델링 불가능합니다.
  - 파라미터는 상단 CONFIG에 고정되어 있습니다. 결과를 보고 튜닝하면
    그건 검증이 아니라 과최적화입니다.
"""

import argparse
import os
import sys
import warnings

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")

# ==========================================================
# CONFIG — 실행 전에 정하고, 결과를 본 뒤에는 건드리지 말 것
# ==========================================================
CONFIG = {
    # 공통
    "cost_per_side": 0.0010,   # 편도 거래비용 0.10% (거래세+수수료 근사)
    "ann_days": 252,
    "rf": 0.03,                # 무위험수익률 (샤프 계산용)

    # 1. 변동성 돌파
    "vb_k": 0.5,               # 돌파 계수
    "vb_ma_filter": 5,         # 추세 필터 (종가 > N일 이평). 0이면 필터 없음

    # 2. 평균회귀
    "mr_rsi_period": 2,
    "mr_entry": 10,            # RSI(2) < 10 진입
    "mr_exit_ma": 5,           # 종가 > 5일 이평 시 청산
    "mr_stop": -0.07,          # 하드 스탑 -7%
    "mr_max_hold": 10,         # 최대 보유일

    # 3. 오버나이트: 파라미터 없음 (종가 매수 → 익일 시가 매도)

    # 4. 페어 트레이딩
    "pair_lookback": 60,
    "pair_entry_z": 2.0,
    "pair_exit_z": 0.5,
    "pair_stop_z": 3.5,        # 스프레드 확대 손절

    # 목표변동성 오버레이
    "target_vol": 0.20,        # 연 20%
    "vol_lookback": 20,
    "vol_max_leverage": 1.0,   # 1.0 = 레버리지 금지 (축소만)
}

TICKERS = {"kospi": "1001", "samsung": "005930", "hynix": "000660"}


# ==========================================================
# 데이터 로딩
# ==========================================================
def _standardize(df):
    """pykrx 한글 컬럼 -> 영문 표준화"""
    mapping = {"시가": "open", "고가": "high", "저가": "low",
               "종가": "close", "거래량": "volume"}
    df = df.rename(columns=mapping)
    keep = [c for c in ["open", "high", "low", "close", "volume"] if c in df.columns]
    df = df[keep].copy()
    df.index = pd.to_datetime(df.index)
    df = df[~df.index.duplicated(keep="last")].sort_index()
    # pykrx는 휴장일/이상치에 0을 반환하는 경우가 있음
    for c in ["open", "high", "low", "close"]:
        if c in df:
            df.loc[df[c] <= 0, c] = np.nan
    return df.dropna(subset=["close"])


def load_from_pykrx(start, end):
    try:
        from pykrx import stock
    except ImportError:
        sys.exit("pykrx 미설치. `pip install pykrx` 후 재실행하거나 --synthetic 사용")

    print(f"[data] pykrx 조회 {start} ~ {end}")
    data = {}
    data["kospi"] = _standardize(stock.get_index_ohlcv(start, end, TICKERS["kospi"]))
    for name in ("samsung", "hynix"):
        data[name] = _standardize(stock.get_market_ohlcv(start, end, TICKERS[name]))
        print(f"[data] {name}: {len(data[name])} rows")
    return data


def load_from_csv(csv_dir):
    data = {}
    for name in TICKERS:
        path = os.path.join(csv_dir, f"{name}.csv")
        if not os.path.exists(path):
            sys.exit(f"파일 없음: {path}")
        data[name] = _standardize(pd.read_csv(path, index_col=0))
    return data


def make_synthetic(n=600, seed=7):
    """로직 점검용. 2026년 코스피처럼 변동성 레짐이 바뀌는 시계열 생성."""
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2024-01-02", periods=n)

    # 후반부로 갈수록 변동성 급증 + 급락 후 급반등 삽입
    vol = np.concatenate([
        np.full(int(n * 0.6), 0.012),
        np.full(int(n * 0.25), 0.028),
        np.full(n - int(n * 0.6) - int(n * 0.25), 0.055),
    ])
    drift = np.concatenate([
        np.full(int(n * 0.6), 0.0009),
        np.full(int(n * 0.25), 0.0015),
        np.full(n - int(n * 0.6) - int(n * 0.25), -0.004),
    ])

    data = {}
    base_shock = rng.standard_normal(n)  # 공통 시장 요인
    for name, beta, idio in [("kospi", 1.0, 0.0),
                             ("samsung", 1.1, 0.010),
                             ("hynix", 1.4, 0.016)]:
        r = drift + vol * (beta * base_shock + idio * rng.standard_normal(n) / 0.012)
        close = 2500 * np.exp(np.cumsum(r))
        # 장중 레인지와 시가 갭 생성
        gap = rng.standard_normal(n) * vol * 0.6
        open_ = close * np.exp(-r + gap)
        rng_amp = np.abs(rng.standard_normal(n)) * vol * 1.2
        high = np.maximum(open_, close) * (1 + rng_amp)
        low = np.minimum(open_, close) * (1 - rng_amp)
        data[name] = pd.DataFrame(
            {"open": open_, "high": high, "low": low, "close": close,
             "volume": rng.integers(1e6, 1e7, n)}, index=idx)
    print(f"[data] 합성 데이터 {n} rows (로직 점검용 — 실제 시장 아님)")
    print("[warn] 합성 데이터에는 장중 모멘텀/자기상관 구조가 없습니다.")
    print("[warn] 따라서 --synthetic 결과로 전략 우열을 판단하지 마십시오.")
    print("[warn] 이 모드의 목적은 '코드가 에러 없이 도는지' 확인뿐입니다.")
    return data


# ==========================================================
# 지표
# ==========================================================
def rsi(close, period):
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    # Wilder smoothing
    avg_gain = gain.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    avg_loss = loss.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    out = 100 - 100 / (1 + rs)
    return out.fillna(50)


# ==========================================================
# 전략 — 모두 "일간 수익률 시리즈"를 반환 (비용 차감 후)
# ==========================================================
def strat_buy_hold(df, cfg):
    ret = df["close"].pct_change().fillna(0.0)
    ret.iloc[0] = 0.0
    # 최초 진입 비용만
    if len(ret) > 1:
        ret.iloc[1] -= cfg["cost_per_side"]
    return ret, pd.Series(1.0, index=df.index)


def strat_vol_breakout(df, cfg):
    """시가 + K x 전일변동폭 돌파 시 매수, 당일 종가 청산."""
    k, ma_n = cfg["vb_k"], cfg["vb_ma_filter"]
    prev_range = (df["high"] - df["low"]).shift(1)
    target = df["open"] + k * prev_range

    entered = df["high"] >= target

    if ma_n > 0:
        ma = df["close"].rolling(ma_n).mean()
        # 전일 종가가 전일 이평 위일 때만 (룩어헤드 방지)
        trend_ok = (df["close"].shift(1) > ma.shift(1))
        entered = entered & trend_ok

    entered = entered.fillna(False)
    # 체결가 = target (보수적으로 갭업 시 시가)
    fill = np.maximum(target, df["open"])
    gross = np.where(entered, df["close"] / fill - 1, 0.0)
    cost = np.where(entered, cfg["cost_per_side"] * 2, 0.0)
    ret = pd.Series(gross - cost, index=df.index).fillna(0.0)
    return ret, entered.astype(float)


def strat_mean_reversion(df, cfg):
    """RSI(2) 과매도 진입(익일 시가), 5일 이평 회복 시 청산. 하드 스탑 포함."""
    r = rsi(df["close"], cfg["mr_rsi_period"])
    ma = df["close"].rolling(cfg["mr_exit_ma"]).mean()

    close = df["close"].values
    open_ = df["open"].values
    low = df["low"].values
    ma_v = ma.values
    r_v = r.values
    n = len(df)

    ret = np.zeros(n)
    pos = np.zeros(n)
    in_pos = False
    entry_px = np.nan
    hold = 0

    for i in range(1, n):
        if not in_pos:
            # 전일 신호 -> 당일 시가 진입 (룩어헤드 없음)
            if r_v[i - 1] < cfg["mr_entry"]:
                in_pos, entry_px, hold = True, open_[i], 0
                ret[i] = close[i] / open_[i] - 1 - cfg["cost_per_side"]
                pos[i] = 1.0
            continue

        hold += 1
        pos[i] = 1.0
        stop_px = entry_px * (1 + cfg["mr_stop"])

        if low[i] <= stop_px:                      # 장중 손절
            ret[i] = stop_px / close[i - 1] - 1 - cfg["cost_per_side"]
            in_pos = False
        elif close[i - 1] > ma_v[i - 1] or hold >= cfg["mr_max_hold"]:
            ret[i] = open_[i] / close[i - 1] - 1 - cfg["cost_per_side"]  # 시가 청산
            in_pos = False
        else:
            ret[i] = close[i] / close[i - 1] - 1

    return pd.Series(ret, index=df.index), pd.Series(pos, index=df.index)


def strat_overnight(df, cfg):
    """종가 매수 -> 익일 시가 매도. 장중 미보유."""
    gross = df["open"] / df["close"].shift(1) - 1
    ret = (gross - cfg["cost_per_side"] * 2).fillna(0.0)
    ret.iloc[0] = 0.0
    return ret, pd.Series(1.0, index=df.index)


def strat_pair(a, b, cfg):
    """log(A/B) z-score 역추세. +1 spread = long A / short B (각 50%)."""
    common = a.index.intersection(b.index)
    a, b = a.loc[common], b.loc[common]
    spread = np.log(a["close"] / b["close"])

    m = spread.rolling(cfg["pair_lookback"]).mean()
    s = spread.rolling(cfg["pair_lookback"]).std()
    z = ((spread - m) / s).replace([np.inf, -np.inf], np.nan)

    ra = a["close"].pct_change().fillna(0.0)
    rb = b["close"].pct_change().fillna(0.0)

    z_v = z.values
    n = len(common)
    pos = np.zeros(n)          # +1: long A / short B,  -1: 반대
    cur = 0.0

    for i in range(1, n):
        zz = z_v[i - 1]        # 전일 z로 당일 포지션 결정
        if np.isnan(zz):
            cur = 0.0
        elif cur == 0.0:
            if zz > cfg["pair_entry_z"]:
                cur = -1.0     # A 고평가 -> A 매도
            elif zz < -cfg["pair_entry_z"]:
                cur = 1.0
        else:
            if abs(zz) < cfg["pair_exit_z"] or abs(zz) > cfg["pair_stop_z"]:
                cur = 0.0
        pos[i] = cur

    pos_s = pd.Series(pos, index=common)
    gross = 0.5 * pos_s * (ra - rb)
    turnover = pos_s.diff().abs().fillna(0.0)
    cost = turnover * cfg["cost_per_side"] * 2      # 양다리
    return (gross - cost).fillna(0.0), pos_s.abs()


# ==========================================================
# 목표변동성 오버레이
# ==========================================================
def apply_vol_target(ret, cfg):
    realized = ret.rolling(cfg["vol_lookback"]).std() * np.sqrt(cfg["ann_days"])
    w = (cfg["target_vol"] / realized.replace(0, np.nan))
    w = w.clip(upper=cfg["vol_max_leverage"]).shift(1)   # 전일 정보로 당일 비중
    w = w.fillna(cfg["vol_max_leverage"])
    return ret * w, w


# ==========================================================
# 성과 지표
# ==========================================================
def metrics(ret, cfg, exposure=None):
    ret = ret.fillna(0.0)
    if len(ret) == 0 or ret.std() == 0:
        return {k: np.nan for k in
                ["CAGR", "Vol", "Sharpe", "MDD", "Calmar", "승률", "거래일비중", "최대일손실"]}

    eq = (1 + ret).cumprod()
    years = len(ret) / cfg["ann_days"]
    cagr = eq.iloc[-1] ** (1 / years) - 1 if eq.iloc[-1] > 0 else -1.0
    vol = ret.std() * np.sqrt(cfg["ann_days"])
    sharpe = (cagr - cfg["rf"]) / vol if vol > 0 else np.nan
    mdd = (eq / eq.cummax() - 1).min()
    active = ret[ret != 0]
    winrate = (active > 0).mean() if len(active) else np.nan
    expo = exposure.mean() if exposure is not None else (ret != 0).mean()

    return {
        "CAGR": cagr, "Vol": vol, "Sharpe": sharpe, "MDD": mdd,
        "Calmar": cagr / abs(mdd) if mdd < 0 else np.nan,
        "승률": winrate, "거래일비중": expo, "최대일손실": ret.min(),
    }


def fmt_table(rows):
    df = pd.DataFrame(rows).T
    pct = ["CAGR", "Vol", "MDD", "승률", "거래일비중", "최대일손실"]
    out = df.copy()
    for c in out.columns:
        out[c] = [f"{v:.2%}" if (i in pct and pd.notna(v)) else
                  (f"{v:.2f}" if pd.notna(v) else "—")
                  for i, v in zip(out.index, out[c])]
    return out


# ==========================================================
# 실행
# ==========================================================
def main():
    p = argparse.ArgumentParser()
    p.add_argument("--start", default="20240102")
    p.add_argument("--end", default="20260731")
    p.add_argument("--synthetic", action="store_true")
    p.add_argument("--csv-dir", default=None)
    p.add_argument("--plot", action="store_true")
    args = p.parse_args()

    cfg = CONFIG
    if args.synthetic:
        data = make_synthetic()
    elif args.csv_dir:
        data = load_from_csv(args.csv_dir)
    else:
        data = load_from_pykrx(args.start, args.end)

    kospi = data["kospi"]

    raw = {
        "1.변동성돌파": strat_vol_breakout(kospi, cfg),
        "2.평균회귀":   strat_mean_reversion(kospi, cfg),
        "3.오버나이트": strat_overnight(kospi, cfg),
        "4.페어트레이딩": strat_pair(data["samsung"], data["hynix"], cfg),
        "5.BuyHold":   strat_buy_hold(kospi, cfg),
    }

    plain, overlay, curves = {}, {}, {}
    for name, (ret, expo) in raw.items():
        plain[name] = metrics(ret, cfg, expo)
        vt_ret, w = apply_vol_target(ret, cfg)
        overlay[name] = metrics(vt_ret, cfg, expo * w)
        curves[name] = (1 + ret).cumprod()
        curves[name + " (VT)"] = (1 + vt_ret).cumprod()

    span = f"{kospi.index[0]:%Y-%m-%d} ~ {kospi.index[-1]:%Y-%m-%d} ({len(kospi)}일)"
    print("\n" + "=" * 78)
    print(f"기간: {span}   비용: 편도 {cfg['cost_per_side']:.2%}")
    print("=" * 78)
    print("\n[목표변동성 오버레이 OFF]")
    print(fmt_table(plain).to_string())
    print(f"\n[목표변동성 오버레이 ON — 연 {cfg['target_vol']:.0%} 타겟]")
    print(fmt_table(overlay).to_string())

    print("\n" + "-" * 78)
    print("해석 가이드")
    print("-" * 78)
    print("· 1번이 5번(BuyHold)을 못 이기면 변동성 돌파의 엣지는 이 기간에 없었던 것입니다.")
    print("· 1번과 2번의 부호가 반대로 나오면 이 시장은 모멘텀이 아니라 반전 시장입니다.")
    print("· 3번이 5번 수익의 대부분을 설명하면 장중 리스크를 질 이유가 없다는 뜻입니다.")
    print("· 4번의 Vol이 낮은데 Sharpe가 살아있으면 시장중립 엣지가 존재합니다.")
    print("· VT ON에서 MDD가 절반으로 줄고 CAGR이 비슷하면, 오버레이는 무조건 씁니다.")
    print("· 표본이 60거래일 미만이면 어떤 결론도 통계적 의미가 없습니다.\n")

    pd.DataFrame(curves).to_csv("equity_curves.csv", encoding="utf-8-sig")
    print("[out] equity_curves.csv 저장")

    if args.plot:
        try:
            import matplotlib
            matplotlib.use("Agg")
            import matplotlib.pyplot as plt
            fig, ax = plt.subplots(2, 1, figsize=(12, 9), sharex=True)
            for name in raw:
                ax[0].plot(curves[name].index, curves[name].values, label=name, lw=1.3)
                ax[1].plot(curves[name + " (VT)"].index,
                           curves[name + " (VT)"].values, label=name, lw=1.3)
            ax[0].set_title("Vol Target OFF")
            ax[1].set_title("Vol Target ON")
            for a in ax:
                a.set_yscale("log")
                a.axhline(1.0, color="gray", lw=0.8, ls="--")
                a.legend(fontsize=8)
                a.grid(alpha=0.3)
            plt.tight_layout()
            plt.savefig("equity_curves.png", dpi=130)
            print("[out] equity_curves.png 저장")
        except ImportError:
            print("[warn] matplotlib 미설치 — 차트 생략")


if __name__ == "__main__":
    main()

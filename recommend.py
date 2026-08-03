"""
최근 시장 국면 기준 전략 추천기
==========================================================
backtest.py 의 5개 전략 x 목표변동성 오버레이 ON/OFF = 10개 후보를
"최근 3개월" 성과(Sharpe)로 순위를 매겨 지금 가장 나은 전략을 추천합니다.

backtest.py 는 건드리지 않고 그 안의 순수 함수(전략/지표 계산)를 그대로
재사용합니다. 전략은 항상 전체 기간으로 먼저 돌린 뒤 마지막 구간만 잘라서
평가합니다 — 페어 트레이딩(60일 z-score)처럼 lookback이 필요한 전략이
윈도우 시작점에서 웜업 부족으로 왜곡되지 않도록 하기 위함입니다.

사용법:
  python recommend.py --csv-dir ./data
  python recommend.py --synthetic     # 네트워크 없이 로직 점검용

주의:
  - "최근 3개월"은 하드코딩된 상수입니다. 결과를 보고 조정하지 마십시오
    (backtest.py 의 파라미터 고정 원칙과 동일한 이유입니다).
  - 이 출력은 과거 백테스트 통계 요약이며 투자 조언이 아닙니다.
"""

import argparse

import pandas as pd

from backtest import (
    CONFIG, load_from_csv, make_synthetic,
    strat_buy_hold, strat_vol_breakout, strat_mean_reversion,
    strat_overnight, strat_pair, apply_vol_target, metrics,
)

RECENT_MONTHS = 3   # 최근 판단 구간. backtest.py 가 명시한 최소 표본(60거래일) 바로 위 경계.


def build_candidates(data, cfg):
    """5전략 x 원본/오버레이 = 10개 (수익률, 노출) 후보를 전체 기간으로 생성."""
    kospi = data["kospi"]
    raw = {
        "1.변동성돌파":   strat_vol_breakout(kospi, cfg),
        "2.평균회귀":     strat_mean_reversion(kospi, cfg),
        "3.오버나이트":   strat_overnight(kospi, cfg),
        "4.페어트레이딩": strat_pair(data["samsung"], data["hynix"], cfg),
        "5.BuyHold":     strat_buy_hold(kospi, cfg),
    }

    candidates = {}
    for name, (ret, expo) in raw.items():
        candidates[name] = (ret, expo)
        vt_ret, w = apply_vol_target(ret, cfg)
        candidates[f"{name} (VT)"] = (vt_ret, expo * w)
    return candidates


def recent_slice(s, months, end_date):
    start = end_date - pd.DateOffset(months=months)
    return s[s.index > start]


def fmt_cell(col, v):
    if pd.isna(v):
        return "—"
    return f"{v:.2f}" if "Sharpe" in col else f"{v:.2%}"


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--csv-dir", default="./data")
    p.add_argument("--synthetic", action="store_true")
    args = p.parse_args()

    cfg = CONFIG
    data = make_synthetic() if args.synthetic else load_from_csv(args.csv_dir)

    kospi = data["kospi"]
    end_date = kospi.index[-1]
    n_recent_days = len(recent_slice(kospi["close"], RECENT_MONTHS, end_date))

    candidates = build_candidates(data, cfg)

    rows = {}
    for name, (ret, expo) in candidates.items():
        full = metrics(ret, cfg, expo)
        recent = metrics(recent_slice(ret, RECENT_MONTHS, end_date), cfg,
                          recent_slice(expo, RECENT_MONTHS, end_date))
        rows[name] = {
            "최근Sharpe": recent["Sharpe"], "최근CAGR": recent["CAGR"], "최근MDD": recent["MDD"],
            "전체Sharpe": full["Sharpe"], "전체CAGR": full["CAGR"], "전체MDD": full["MDD"],
        }

    df = pd.DataFrame(rows).T.sort_values("최근Sharpe", ascending=False)

    print("\n" + "=" * 78)
    print(f"기준일: {end_date:%Y-%m-%d}   최근 판단 구간: 최근 {RECENT_MONTHS}개월 "
          f"({n_recent_days}거래일)   전체 기간: {kospi.index[0]:%Y-%m-%d} ~ {end_date:%Y-%m-%d}")
    print("=" * 78)

    fmt = df.copy()
    for c in fmt.columns:
        fmt[c] = [fmt_cell(c, v) for v in df[c]]
    print(fmt.to_string())

    top_name = df.index[0]
    top_sharpe = df.iloc[0]["최근Sharpe"]

    print("\n" + "-" * 78)
    if pd.isna(top_sharpe):
        print(f"최근 {RECENT_MONTHS}개월 구간에 유효한 거래가 없어 판단 불가 (표본 부족 또는 무변동).")
    elif top_sharpe > 0:
        full_top = df["전체Sharpe"].idxmax()
        agree = "일치" if full_top == top_name else f"불일치 (전체 기간 1위: {full_top})"
        print(f"추천: {top_name}  (최근 {RECENT_MONTHS}개월 Sharpe {top_sharpe:.2f})")
        print(f"전체 기간 1위와 {agree}")
    else:
        print(f"현재 우위가 있는 전략 없음 — 최근 {RECENT_MONTHS}개월 Sharpe 상위 후보도 "
              f"{top_sharpe:.2f}. 현금 보유가 나을 수 있음.")
        print(f"(참고용 최상위: {top_name})")

    print("-" * 78)
    print(f"· 최근 구간 표본 {n_recent_days}거래일 — 60거래일 미만이면 통계적 의미가 낮습니다.")
    print("· 일봉 OHLC 기반 근사이며 장중 체결/슬리피지는 반영되지 않습니다.")
    print("· 이 출력은 과거 백테스트 통계 요약이며 투자 조언이 아닙니다.\n")


if __name__ == "__main__":
    main()

"""
백테스트 서비스 레이어
==========================================================
backtest.py 의 기존 함수(전략/지표/데이터로딩)를 그대로 재사용한다.
backtest.py 는 수정하지 않는다 — CONFIG 는 읽기 전용으로만 참조.

Streamlit 위젯 코드는 포함하지 않는다 (pages/1_백테스트_분석.py 담당).
"""

import backtest

STRATEGY_NAMES = [
    "1.변동성돌파",
    "2.평균회귀",
    "3.오버나이트",
    "4.페어트레이딩",
    "5.BuyHold",
]


def load_data(start: str, end: str) -> dict:
    """backtest.py 의 pykrx 로더 재사용. {'kospi','samsung','hynix': DataFrame}."""
    return backtest.load_from_pykrx(start, end)


def _run_strategy(name: str, data: dict, cfg: dict):
    kospi = data["kospi"]
    if name == "1.변동성돌파":
        return backtest.strat_vol_breakout(kospi, cfg)
    if name == "2.평균회귀":
        return backtest.strat_mean_reversion(kospi, cfg)
    if name == "3.오버나이트":
        return backtest.strat_overnight(kospi, cfg)
    if name == "4.페어트레이딩":
        return backtest.strat_pair(data["samsung"], data["hynix"], cfg)
    if name == "5.BuyHold":
        return backtest.strat_buy_hold(kospi, cfg)
    raise ValueError(f"알 수 없는 전략: {name}")


def run_backtest(data: dict, cfg: dict, selected: list) -> tuple:
    """선택된 전략들에 대해 VT OFF/ON 비교표와 자산곡선을 계산.

    returns: (plain_metrics: dict[name, dict], overlay_metrics: dict[name, dict],
              curves: dict[str, pd.Series])
    """
    plain, overlay, curves = {}, {}, {}
    for name in selected:
        ret, expo = _run_strategy(name, data, cfg)
        plain[name] = backtest.metrics(ret, cfg, expo)
        vt_ret, w = backtest.apply_vol_target(ret, cfg)
        overlay[name] = backtest.metrics(vt_ret, cfg, expo * w)
        curves[name] = (1 + ret).cumprod()
        curves[name + " (VT)"] = (1 + vt_ret).cumprod()
    return plain, overlay, curves

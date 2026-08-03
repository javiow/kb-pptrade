"""
포트폴리오(모의매매) P&L 계산
==========================================================
KB증권 공개 API가 없어 매수/매도 거래를 수동 입력받아 계산한다.
평단가는 이동평균법(가중평균단가, FIFO 아님)을 사용한다.

Streamlit 위젯 코드는 포함하지 않는다 (pages/4_포트폴리오_추적.py 담당).
"""

import datetime

import pandas as pd

from krx_fetch import pykrx_stock


def compute_positions(transactions: list) -> tuple:
    """거래기록으로부터 종목별 보유수량/평단가/실현손익을 재계산.
    returns: (positions: dict[ticker, {...}], errors: list[str])
    """
    txns_sorted = sorted(transactions, key=lambda t: (t["date"], t.get("created_at", "")))
    positions = {}
    errors = []

    for t in txns_sorted:
        ticker = t["ticker"]
        pos = positions.setdefault(ticker, {
            "ticker": ticker, "name": t.get("name", ticker),
            "qty": 0, "avg_cost": 0.0, "realized_pnl": 0.0,
        })
        qty, price = t["qty"], t["price"]

        if t["side"] == "BUY":
            new_qty = pos["qty"] + qty
            pos["avg_cost"] = (pos["avg_cost"] * pos["qty"] + price * qty) / new_qty
            pos["qty"] = new_qty
        elif t["side"] == "SELL":
            sell_qty = qty
            if sell_qty > pos["qty"]:
                errors.append(
                    f"{t['date']} {ticker}: 보유수량({pos['qty']}) 초과 매도 시도({sell_qty}) "
                    f"— 초과분은 무시하고 보유수량만큼만 매도 처리")
                sell_qty = pos["qty"]
            pos["realized_pnl"] += (price - pos["avg_cost"]) * sell_qty
            pos["qty"] -= sell_qty
            if pos["qty"] == 0:
                pos["avg_cost"] = 0.0
        else:
            raise ValueError(f"알 수 없는 거래구분: {t['side']}")

    return positions, errors


def attach_current_prices(positions: dict) -> dict:
    """보유중인(qty>0) 종목에 대해 pykrx 최신 종가를 현재가로 채운다."""
    today = datetime.date.today()
    lookback_start = (today - datetime.timedelta(days=14)).strftime("%Y%m%d")
    today_s = today.strftime("%Y%m%d")

    for ticker, pos in positions.items():
        if pos["qty"] <= 0:
            pos["current_price"] = None
            continue
        df = pykrx_stock(ticker, lookback_start, today_s)
        pos["current_price"] = float(df["close"].iloc[-1]) if len(df) else None

    return positions


def unrealized_pnl(pos: dict) -> float:
    if pos["qty"] <= 0 or pos.get("current_price") is None:
        return 0.0
    return (pos["current_price"] - pos["avg_cost"]) * pos["qty"]


def portfolio_summary(transactions: list) -> dict:
    """종목별 포지션 + 전체 손익 요약. 현재가는 pykrx 최신 종가 기준(실시간 아님)."""
    positions, errors = compute_positions(transactions)
    positions = attach_current_prices(positions)

    total_realized = sum(p["realized_pnl"] for p in positions.values())
    total_unrealized = sum(unrealized_pnl(p) for p in positions.values())
    total_cost_basis = sum(p["avg_cost"] * p["qty"] for p in positions.values() if p["qty"] > 0)
    total_market_value = sum(
        p["current_price"] * p["qty"] for p in positions.values()
        if p["qty"] > 0 and p.get("current_price") is not None
    )
    total_buy_amount = sum(t["qty"] * t["price"] for t in transactions if t["side"] == "BUY")
    total_pnl = total_realized + total_unrealized

    return {
        "positions": positions,
        "errors": errors,
        "total_realized_pnl": total_realized,
        "total_unrealized_pnl": total_unrealized,
        "total_cost_basis": total_cost_basis,
        "total_market_value": total_market_value,
        "total_buy_amount": total_buy_amount,
        "total_pnl": total_pnl,
        "total_return_pct": (total_pnl / total_buy_amount) if total_buy_amount else None,
    }


def _last_price_on_or_before(price_series: pd.Series, d) -> float:
    s = price_series[price_series.index <= d]
    return float(s.iloc[-1]) if len(s) else None


def _daily_portfolio_return_series(transactions: list, date_index: pd.DatetimeIndex) -> pd.Series:
    """money-weighted 누적수익률 시계열 (v1 단순화 — 현금흐름 보정 없음).
    r(d) = (실현손익_누적(d) + 미실현손익_asof(d)) / 누적매수원금_asof(d)
    """
    if not transactions:
        return pd.Series(0.0, index=date_index)

    tickers = sorted(set(t["ticker"] for t in transactions))
    start = date_index[0].strftime("%Y%m%d")
    end = date_index[-1].strftime("%Y%m%d")
    price_history = {tk: pykrx_stock(tk, start, end)["close"] for tk in tickers}

    txns_sorted = sorted(transactions, key=lambda t: (t["date"], t.get("created_at", "")))

    values = []
    for d in date_index:
        d_str = d.strftime("%Y-%m-%d")
        txns_upto = [t for t in txns_sorted if t["date"] <= d_str]
        cost_basis_total = sum(t["qty"] * t["price"] for t in txns_upto if t["side"] == "BUY")
        if cost_basis_total == 0:
            values.append(0.0)
            continue

        positions, _ = compute_positions(txns_upto)
        realized = sum(p["realized_pnl"] for p in positions.values())
        unrealized = 0.0
        for tk, p in positions.items():
            if p["qty"] > 0:
                px = _last_price_on_or_before(price_history.get(tk, pd.Series(dtype=float)), d)
                if px is not None:
                    unrealized += (px - p["avg_cost"]) * p["qty"]

        values.append((realized + unrealized) / cost_basis_total)

    return pd.Series(values, index=date_index)


def benchmark_curve(transactions: list, start: str, end: str) -> tuple:
    """포트폴리오 누적수익률 vs 코스피 BuyHold 누적수익률.
    backtest.strat_buy_hold + CONFIG 를 그대로 재사용해 비용 가정을 통일한다.
    returns: (portfolio_curve: pd.Series, kospi_curve: pd.Series)
    """
    import backtest
    data = backtest.load_from_pykrx(start, end)
    kospi = data["kospi"]
    ret, _ = backtest.strat_buy_hold(kospi, backtest.CONFIG)
    kospi_curve = (1 + ret).cumprod() - 1

    portfolio_curve = _daily_portfolio_return_series(transactions, kospi.index)
    return portfolio_curve, kospi_curve

"""
Plotly 차트 빌더 (공용)
==========================================================
각 페이지에서 재사용하는 인터랙티브 차트 생성 함수 모음.
Figure 생성만 담당하며 Streamlit 위젯 코드는 포함하지 않는다.
"""

import plotly.graph_objects as go


def equity_curves_chart(curves: dict, title: str, log_y: bool = True):
    """전략별 자산곡선 비교 차트. curves: {이름: pd.Series(누적수익배수)}"""
    fig = go.Figure()
    for name, series in curves.items():
        fig.add_trace(go.Scatter(x=series.index, y=series.values, name=name, mode="lines"))
    fig.add_hline(y=1.0, line_dash="dash", line_color="gray")
    fig.update_layout(
        title=title,
        yaxis_type="log" if log_y else "linear",
        xaxis_title="날짜", yaxis_title="누적 수익배수",
        legend=dict(orientation="h", yanchor="bottom", y=1.02),
        margin=dict(t=60, b=40),
    )
    return fig


def price_chart(df, title: str):
    """OHLC 캔들스틱 + 거래량 차트. df: open/high/low/close/volume 컬럼, DatetimeIndex."""
    fig = go.Figure()
    fig.add_trace(go.Candlestick(
        x=df.index, open=df["open"], high=df["high"], low=df["low"], close=df["close"],
        name="가격", yaxis="y",
    ))
    fig.add_trace(go.Bar(
        x=df.index, y=df["volume"], name="거래량", yaxis="y2", opacity=0.3,
    ))
    fig.update_layout(
        title=title,
        xaxis_title="날짜",
        yaxis=dict(title="가격", domain=[0.3, 1.0]),
        yaxis2=dict(title="거래량", domain=[0.0, 0.25]),
        xaxis_rangeslider_visible=False,
        margin=dict(t=60, b=40),
    )
    return fig


def benchmark_compare_chart(portfolio_curve, benchmark_curve, portfolio_label="내 포트폴리오",
                             benchmark_label="코스피(BuyHold)"):
    """포트폴리오 누적수익률 vs 벤치마크 누적수익률 비교 차트. 둘 다 pd.Series(0에서 시작하는 누적수익률)."""
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=portfolio_curve.index, y=portfolio_curve.values * 100,
                              name=portfolio_label, mode="lines", line=dict(width=2.5)))
    fig.add_trace(go.Scatter(x=benchmark_curve.index, y=benchmark_curve.values * 100,
                              name=benchmark_label, mode="lines", line=dict(dash="dash")))
    fig.add_hline(y=0.0, line_dash="dot", line_color="gray")
    fig.update_layout(
        title="누적수익률 비교",
        xaxis_title="날짜", yaxis_title="누적수익률 (%)",
        legend=dict(orientation="h", yanchor="bottom", y=1.02),
        margin=dict(t=60, b=40),
    )
    return fig

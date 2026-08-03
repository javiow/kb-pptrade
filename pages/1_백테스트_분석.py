import datetime

import streamlit as st
from dotenv import load_dotenv

load_dotenv()

import backtest
import bt_service
import charts

st.title("① 백테스트 분석")
st.caption("코스피지수 / 삼성전자 / SK하이닉스 고정 유니버스. 전략 파라미터(CONFIG)는 backtest.py에 고정되어 있으며 이 화면에서 수정할 수 없습니다.")

col1, col2 = st.columns(2)
with col1:
    start_date = st.date_input("조회 시작일", datetime.date(2026, 8, 3))
with col2:
    end_date = st.date_input("조회 종료일", datetime.date(2026, 8, 21))

st.subheader("비교할 전략 선택")
cols = st.columns(len(bt_service.STRATEGY_NAMES))
selected = []
for c, name in zip(cols, bt_service.STRATEGY_NAMES):
    if c.checkbox(name, value=True, key=f"strat_{name}"):
        selected.append(name)

run = st.button("분석하기", type="primary", disabled=(len(selected) == 0))
if len(selected) == 0:
    st.warning("전략을 하나 이상 선택하세요.")


@st.cache_data(ttl=3600, show_spinner="pykrx에서 시세 조회 중...")
def _cached_load_data(start: str, end: str):
    return bt_service.load_data(start, end)


if run:
    start_s = start_date.strftime("%Y%m%d")
    end_s = end_date.strftime("%Y%m%d")
    try:
        data = _cached_load_data(start_s, end_s)
    except SystemExit:
        st.error("pykrx가 설치되어 있지 않습니다. venv에 `pip install pykrx`를 실행하세요.")
        st.stop()
    except Exception as e:
        st.error(f"데이터 조회 실패: {e}. 코스피지수 조회는 KRX 로그인(.env)이 필요합니다.")
        st.stop()

    kospi = data["kospi"]
    if len(kospi) < 60:
        st.warning(f"표본이 {len(kospi)}거래일로 60거래일 미만입니다 — 어떤 결론도 통계적 의미가 없습니다.")

    plain, overlay, curves = bt_service.run_backtest(data, backtest.CONFIG, selected)

    span = f"{kospi.index[0]:%Y-%m-%d} ~ {kospi.index[-1]:%Y-%m-%d} ({len(kospi)}거래일)"
    st.caption(f"기간: {span} · 편도 비용: {backtest.CONFIG['cost_per_side']:.2%}")

    st.subheader("목표변동성 오버레이 OFF")
    st.dataframe(backtest.fmt_table(plain))

    st.subheader(f"목표변동성 오버레이 ON — 연 {backtest.CONFIG['target_vol']:.0%} 타겟")
    st.dataframe(backtest.fmt_table(overlay))

    st.subheader("자산곡선")
    off_curves = {k: v for k, v in curves.items() if not k.endswith("(VT)")}
    on_curves = {k: v for k, v in curves.items() if k.endswith("(VT)")}
    st.plotly_chart(charts.equity_curves_chart(off_curves, "VT OFF"), use_container_width=True)
    st.plotly_chart(charts.equity_curves_chart(on_curves, "VT ON"), use_container_width=True)

    with st.expander("해석 가이드"):
        st.markdown("""
- 1번이 5번(BuyHold)을 못 이기면 변동성 돌파의 엣지는 이 기간에 없었던 것입니다.
- 1번과 2번의 부호가 반대로 나오면 이 시장은 모멘텀이 아니라 반전 시장입니다.
- 3번이 5번 수익의 대부분을 설명하면 장중 리스크를 질 이유가 없다는 뜻입니다.
- 4번의 Vol이 낮은데 Sharpe가 살아있으면 시장중립 엣지가 존재합니다.
- VT ON에서 MDD가 절반으로 줄고 CAGR이 비슷하면, 오버레이는 무조건 씁니다.
- 표본이 60거래일 미만이면 어떤 결론도 통계적 의미가 없습니다.
""")

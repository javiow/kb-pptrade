import datetime

import streamlit as st
from dotenv import load_dotenv

load_dotenv()

import charts
import storage
from krx_fetch import pykrx_stock, pykrx_name, validate

st.title("② 관심종목 시세조회")
st.caption("백테스트(①)의 코스피/삼성전자/SK하이닉스 유니버스와는 무관한, 자유롭게 추가하는 관심종목 목록입니다.")

st.subheader("종목 추가")
add_col1, add_col2 = st.columns([3, 1])
with add_col1:
    new_ticker = st.text_input("종목코드 (예: 005930)", key="new_ticker", label_visibility="collapsed",
                                placeholder="종목코드 (예: 005930)")
with add_col2:
    if st.button("추가", use_container_width=True) and new_ticker.strip():
        ticker = new_ticker.strip()
        try:
            name = pykrx_name(ticker)
        except Exception:
            name = ticker
        storage.add_to_watchlist(ticker, name, source="manual")
        st.rerun()

watchlist = storage.load_watchlist()

st.subheader("관심종목 목록")
if not watchlist:
    st.info("아직 등록된 관심종목이 없습니다. 위에서 종목코드를 입력해 추가하세요.")
else:
    for item in watchlist:
        c1, c2, c3 = st.columns([2, 3, 1])
        c1.write(item["ticker"])
        c2.write(f"{item['name']}  ·  {item.get('source', 'manual')}")
        if c3.button("삭제", key=f"del_{item['ticker']}"):
            storage.remove_from_watchlist(item["ticker"])
            st.rerun()

if watchlist:
    st.subheader("시세 조회")
    options = {f"{it['ticker']} · {it['name']}": it["ticker"] for it in watchlist}
    label = st.selectbox("종목 선택", list(options.keys()))
    ticker = options[label]

    col1, col2 = st.columns(2)
    with col1:
        start_date = st.date_input("조회 시작일", datetime.date(2026, 8, 3), key="wl_start")
    with col2:
        end_date = st.date_input("조회 종료일", datetime.date(2026, 8, 21), key="wl_end")

    @st.cache_data(ttl=3600, show_spinner="시세 조회 중...")
    def _cached_price(ticker: str, start: str, end: str):
        return pykrx_stock(ticker, start, end)

    if st.button("조회하기", type="primary"):
        df = _cached_price(ticker, start_date.strftime("%Y%m%d"), end_date.strftime("%Y%m%d"))
        if df.empty:
            st.error("조회된 데이터가 없습니다.")
        else:
            issues = validate(df, label)
            for issue in issues:
                st.warning(issue)
            st.plotly_chart(charts.price_chart(df, label), use_container_width=True)
            st.dataframe(df.sort_index(ascending=False))

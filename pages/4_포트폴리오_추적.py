import datetime

import streamlit as st
from dotenv import load_dotenv

load_dotenv()

import charts
import portfolio
import storage
from krx_fetch import pykrx_name

st.title("④ 포트폴리오 추적")
st.caption("KB증권 API 연동은 없어 매수/매도를 직접 입력합니다. 현재가는 pykrx 최신 종가 기준으로, 실시간 체결가가 아닙니다.")

st.subheader("거래 입력")
with st.form("txn_form", clear_on_submit=True):
    c1, c2, c3, c4 = st.columns(4)
    txn_date = c1.date_input("거래일", datetime.date.today())
    ticker = c2.text_input("종목코드", placeholder="005930")
    side = c3.selectbox("구분", ["BUY", "SELL"], format_func=lambda v: "매수" if v == "BUY" else "매도")
    qty = c4.number_input("수량", min_value=1, value=1, step=1)
    c5, c6 = st.columns(2)
    price = c5.number_input("체결가", min_value=0, value=0, step=100)
    memo = c6.text_input("메모", value="")
    submitted = st.form_submit_button("거래 추가", type="primary")

    if submitted:
        if not ticker.strip():
            st.error("종목코드를 입력하세요.")
        elif price <= 0:
            st.error("체결가를 입력하세요.")
        else:
            ticker = ticker.strip()
            try:
                name = pykrx_name(ticker)
            except Exception:
                name = ticker
            storage.add_transaction(txn_date.strftime("%Y-%m-%d"), ticker, name, side, int(qty), float(price), memo)
            st.rerun()

transactions = storage.load_transactions()

st.subheader("거래 내역")
if not transactions:
    st.info("아직 입력된 거래가 없습니다.")
else:
    for t in sorted(transactions, key=lambda t: (t["date"], t.get("created_at", "")), reverse=True):
        c1, c2, c3, c4, c5 = st.columns([1.2, 2, 1, 1.5, 0.7])
        c1.write(t["date"])
        c2.write(f"{t['ticker']} · {t.get('name', t['ticker'])}")
        c3.write("매수" if t["side"] == "BUY" else "매도")
        c4.write(f"{t['qty']:,}주 @ {t['price']:,.0f}")
        if c5.button("삭제", key=f"del_txn_{t['id']}"):
            storage.delete_transaction(t["id"])
            st.rerun()

if transactions:
    summary = portfolio.portfolio_summary(transactions)

    for err in summary["errors"]:
        st.warning(err)

    st.subheader("손익 요약")
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("실현손익", f"{summary['total_realized_pnl']:,.0f}")
    m2.metric("미실현손익", f"{summary['total_unrealized_pnl']:,.0f}")
    m3.metric("총손익", f"{summary['total_pnl']:,.0f}")
    m4.metric("총수익률", f"{summary['total_return_pct']:.2%}" if summary["total_return_pct"] is not None else "—")

    st.subheader("종목별 포지션")
    rows = []
    for p in summary["positions"].values():
        rows.append({
            "종목코드": p["ticker"], "종목명": p["name"], "보유수량": p["qty"],
            "평단가": round(p["avg_cost"], 1) if p["qty"] > 0 else None,
            "현재가": p.get("current_price"),
            "실현손익": round(p["realized_pnl"], 0),
            "미실현손익": round(portfolio.unrealized_pnl(p), 0),
        })
    st.dataframe(rows, use_container_width=True, hide_index=True)

    st.subheader("코스피 대비 누적수익률")
    col1, col2 = st.columns(2)
    with col1:
        bench_start = st.date_input("비교 시작일", datetime.date(2026, 8, 3), key="bench_start")
    with col2:
        bench_end = st.date_input("비교 종료일", datetime.date(2026, 8, 21), key="bench_end")

    if st.button("벤치마크 비교 그리기"):
        try:
            port_curve, kospi_curve = portfolio.benchmark_curve(
                transactions, bench_start.strftime("%Y%m%d"), bench_end.strftime("%Y%m%d"))
            st.plotly_chart(charts.benchmark_compare_chart(port_curve, kospi_curve), use_container_width=True)
        except SystemExit:
            st.error("pykrx가 설치되어 있지 않습니다.")
        except Exception as e:
            st.error(f"벤치마크 비교 실패: {e}. 코스피지수 조회는 KRX 로그인(.env)이 필요합니다.")

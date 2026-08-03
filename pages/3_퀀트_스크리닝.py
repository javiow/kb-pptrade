import datetime
import os

import streamlit as st
from dotenv import load_dotenv

load_dotenv()

import screener
import storage

st.title("③ 퀀트 스크리닝")
st.caption("코스피+코스닥 전체 종목 대상. 켜진 필터를 모두 만족(AND)하는 종목만 표시합니다.")

if not (os.getenv("KRX_ID") and os.getenv("KRX_PW")):
    st.warning(
        "KRX_ID / KRX_PW 환경변수가 설정되어 있지 않습니다. "
        "전종목 스크리닝은 data.krx.co.kr 로그인이 필요합니다. "
        "프로젝트 루트의 .env.example을 .env로 복사한 뒤 계정 정보를 입력하세요."
    )

as_of_date = st.date_input("기준일", datetime.date(2026, 8, 3))

st.subheader("필터")

c1, c2 = st.columns([1, 3])
ma_on = c1.checkbox("이동평균선", value=True, key="ma_on")
with c2:
    mc1, mc2 = st.columns(2)
    ma_window = mc1.number_input("기간(일)", min_value=2, max_value=200, value=20, key="ma_window")
    ma_dir = mc2.selectbox("방향", ["above", "below"], format_func=lambda v: "위" if v == "above" else "아래",
                            key="ma_dir")

c1, c2 = st.columns([1, 3])
per_on = c1.checkbox("PER", value=True, key="per_on")
with c2:
    pc1, pc2 = st.columns(2)
    per_op = pc1.selectbox("조건", ["<", ">"], key="per_op")
    per_val = pc2.number_input("값", value=10.0, key="per_val")

c1, c2 = st.columns([1, 3])
pbr_on = c1.checkbox("PBR", value=False, key="pbr_on")
with c2:
    bc1, bc2 = st.columns(2)
    pbr_op = bc1.selectbox("조건 ", ["<", ">"], key="pbr_op")
    pbr_val = bc2.number_input("값 ", value=1.0, key="pbr_val")

c1, c2 = st.columns([1, 3])
div_on = c1.checkbox("배당수익률", value=False, key="div_on")
with c2:
    div_val = st.number_input("최소 배당수익률(%)", value=2.0, key="div_val")

c1, c2 = st.columns([1, 3])
vol_on = c1.checkbox("거래량", value=True, key="vol_on")
with c2:
    vc1, vc2 = st.columns(2)
    vol_window = vc1.number_input("평균 기간(일)", min_value=2, max_value=200, value=20, key="vol_window")
    vol_val = vc2.number_input("최소 평균거래량", min_value=0, value=100000, step=10000, key="vol_val")

run = st.button("스크리닝 실행", type="primary")

if run:
    filters = {
        "ma": {"enabled": ma_on, "window": int(ma_window), "direction": ma_dir},
        "per": {"enabled": per_on, "op": per_op, "value": per_val},
        "pbr": {"enabled": pbr_on, "op": pbr_op, "value": pbr_val},
        "div": {"enabled": div_on, "min_value": div_val},
        "volume": {"enabled": vol_on, "window": int(vol_window), "min_value": vol_val},
    }
    if not any(f["enabled"] for f in filters.values()):
        st.warning("필터를 하나 이상 켜세요.")
        st.stop()

    progress = st.progress(0.0, text="전종목 스냅샷 조회 중...")

    def _cb(done, total):
        progress.progress(done / total, text=f"전종목 스냅샷 조회 중... ({done}/{total})")

    try:
        result, effective_date = screener.run_screen(as_of_date.strftime("%Y%m%d"), filters, progress_cb=_cb)
    except Exception as e:
        progress.empty()
        st.error(f"스크리닝 실패: {e}. KRX 로그인(.env) 설정을 확인하세요.")
        st.stop()
    progress.empty()

    st.caption(f"실제 기준 거래일: {effective_date}")
    st.write(f"{len(result)}개 종목이 조건을 만족합니다.")

    if len(result) > 0:
        selected_rows = st.dataframe(
            result, use_container_width=True, hide_index=True,
            selection_mode="multi-row", on_select="rerun", key="screen_result",
        )
        picked_idx = selected_rows["selection"]["rows"] if selected_rows else []
        if picked_idx:
            picked = result.iloc[picked_idx]
            if st.button(f"선택한 {len(picked)}개 종목 관심종목에 추가"):
                for _, row in picked.iterrows():
                    storage.add_to_watchlist(row["종목코드"], row["종목명"], source="screener")
                st.success("관심종목에 추가했습니다. ②번 페이지에서 확인하세요.")

"""
로컬 JSON 영속화 계층
==========================================================
watchlist.json (관심종목), transactions.json (모의매매 거래기록),
cache/ticker_names.json (종목코드->이름 lazy 캐시) 를 관리합니다.

모든 쓰기는 임시파일 + os.replace 로 원자적으로 처리하여
Streamlit 재실행 도중에도 파일이 깨지지 않도록 합니다.
"""

import json
import os
import uuid
from datetime import datetime, timezone, timedelta

DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
CACHE_DIR = os.path.join(DATA_DIR, "cache")
WATCHLIST_PATH = os.path.join(DATA_DIR, "watchlist.json")
TRANSACTIONS_PATH = os.path.join(DATA_DIR, "transactions.json")
TICKER_NAMES_PATH = os.path.join(CACHE_DIR, "ticker_names.json")

KST = timezone(timedelta(hours=9))


def _ensure_dirs():
    os.makedirs(CACHE_DIR, exist_ok=True)


def _read_json(path, default):
    if not os.path.exists(path):
        return default
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _atomic_write_json(path, data):
    _ensure_dirs()
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, path)


def _now_iso():
    return datetime.now(KST).isoformat()


# ==========================================================
# 관심종목 (watchlist.json)
# ==========================================================
def load_watchlist():
    doc = _read_json(WATCHLIST_PATH, {"version": 1, "items": []})
    return doc["items"]


def save_watchlist(items):
    _atomic_write_json(WATCHLIST_PATH, {"version": 1, "items": items})


def add_to_watchlist(ticker, name, source="manual"):
    items = load_watchlist()
    if any(it["ticker"] == ticker for it in items):
        return items
    items.append({
        "ticker": ticker,
        "name": name,
        "added_at": _now_iso(),
        "source": source,
    })
    save_watchlist(items)
    return items


def remove_from_watchlist(ticker):
    items = [it for it in load_watchlist() if it["ticker"] != ticker]
    save_watchlist(items)
    return items


# ==========================================================
# 거래기록 (transactions.json)
# ==========================================================
def load_transactions():
    doc = _read_json(TRANSACTIONS_PATH, {"version": 1, "transactions": []})
    return doc["transactions"]


def save_transactions(transactions):
    _atomic_write_json(TRANSACTIONS_PATH, {"version": 1, "transactions": transactions})


def add_transaction(date, ticker, name, side, qty, price, memo=""):
    txns = load_transactions()
    txns.append({
        "id": str(uuid.uuid4()),
        "date": date,
        "ticker": ticker,
        "name": name,
        "side": side,        # "BUY" | "SELL"
        "qty": qty,
        "price": price,
        "memo": memo,
        "created_at": _now_iso(),
    })
    save_transactions(txns)
    return txns


def delete_transaction(txn_id):
    txns = [t for t in load_transactions() if t["id"] != txn_id]
    save_transactions(txns)
    return txns


# ==========================================================
# 종목명 캐시 (스크리닝 결과의 소수 종목만 lazy 조회)
# ==========================================================
def load_ticker_names():
    return _read_json(TICKER_NAMES_PATH, {})


def get_cached_name(ticker):
    return load_ticker_names().get(ticker)


def cache_ticker_name(ticker, name):
    names = load_ticker_names()
    names[ticker] = name
    _atomic_write_json(TICKER_NAMES_PATH, names)


def save_ticker_names(names: dict):
    _atomic_write_json(TICKER_NAMES_PATH, names)

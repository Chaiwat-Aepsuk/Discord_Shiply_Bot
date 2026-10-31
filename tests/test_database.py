"""ระยะ 3: SQLite"""

import sqlite3
from dataclasses import replace
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

import database
from database import DatabaseError, OrderRecord, fetch_all_orders, init_db, insert_order

TZ = ZoneInfo("Asia/Bangkok")

RECORD = OrderRecord(
    product_name="Discord Nitro",
    package_days=30,
    remaining_days=10,
    expiry_date=date(2026, 11, 1),
    price=150,
    payment_method="PromptPay",
    customer_id=123456789012345678,
    admin_id=987654321098765432,
    created_at=datetime(2026, 10, 23, 14, 30, 5, tzinfo=TZ),
    announcement_message_id=1562999999999999999,
    purchase_date=date(2026, 10, 23),
)


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "data" / "orders.db"
    init_db(path)
    return path


def count_rows(path):
    with sqlite3.connect(path) as conn:
        return conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]


def test_init_creates_folder_and_is_repeatable(tmp_path):
    path = tmp_path / "new" / "nested" / "orders.db"
    init_db(path)
    init_db(path)
    assert path.exists()


def test_insert_and_read_back_all_fields(db):
    order_id = insert_order(db, RECORD)
    [row] = fetch_all_orders(db)
    assert row == {
        "id": order_id,
        "product_name": "Discord Nitro",
        "package_days": 30,
        "remaining_days": 10,
        "expiry_date": "2026-11-01",
        "price": 150,
        "payment_method": "PromptPay",
        "customer_id": 123456789012345678,
        "admin_id": 987654321098765432,
        "created_at": "2026-10-23T14:30:05+07:00",
        "announcement_message_id": 1562999999999999999,
        "purchase_date": "2026-10-23",
    }


def test_package_and_remaining_stored_separately(db):
    insert_order(db, replace(RECORD, package_days=30, remaining_days=7))
    [row] = fetch_all_orders(db)
    assert (row["package_days"], row["remaining_days"]) == (30, 7)


def test_thai_text_and_large_ids_roundtrip(db):
    insert_order(db, replace(RECORD, product_name="สินค้าทดสอบ", payment_method="โอนธนาคาร",
                             customer_id=99999999999999999999))
    [row] = fetch_all_orders(db)
    assert row["product_name"] == "สินค้าทดสอบ"
    assert row["payment_method"] == "โอนธนาคาร"
    # ID 20 หลักเกินขนาด INTEGER ของ SQLite (2^63-1) ต้องยังเก็บได้ครบทุกหลัก
    assert row["customer_id"] == 99999999999999999999


def test_order_ids_increase(db):
    first = insert_order(db, RECORD)
    second = insert_order(db, replace(RECORD, announcement_message_id=RECORD.announcement_message_id + 1))
    assert second > first
    assert [r["id"] for r in fetch_all_orders(db)] == [first, second]


def test_duplicate_message_id_rejected_without_extra_row(db):
    insert_order(db, RECORD)
    with pytest.raises(DatabaseError, match="เงื่อนไข"):
        insert_order(db, RECORD)
    assert count_rows(db) == 1


@pytest.mark.parametrize("changes", [
    {"package_days": 0},
    {"remaining_days": 0},
    {"price": -1},
    {"product_name": "   "},
])
def test_constraints_reject_bad_values_and_leave_no_row(db, changes):
    with pytest.raises(DatabaseError):
        insert_order(db, replace(RECORD, **changes))
    assert count_rows(db) == 0


def test_naive_created_at_is_rejected(db):
    with pytest.raises(ValueError):
        insert_order(db, replace(RECORD, created_at=datetime(2026, 10, 23, 14, 30)))


def test_insert_fails_when_table_missing(tmp_path):
    path = tmp_path / "empty.db"
    sqlite3.connect(path).close()
    with pytest.raises(DatabaseError, match="ไม่สำเร็จ"):
        insert_order(path, RECORD)


def test_insert_fails_when_db_path_is_a_folder(tmp_path):
    with pytest.raises(DatabaseError):
        insert_order(tmp_path, RECORD)


def test_insert_fails_when_database_locked(db):
    # จำลองโปรแกรมอื่นล็อกไฟล์อยู่ (เช่น OneDrive หรือโปรแกรมเปิด DB)
    locker = sqlite3.connect(db)
    locker.execute("BEGIN EXCLUSIVE")
    original = database._connect

    def fast_timeout(path):
        conn = original(path)
        conn.execute("PRAGMA busy_timeout = 100")
        return conn

    database._connect = fast_timeout
    try:
        with pytest.raises(DatabaseError):
            insert_order(db, RECORD)
    finally:
        database._connect = original
        locker.rollback()
        locker.close()
    assert count_rows(db) == 0


def test_unverifiable_insert_is_not_reported_as_success(db, monkeypatch):
    # จำลองกรณีอ่านกลับแล้วไม่พบแถว: ต้องไม่รายงานว่าสำเร็จ
    original = database._connect

    class NoReadBack:
        def __init__(self, conn):
            self._conn = conn

        def __getattr__(self, name):
            return getattr(self._conn, name)

        def __enter__(self):
            return self._conn.__enter__()

        def __exit__(self, *args):
            return self._conn.__exit__(*args)

        def execute(self, sql, *params):
            if sql.startswith("SELECT"):
                return self._conn.execute("SELECT 1 WHERE 0")
            return self._conn.execute(sql, *params)

    monkeypatch.setattr(database, "_connect", lambda path: NoReadBack(original(path)))
    with pytest.raises(DatabaseError, match="ยืนยันผล"):
        insert_order(db, RECORD)


def test_fetch_missing_db_raises(tmp_path):
    with pytest.raises(DatabaseError, match="ไม่พบ"):
        fetch_all_orders(tmp_path / "missing.db")


def test_fetch_empty_db(db):
    assert fetch_all_orders(db) == []

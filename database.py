"""การทำงานกับ SQLite สำหรับคำสั่งซื้อ

ฟังก์ชันในไฟล์นี้เป็นแบบ blocking ฝั่งบอทควรเรียกผ่าน asyncio.to_thread
"""

import sqlite3
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import date, datetime
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS orders (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    product_name            TEXT    NOT NULL CHECK (length(trim(product_name)) > 0),
    package_days            INTEGER NOT NULL CHECK (package_days >= 1),
    remaining_days          INTEGER NOT NULL CHECK (remaining_days >= 1),
    expiry_date             TEXT    NOT NULL,  -- YYYY-MM-DD
    price                   INTEGER NOT NULL CHECK (price >= 0),  -- THB
    payment_method          TEXT    NOT NULL,
    -- Discord ID เก็บเป็น TEXT เพราะ ID 20 หลักเกินขนาด INTEGER ของ SQLite
    customer_id             TEXT    NOT NULL,
    admin_id                TEXT    NOT NULL,
    created_at              TEXT    NOT NULL,  -- ISO 8601 พร้อมเขตเวลา +07:00
    announcement_message_id TEXT    NOT NULL UNIQUE,
    purchase_date           TEXT               -- YYYY-MM-DD วันที่ลูกค้าซื้อ (ไม่ย้อนหลัง = วันที่ส่ง)
)
"""

ID_COLUMNS = ("customer_id", "admin_id", "announcement_message_id")

COLUMNS = (
    "product_name", "package_days", "remaining_days", "expiry_date", "price",
    "payment_method", "customer_id", "admin_id", "created_at", "announcement_message_id", "purchase_date",
)


class DatabaseError(Exception):
    """บันทึกหรืออ่าน SQLite ไม่สำเร็จ ข้อความเข้าใจได้อยู่ใน str(e) และ exception เดิมอยู่ใน __cause__"""


@dataclass(frozen=True)
class OrderRecord:
    product_name: str
    package_days: int
    remaining_days: int
    expiry_date: date
    price: int
    payment_method: str
    customer_id: int
    admin_id: int
    created_at: datetime
    announcement_message_id: int
    purchase_date: date


def _connect(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def init_db(db_path: Path) -> None:
    """สร้างโฟลเดอร์และตารางถ้ายังไม่มี เรียกซ้ำได้"""
    try:
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        with closing(_connect(db_path)) as conn, conn:
            conn.execute(SCHEMA)
            _migrate(conn)
    except (sqlite3.Error, OSError) as e:
        raise DatabaseError(f"เตรียมฐานข้อมูลไม่สำเร็จ ({type(e).__name__})") from e


def _migrate(conn: sqlite3.Connection) -> None:
    """เพิ่มคอลัมน์ที่มีในเวอร์ชันใหม่ให้ฐานข้อมูลเดิม โดยไม่ลบข้อมูลที่มีอยู่"""
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(orders)")}
    if "purchase_date" not in columns:
        conn.execute("ALTER TABLE orders ADD COLUMN purchase_date TEXT")
        # รายการก่อนมีระบบย้อนหลัง: วันที่ซื้อ = วันที่ส่ง (created_at เป็นเวลากรุงเทพฯ)
        conn.execute("UPDATE orders SET purchase_date = substr(created_at, 1, 10) WHERE purchase_date IS NULL")


def insert_order(db_path: Path, record: OrderRecord) -> int:
    """บันทึกคำสั่งซื้อแล้วอ่านกลับเพื่อยืนยัน คืนเลข id ของแถว

    ถ้าไม่สำเร็จจะ raise DatabaseError และไม่มีแถวค้างอยู่ในฐานข้อมูล
    """
    if record.created_at.tzinfo is None:
        raise ValueError("created_at ต้องมีเขตเวลา")
    values = asdict(record)
    values["expiry_date"] = record.expiry_date.isoformat()
    values["purchase_date"] = record.purchase_date.isoformat()
    values["created_at"] = record.created_at.isoformat(timespec="seconds")
    for column in ID_COLUMNS:
        values[column] = str(values[column])

    placeholders = ", ".join(f":{c}" for c in COLUMNS)
    try:
        with closing(_connect(db_path)) as conn:
            with conn:  # commit เมื่อสำเร็จ rollback เมื่อเกิดข้อผิดพลาด
                cursor = conn.execute(
                    f"INSERT INTO orders ({', '.join(COLUMNS)}) VALUES ({placeholders})", values
                )
                order_id = cursor.lastrowid
            saved = conn.execute(
                "SELECT announcement_message_id FROM orders WHERE id = ?", (order_id,)
            ).fetchone()
    except sqlite3.IntegrityError as e:
        raise DatabaseError(f"ข้อมูลไม่ผ่านเงื่อนไขของฐานข้อมูล ({e})") from e
    except (sqlite3.Error, OverflowError, TypeError, ValueError) as e:
        raise DatabaseError(f"บันทึกฐานข้อมูลไม่สำเร็จ ({type(e).__name__}: {e})") from e

    if saved is None or saved["announcement_message_id"] != str(record.announcement_message_id):
        raise DatabaseError("บันทึกแล้วแต่อ่านกลับไม่พบรายการ ไม่สามารถยืนยันผลได้")
    return order_id


# คอลัมน์ที่ /edit_order แก้ได้ (วันที่สร้างและผู้บันทึกคงเดิม)
# announcement_message_id เปลี่ยนเพราะแก้แล้วส่งประกาศใหม่
EDITABLE_COLUMNS = (
    "product_name", "package_days", "remaining_days", "expiry_date", "price",
    "payment_method", "customer_id", "purchase_date", "announcement_message_id",
)


def _row_to_order(row: sqlite3.Row) -> dict:
    order = dict(row)
    for column in ID_COLUMNS:
        order[column] = int(order[column])
    return order


def fetch_order(db_path: Path, order_id: int) -> dict | None:
    """อ่านคำสั่งซื้อเลขที่ order_id คืน None ถ้าไม่พบ"""
    if not Path(db_path).exists():
        raise DatabaseError("ไม่พบไฟล์ฐานข้อมูล")
    try:
        with closing(_connect(db_path)) as conn:
            row = conn.execute(f"SELECT id, {', '.join(COLUMNS)} FROM orders WHERE id = ?", (order_id,)).fetchone()
    except (sqlite3.Error, OverflowError) as e:
        raise DatabaseError(f"อ่านฐานข้อมูลไม่สำเร็จ ({type(e).__name__}: {e})") from e
    return _row_to_order(row) if row else None


def update_order(db_path: Path, order_id: int, values: dict) -> None:
    """แก้คอลัมน์ใน EDITABLE_COLUMNS ของคำสั่งซื้อ แล้วอ่านกลับเพื่อยืนยัน

    values: product_name, package_days, remaining_days, expiry_date (date), price,
    payment_method, customer_id (int), purchase_date (date), announcement_message_id (int)
    """
    if set(values) != set(EDITABLE_COLUMNS):
        raise ValueError(f"ต้องระบุคอลัมน์ให้ครบ: {', '.join(EDITABLE_COLUMNS)}")
    params = dict(values)
    params["expiry_date"] = values["expiry_date"].isoformat()
    params["purchase_date"] = values["purchase_date"].isoformat()
    for column in ("customer_id", "announcement_message_id"):
        params[column] = str(values[column])
    params["id"] = order_id
    assignments = ", ".join(f"{c} = :{c}" for c in EDITABLE_COLUMNS)
    try:
        with closing(_connect(db_path)) as conn:
            with conn:
                cursor = conn.execute(f"UPDATE orders SET {assignments} WHERE id = :id", params)
            if cursor.rowcount != 1:
                raise DatabaseError(f"ไม่พบคำสั่งซื้อเลขที่ #{order_id}")
            saved = conn.execute(
                f"SELECT {', '.join(EDITABLE_COLUMNS)} FROM orders WHERE id = ?", (order_id,)
            ).fetchone()
    except sqlite3.IntegrityError as e:
        raise DatabaseError(f"ข้อมูลไม่ผ่านเงื่อนไขของฐานข้อมูล ({e})") from e
    except (sqlite3.Error, OverflowError, TypeError, ValueError) as e:
        raise DatabaseError(f"แก้ไขฐานข้อมูลไม่สำเร็จ ({type(e).__name__}: {e})") from e

    if saved is None or any(saved[c] != params[c] for c in EDITABLE_COLUMNS):
        raise DatabaseError("แก้ไขแล้วแต่อ่านกลับไม่ตรงกัน ไม่สามารถยืนยันผลได้")


def delete_order(db_path: Path, order_id: int) -> None:
    """ลบคำสั่งซื้อเลขที่ order_id แล้วตรวจว่าไม่มีแถวนั้นเหลืออยู่"""
    try:
        with closing(_connect(db_path)) as conn:
            with conn:
                cursor = conn.execute("DELETE FROM orders WHERE id = ?", (order_id,))
            if cursor.rowcount != 1:
                raise DatabaseError(f"ไม่พบคำสั่งซื้อเลขที่ #{order_id}")
            left = conn.execute("SELECT 1 FROM orders WHERE id = ?", (order_id,)).fetchone()
    except (sqlite3.Error, OverflowError) as e:
        raise DatabaseError(f"ลบจากฐานข้อมูลไม่สำเร็จ ({type(e).__name__}: {e})") from e
    if left is not None:
        raise DatabaseError("ลบแล้วแต่ยังพบรายการอยู่ ไม่สามารถยืนยันผลได้")


def fetch_all_orders(db_path: Path) -> list[dict]:
    """อ่านคำสั่งซื้อทั้งหมด เรียงตาม id"""
    if not Path(db_path).exists():
        raise DatabaseError("ไม่พบไฟล์ฐานข้อมูล")
    try:
        with closing(_connect(db_path)) as conn:
            rows = conn.execute(f"SELECT id, {', '.join(COLUMNS)} FROM orders ORDER BY id").fetchall()
    except sqlite3.Error as e:
        raise DatabaseError(f"อ่านฐานข้อมูลไม่สำเร็จ ({type(e).__name__}: {e})") from e
    return [_row_to_order(row) for row in rows]

"""ระบบซื้อย้อนหลัง: ลูกค้าซื้อไว้ก่อน แอดมินส่งทีหลัง"""

import asyncio
import sqlite3
from datetime import date, datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

import orders
from database import fetch_all_orders, init_db
from exporter import export_orders
from order_utils import MAX_BACKDATE_DAYS, OrderInput, expiry_status, parse_purchase_date
from orders import OrderDraft, ReviewView, build_announcement, build_preview, submit_order

TZ = ZoneInfo("Asia/Bangkok")
TODAY = date(2026, 1, 20)
MESSAGE_ID = 1563000000000000001


def run(coro):
    return asyncio.run(coro)


def make_draft(remaining=32, purchase=None, product="Discord Nitro"):
    draft = OrderDraft(
        admin_id=987654321098765432,
        order=OrderInput(product, 30, 150, 123456789012345678, remaining),
        payment_method="PromptPay",
    )
    draft.purchase_date = purchase
    return draft


def fields(embed):
    return {f.name: f.value for f in embed.fields}


# --- แปลงวันที่ ----------------------------------------------------------------

@pytest.mark.parametrize("text", ["1/1/2569", "01/01/2569", "1/1/2026", "1-1-2026", "1.1.2569", " 1/1/2569 "])
def test_parse_buddhist_and_christian_years(text):
    assert parse_purchase_date(text, TODAY) == (date(2026, 1, 1), None)


def test_parse_today_is_allowed():
    assert parse_purchase_date("20/1/2569", TODAY) == (TODAY, None)


@pytest.mark.parametrize("text, expected", [
    ("2026-01-01", "รูปแบบ"),      # ปี-เดือน-วัน ไม่รับ
    ("1/1/69", "รูปแบบ"),
    ("abc", "รูปแบบ"),
    ("31/2/2569", "ไม่มีวันที่"),
    ("29/2/2569", "ไม่มีวันที่"),   # 2026 ไม่ใช่ปีอธิกสุรทิน
    ("21/1/2569", "อนาคต"),
    ("1/1/2566", "ย้อนหลังได้ไม่เกิน"),
])
def test_parse_rejects_invalid(text, expected):
    value, error = parse_purchase_date(text, TODAY)
    assert value is None and expected in error


def test_backdate_limit_boundary():
    assert parse_purchase_date("21/1/2024", TODAY)[1] is None  # 730 วันพอดี
    assert MAX_BACKDATE_DAYS == 730
    assert parse_purchase_date("20/1/2024", TODAY)[0] is None  # 731 วัน


# --- สถานะวันหมดอายุ -----------------------------------------------------------

def test_status_days_left():
    assert expiry_status(date(2026, 2, 1), TODAY) == "เหลืออีก 13 วัน (นับวันนี้)"


def test_status_last_day():
    assert "วันสุดท้าย" in expiry_status(TODAY, TODAY)


def test_status_expired():
    assert expiry_status(date(2026, 2, 1), date(2026, 2, 2)) == "⚠️ หมดอายุแล้วเมื่อ 01/02/2026 (1 วันที่แล้ว)"


# --- ตัวอย่างจากผู้ใช้ ----------------------------------------------------------

def test_user_example_delivered_mid_period():
    # ซื้อ 1/1/2569 วันคงเหลือ 32 วัน → หมดอายุ 1/2/2569 แอดมินส่ง 20/1/2569
    draft = make_draft(remaining=32, purchase=date(2026, 1, 1))
    assert draft.expiry(TODAY) == date(2026, 2, 1)
    preview = fields(build_preview(draft, datetime(2026, 1, 20, 10, 0, tzinfo=TZ)))
    assert preview["📅 วันที่ซื้อ"] == "```01/01/2026```"
    assert preview["⏳ หมดอายุ"] == "```01/02/2026```"
    admin = preview["🔒 สำหรับแอดมิน (ไม่แสดงในประกาศ)"]
    assert "วันคงเหลือ ณ วันที่ซื้อ: **32 วัน**" in admin
    assert "สถานะ ณ วันนี้: เหลืออีก 13 วัน (นับวันนี้)" in admin


def test_user_example_delivered_after_expiry_is_allowed_with_warning():
    draft = make_draft(remaining=32, purchase=date(2026, 1, 1))
    preview = fields(build_preview(draft, datetime(2026, 2, 2, 10, 0, tzinfo=TZ)))
    assert "สถานะ ณ วันนี้: ⚠️ หมดอายุแล้ว" in preview["🔒 สำหรับแอดมิน (ไม่แสดงในประกาศ)"]


def test_without_backdate_expiry_counts_from_today():
    assert make_draft(remaining=32).expiry(TODAY) == date(2026, 2, 20)


# --- ประกาศ --------------------------------------------------------------------

def test_announcement_shows_purchase_date_only_when_backdated():
    sent = datetime(2026, 1, 20, 10, 0, tzinfo=TZ)
    _, backdated, _ = build_announcement(make_draft(purchase=date(2026, 1, 1)), date(2026, 2, 1), sent)
    _, normal, _ = build_announcement(make_draft(), date(2026, 2, 20), sent)
    assert fields(backdated)["📅 วันที่ซื้อ"] == "```01/01/2026```"
    assert "📅 วันที่ซื้อ" not in fields(normal)


def test_announcement_has_no_expired_warning():
    _, embed, _ = build_announcement(make_draft(purchase=date(2026, 1, 1)), date(2026, 2, 1),
                                     datetime(2026, 2, 5, tzinfo=TZ))
    assert not any("หมดอายุแล้ว" in str(v) for v in fields(embed).values())
    assert not any("สถานะ" in name for name in fields(embed))


def test_preview_suggests_backdate_button_when_not_backdated():
    embed = build_preview(make_draft(), datetime(2026, 1, 20, tzinfo=TZ))
    assert "ซื้อย้อนหลัง" in embed.footer.text
    assert "สถานะ" not in fields(embed)["🔒 สำหรับแอดมิน (ไม่แสดงในประกาศ)"]


# --- บันทึก --------------------------------------------------------------------

class FakeEvents:
    def __init__(self):
        self.logged = []

    async def log(self, event, **kwargs):
        self.logged.append((event, kwargs))


class FakeChannel:
    def __init__(self):
        self.sent = []

    async def send(self, **kwargs):
        self.sent.append(kwargs)
        return SimpleNamespace(id=MESSAGE_ID, jump_url="URL")


def submit(draft, db, now):
    channel, events = FakeChannel(), FakeEvents()

    async def get_channel():
        return channel

    result = run(submit_order(draft, get_channel, db, events, now=now))
    return result, channel, events


def test_backdated_order_saved_with_purchase_date(tmp_path):
    db = tmp_path / "orders.db"
    init_db(db)
    result, channel, events = submit(make_draft(purchase=date(2026, 1, 1)), db,
                                     datetime(2026, 2, 2, 9, 0, tzinfo=TZ))
    assert result.status == "success"
    [row] = fetch_all_orders(db)
    assert row["purchase_date"] == "2026-01-01"
    assert row["expiry_date"] == "2026-02-01"
    assert row["created_at"].startswith("2026-02-02")  # เวลาที่ส่งจริงยังเก็บแยก
    assert "ซื้อ=01/01/2026 (ย้อนหลัง)" in events.logged[0][1]["details"]


def test_normal_order_purchase_date_is_send_date(tmp_path):
    db = tmp_path / "orders.db"
    init_db(db)
    submit(make_draft(), db, datetime(2026, 1, 20, 9, 0, tzinfo=TZ))
    [row] = fetch_all_orders(db)
    assert row["purchase_date"] == "2026-01-20"


def test_excel_has_purchase_date_column(tmp_path):
    db = tmp_path / "orders.db"
    init_db(db)
    submit(make_draft(purchase=date(2026, 1, 1)), db, datetime(2026, 1, 20, 9, 0, tzinfo=TZ))
    path, _ = export_orders(db, tmp_path, datetime(2026, 1, 20, 9, 0, tzinfo=TZ))
    from openpyxl import load_workbook
    ws = load_workbook(path).active
    header = [c.value for c in ws[1]]
    row = dict(zip(header, [c.value for c in ws[2]]))
    assert row["วันที่ซื้อ"] == datetime(2026, 1, 1)


# --- ฐานข้อมูลเดิม (ก่อนมีระบบย้อนหลัง) -------------------------------------------

OLD_SCHEMA = """
CREATE TABLE orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    product_name TEXT NOT NULL, package_days INTEGER NOT NULL, remaining_days INTEGER NOT NULL,
    expiry_date TEXT NOT NULL, price INTEGER NOT NULL, payment_method TEXT NOT NULL,
    customer_id TEXT NOT NULL, admin_id TEXT NOT NULL, created_at TEXT NOT NULL,
    announcement_message_id TEXT NOT NULL UNIQUE
)
"""


def test_old_database_is_migrated_without_losing_orders(tmp_path):
    db = tmp_path / "old.db"
    with sqlite3.connect(db) as conn:
        conn.execute(OLD_SCHEMA)
        conn.execute(
            "INSERT INTO orders VALUES (1, 'Nitro', 30, 10, '2026-11-04', 150, 'PromptPay', "
            "'123456789012345678', '987654321098765432', '2026-10-26T04:30:00+07:00', '1563000000000000009')"
        )
    conn.close()

    init_db(db)
    init_db(db)  # เรียกซ้ำต้องไม่ error

    [row] = fetch_all_orders(db)
    assert row["product_name"] == "Nitro"
    assert row["purchase_date"] == "2026-10-26"  # เติมจากวันที่ส่ง

    # บันทึกรายการใหม่ต่อได้
    submit(make_draft(purchase=date(2026, 1, 1)), db, datetime(2026, 1, 20, 9, 0, tzinfo=TZ))
    assert len(fetch_all_orders(db)) == 2


# --- UI ------------------------------------------------------------------------

def test_review_has_backdate_button():
    async def build():
        return [ReviewView(SimpleNamespace(), make_draft()),
                ReviewView(SimpleNamespace(), make_draft(product="สินค้าใหม่"))]

    catalog, temporary = run(build())
    assert [b.label for b in catalog.children] == ["ยืนยัน", "แก้ไข", "📅 ซื้อย้อนหลัง", "ยกเลิก"]
    assert [b.label for b in temporary.children] == ["ยืนยัน", "แก้ไข", "เพิ่มรูป", "📅 ซื้อย้อนหลัง", "ยกเลิก"]


def test_backdate_modal_limits_and_prefill():
    async def build():
        return orders.BackdateModal(SimpleNamespace(), make_draft(purchase=date(2026, 1, 1)), previous_view=None)

    modal = run(build())
    [label] = modal.children
    assert len(modal.title) <= 45 and len(label.text) <= 45 and len(label.description) <= 100
    assert label.component.default == "01/01/2026"
    assert label.component.required is False


def _submit_backdate(text, draft, today):
    shown = []

    class Flow:
        async def show_review(self, interaction, draft, note=None):
            shown.append(note)

    async def go():
        stopped = SimpleNamespace(stop=lambda: None)
        modal = orders.BackdateModal(Flow(), draft, previous_view=stopped)
        modal.purchase._value = text
        orders.now_bangkok = lambda: datetime.combine(today, datetime.min.time(), TZ)
        try:
            await modal.on_submit(SimpleNamespace())
        finally:
            orders.now_bangkok = original_now

    original_now = orders.now_bangkok
    run(go())
    return shown[0]


def test_backdate_modal_sets_date():
    draft = make_draft()
    assert _submit_backdate("1/1/2569", draft, TODAY) is None
    assert draft.purchase_date == date(2026, 1, 1)


def test_backdate_modal_blank_clears():
    draft = make_draft(purchase=date(2026, 1, 1))
    _submit_backdate("", draft, TODAY)
    assert draft.purchase_date is None


def test_backdate_modal_today_is_not_backdated():
    draft = make_draft()
    _submit_backdate("20/1/2569", draft, TODAY)
    assert draft.purchase_date is None


def test_backdate_modal_invalid_keeps_previous_value():
    draft = make_draft(purchase=date(2026, 1, 1))
    note = _submit_backdate("31/2/2569", draft, TODAY)
    assert "ไม่มีวันที่" in note
    assert draft.purchase_date == date(2026, 1, 1)

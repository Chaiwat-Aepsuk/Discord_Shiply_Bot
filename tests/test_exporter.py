"""ระยะ 7: ส่งออก Excel"""

import asyncio
from dataclasses import replace
from datetime import date, datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import discord
import pytest
from openpyxl import load_workbook

import config
from database import OrderRecord, init_db, insert_order
from exporter import COLUMNS, ExportCommand, ExportError, export_orders

TZ = ZoneInfo("Asia/Bangkok")
NOW = datetime(2026, 10, 26, 9, 15, 30, tzinfo=TZ)

RECORD = OrderRecord(
    product_name="Discord Nitro",
    package_days=30,
    remaining_days=10,
    expiry_date=date(2026, 11, 1),
    price=1500,
    payment_method="โอนธนาคาร",
    customer_id=123456789012345678,
    admin_id=987654321098765432,
    created_at=datetime(2026, 10, 23, 14, 30, tzinfo=TZ),
    announcement_message_id=1563000000000000001,
    purchase_date=date(2026, 10, 23),
)


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "orders.db"
    init_db(path)
    return path


def rows(path):
    ws = load_workbook(path).active
    return [[cell.value for cell in row] for row in ws.iter_rows()]


def run(coro):
    return asyncio.run(coro)


# --- สร้างไฟล์ ----------------------------------------------------------------

def test_export_file_name_and_location(db, tmp_path):
    path, count = export_orders(db, tmp_path / "exports", NOW)
    assert path == tmp_path / "exports" / "orders_20261026_091530.xlsx"
    assert path.exists() and count == 0


def test_empty_db_exports_header_only(db, tmp_path):
    path, _ = export_orders(db, tmp_path, NOW)
    assert rows(path) == [[header for header, *_ in COLUMNS]]


def test_exported_values(db, tmp_path):
    insert_order(db, RECORD)
    path, count = export_orders(db, tmp_path, NOW)
    assert count == 1
    header, row = rows(path)
    data = dict(zip(header, row))
    assert data["เลขที่"] == 1
    assert data["วันที่สร้าง"] == datetime(2026, 10, 23, 14, 30)
    assert data["วันที่ซื้อ"] == datetime(2026, 10, 23)
    assert data["สินค้า"] == "Discord Nitro"
    assert data["ระยะเวลาแพ็กเกจ (วัน)"] == 30
    assert data["จำนวนวันคงเหลือ (วัน)"] == 10
    assert data["วันหมดอายุ"] == datetime(2026, 11, 1)
    assert data["ราคา (บาท)"] == 1500
    assert data["วิธีชำระเงิน"] == "โอนธนาคาร"


def test_discord_ids_kept_exactly_as_text(db, tmp_path):
    insert_order(db, RECORD)
    path, _ = export_orders(db, tmp_path, NOW)
    data = dict(zip(*rows(path)))
    # Excel ปัดตัวเลขเกิน 15 หลัก จึงต้องเป็นข้อความครบทุกหลัก
    assert data["Discord ID ลูกค้า"] == "123456789012345678"
    assert data["Discord ID แอดมิน"] == "987654321098765432"
    assert data["Message ID ประกาศ"] == "1563000000000000001"


def test_date_formats(db, tmp_path):
    insert_order(db, RECORD)
    path, _ = export_orders(db, tmp_path, NOW)
    ws = load_workbook(path).active
    assert ws["B2"].number_format == "DD/MM/YYYY HH:MM"
    assert ws["C2"].number_format == "DD/MM/YYYY"  # วันที่ซื้อ
    assert ws["G2"].number_format == "DD/MM/YYYY"  # วันหมดอายุ
    assert ws["H2"].number_format == "#,##0"


def test_created_at_shown_in_bangkok_time(db, tmp_path):
    utc_time = datetime(2026, 10, 23, 20, 0, tzinfo=ZoneInfo("UTC"))  # = 03:00 วันที่ 24 กรุงเทพฯ
    insert_order(db, replace(RECORD, created_at=utc_time))
    path, _ = export_orders(db, tmp_path, NOW)
    assert dict(zip(*rows(path)))["วันที่สร้าง"] == datetime(2026, 10, 24, 3, 0)


def test_text_starting_with_equals_is_not_a_formula(db, tmp_path):
    insert_order(db, replace(RECORD, product_name='=HYPERLINK("http://evil","x")'))
    path, _ = export_orders(db, tmp_path, NOW)
    ws = load_workbook(path).active
    assert ws["D2"].data_type == "s"
    assert ws["D2"].value == '=HYPERLINK("http://evil","x")'


def test_multiple_orders_in_id_order(db, tmp_path):
    for i in range(3):
        insert_order(db, replace(RECORD, announcement_message_id=RECORD.announcement_message_id + i,
                                 product_name=f"สินค้า {i}"))
    path, count = export_orders(db, tmp_path, NOW)
    assert count == 3
    assert [r[0] for r in rows(path)[1:]] == [1, 2, 3]


def test_no_secrets_in_export(db, tmp_path):
    insert_order(db, RECORD)
    path, _ = export_orders(db, tmp_path, NOW)
    token = config.get_token()
    flat = " ".join(str(v) for row in rows(path) for v in row)
    assert token not in flat


# --- ข้อผิดพลาด --------------------------------------------------------------

def test_missing_db_raises_readable_error(tmp_path):
    with pytest.raises(ExportError, match="อ่านฐานข้อมูลไม่สำเร็จ"):
        export_orders(tmp_path / "missing.db", tmp_path, NOW)


def test_unwritable_export_dir_raises_and_leaves_no_file(db, tmp_path):
    blocker = tmp_path / "file_not_dir"
    blocker.write_text("x")
    with pytest.raises(ExportError, match="บันทึกไฟล์ Excel ไม่สำเร็จ"):
        export_orders(db, blocker / "exports", NOW)


# --- คำสั่ง /export_orders ----------------------------------------------------

class FakeEvents:
    def __init__(self):
        self.logged = []

    async def log(self, event, **kwargs):
        self.logged.append((event, kwargs))
        return True

    def names(self):
        return [e.name for e, _ in self.logged]


def make_interaction(has_role=True, followup_error=None):
    calls = SimpleNamespace(responses=[], followups=[])
    roles = [SimpleNamespace(id=config.ADMIN_ROLE_ID)] if has_role else []

    async def send_message(text, ephemeral):
        calls.responses.append((text, ephemeral))

    async def defer(ephemeral, thinking):
        calls.responses.append(("defer", ephemeral))

    async def followup_send(text, ephemeral, file=None):
        if followup_error and file is not None:
            raise followup_error
        calls.followups.append({"text": text, "ephemeral": ephemeral, "file": file})

    interaction = SimpleNamespace(
        user=SimpleNamespace(id=555, roles=roles),
        response=SimpleNamespace(send_message=send_message, defer=defer),
        followup=SimpleNamespace(send=followup_send),
    )
    return interaction, calls


def test_command_denies_without_role(db, tmp_path):
    events = FakeEvents()
    interaction, calls = make_interaction(has_role=False)
    run(ExportCommand(events, db, tmp_path).run(interaction))
    assert calls.responses == [("❌ คุณไม่มีสิทธิ์ใช้คำสั่งนี้", True)]
    assert events.names() == ["PERMISSION_ERROR"]
    assert not list(tmp_path.glob("*.xlsx"))


def test_command_success_sends_ephemeral_file_and_keeps_copy(db, tmp_path):
    insert_order(db, RECORD)
    events = FakeEvents()
    interaction, calls = make_interaction()
    run(ExportCommand(events, db, tmp_path / "exports").run(interaction))
    [followup] = calls.followups
    assert followup["ephemeral"] is True
    assert isinstance(followup["file"], discord.File)
    assert "1 รายการ" in followup["text"]
    assert len(list((tmp_path / "exports").glob("*.xlsx"))) == 1  # สำเนาในเครื่อง
    assert events.names() == ["EXPORT_OK"]
    assert events.logged[0][1]["admin_id"] == 555


def test_command_failure_reports_reason_and_logs(tmp_path):
    events = FakeEvents()
    interaction, calls = make_interaction()
    run(ExportCommand(events, tmp_path / "missing.db", tmp_path).run(interaction))
    [followup] = calls.followups
    assert "ไม่สำเร็จ" in followup["text"] and followup["file"] is None
    assert events.names() == ["EXPORT_FAILED"]
    assert events.logged[0][1]["exc"] is not None


def test_attach_failure_tells_admin_where_file_is(db, tmp_path):
    events = FakeEvents()
    error = discord.HTTPException(SimpleNamespace(status=413, reason="Payload Too Large"), "too large")
    interaction, calls = make_interaction(followup_error=error)
    run(ExportCommand(events, db, tmp_path / "exports").run(interaction))
    [followup] = calls.followups
    assert "HTTP 413" in followup["text"] and "exports" in followup["text"]
    assert events.names() == ["EXPORT_FAILED"]

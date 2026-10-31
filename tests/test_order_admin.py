"""/edit_order และ /delete_order: ฐานข้อมูล การแก้ไข การลบ และผลต่อ Excel"""

import asyncio
from dataclasses import replace
from datetime import date, datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import discord
import pytest

import order_admin
import orders
from bot_logging import Event
from database import (
    DatabaseError,
    OrderRecord,
    delete_order,
    fetch_all_orders,
    fetch_order,
    init_db,
    insert_order,
    update_order,
)
from exporter import build_workbook
from order_utils import OrderInput
from orders import OTHER_PRODUCT, OrderModal, ReviewView, build_preview, describe_changes, draft_from_order, save_edit

TZ = ZoneInfo("Asia/Bangkok")
NOW = datetime(2026, 10, 23, 14, 30, tzinfo=TZ)
CUSTOMER = 123456789012345678
ADMIN = 987654321098765432
EDITOR = 111111111111111111
MESSAGE_ID = 1563000000000000001


def run(coro):
    return asyncio.run(coro)


class FakeEvents:
    def __init__(self):
        self.logged = []

    async def log(self, event, **kwargs):
        self.logged.append((event, kwargs))
        return True

    def events(self):
        return [e for e, _ in self.logged]


NEW_MESSAGE_ID = 1563000000000000999


class FakePartialMessage:
    def __init__(self, channel, message_id):
        self.channel = channel
        self.id = message_id

    async def delete(self):
        if self.channel.fail_with:
            raise self.channel.fail_with
        self.channel.deleted.append(self.id)


class FakeChannel:
    def __init__(self, fail_with=None, send_fails_with=None):
        self.deleted = []
        self.sent = []
        self.fail_with = fail_with  # ใช้ตอนลบ
        self.send_fails_with = send_fails_with

    def get_partial_message(self, message_id):
        return FakePartialMessage(self, message_id)

    async def send(self, **kwargs):
        if self.send_fails_with:
            raise self.send_fails_with
        self.sent.append(kwargs)
        return SimpleNamespace(id=NEW_MESSAGE_ID, jump_url="https://discord.com/channels/1/2/999")


def http_error(cls, status):
    return cls(SimpleNamespace(status=status, reason="x"), "error")


def getter(channel):
    async def get():
        return channel
    return get


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "orders.db"
    init_db(path)
    return path


def add_order(db, product="Discord Nitro", message_id=MESSAGE_ID, **changes) -> dict:
    values = dict(
        product_name=product, package_days=30, remaining_days=10, expiry_date=date(2026, 11, 1), price=150,
        payment_method="PromptPay", customer_id=CUSTOMER, admin_id=ADMIN, created_at=NOW,
        announcement_message_id=message_id, purchase_date=date(2026, 10, 23),
    )
    values.update(changes)
    order_id = insert_order(db, OrderRecord(**values))
    return fetch_order(db, order_id)


def new_values(**changes) -> dict:
    values = dict(
        product_name="Netflix", package_days=60, remaining_days=20, expiry_date=date(2026, 11, 11), price=300,
        payment_method="TrueMoney Wallet", customer_id=CUSTOMER, purchase_date=date(2026, 10, 23),
        announcement_message_id=NEW_MESSAGE_ID,
    )
    values.update(changes)
    return values


def edit_draft(order: dict, **order_changes) -> orders.OrderDraft:
    """draft หลังแอดมินกรอกฟอร์มแก้ไขและเลือกวิธีชำระเงินแล้ว"""
    draft = draft_from_order(order, EDITOR)
    current = OrderInput(order["product_name"], order["package_days"], order["price"], order["customer_id"],
                         order["remaining_days"])
    draft.order = replace(current, **order_changes)
    draft.payment_method = order["payment_method"]
    return draft


# --- ฐานข้อมูล ---------------------------------------------------------------

def test_fetch_order_found_and_missing(db):
    order = add_order(db)
    assert order["product_name"] == "Discord Nitro"
    assert order["customer_id"] == CUSTOMER
    assert fetch_order(db, order["id"] + 1) is None


def test_fetch_order_without_database_file(tmp_path):
    with pytest.raises(DatabaseError):
        fetch_order(tmp_path / "none.db", 1)


def test_update_order_changes_only_editable_columns(db):
    order = add_order(db)
    update_order(db, order["id"], new_values())
    saved = fetch_order(db, order["id"])
    assert saved["product_name"] == "Netflix"
    assert saved["price"] == 300
    assert saved["expiry_date"] == "2026-11-11"
    assert saved["announcement_message_id"] == NEW_MESSAGE_ID
    # ไม่เปลี่ยน: วันที่สร้าง และผู้บันทึก
    assert saved["created_at"] == order["created_at"]
    assert saved["admin_id"] == ADMIN


def test_update_missing_order_raises(db):
    with pytest.raises(DatabaseError, match="ไม่พบ"):
        update_order(db, 99, new_values())


def test_update_with_invalid_value_keeps_old_row(db):
    order = add_order(db)
    with pytest.raises(DatabaseError):
        update_order(db, order["id"], new_values(package_days=0))
    assert fetch_order(db, order["id"]) == order


def test_update_requires_every_editable_column(db):
    order = add_order(db)
    values = new_values()
    del values["price"]
    with pytest.raises(ValueError):
        update_order(db, order["id"], values)


def test_delete_order_removes_only_that_row(db):
    first = add_order(db)
    second = add_order(db, message_id=MESSAGE_ID + 1)
    delete_order(db, first["id"])
    assert [o["id"] for o in fetch_all_orders(db)] == [second["id"]]


def test_delete_missing_order_raises(db):
    with pytest.raises(DatabaseError, match="ไม่พบ"):
        delete_order(db, 99)


# --- ฟอร์มแก้ไข --------------------------------------------------------------

def test_draft_from_catalog_order_selects_product():
    draft = draft_from_order({"id": 5, "product_name": "Discord Nitro", "package_days": 30, "price": 150,
                              "customer_id": CUSTOMER, "remaining_days": 10, "purchase_date": "2026-10-01"},
                             EDITOR)
    assert draft.form["product_choice"] == "Discord Nitro"
    assert draft.form["custom_name"] == ""
    assert draft.form["price"] == "150"
    assert draft.purchase_date == date(2026, 10, 1)
    assert draft.admin_id == EDITOR


def test_draft_from_temporary_order_uses_other_product(db):
    draft = draft_from_order(add_order(db, product="สินค้าพิเศษ"), EDITOR)
    assert draft.form["product_choice"] == OTHER_PRODUCT
    assert draft.form["custom_name"] == "สินค้าพิเศษ"


def test_edit_modal_title_and_prefilled_product(db):
    order = add_order(db)

    async def build():
        return OrderModal(SimpleNamespace(), draft_from_order(order, EDITOR))

    modal = run(build())
    assert modal.title == f"แก้ไขคำสั่งซื้อ #{order['id']}"
    assert [o.value for o in modal.product.options if o.default] == ["Discord Nitro"]
    assert modal.price.default == "150"


def test_edit_review_buttons_for_catalog_product(db):
    async def build():
        return ReviewView(SimpleNamespace(), edit_draft(add_order(db)))

    labels = [item.label for item in run(build()).children]
    assert "บันทึกและส่งประกาศใหม่" in labels
    assert "📅 วันที่ซื้อ" in labels
    assert "เพิ่มรูป" not in labels


def test_edit_review_of_temporary_product_has_image_button(db):
    async def build():
        return ReviewView(SimpleNamespace(), edit_draft(add_order(db, product="สินค้าพิเศษ")))

    assert "เพิ่มรูป" in [item.label for item in run(build()).children]


def test_describe_changes_lists_only_changed_fields(db):
    order = add_order(db)
    changes = describe_changes(order, new_values(product_name="Discord Nitro", package_days=30, remaining_days=10,
                                                 expiry_date=date(2026, 11, 1), payment_method="PromptPay"))
    assert changes == ["ราคา: 150 บาท → 300 บาท"]


def test_edit_preview_shows_order_number_and_changes(db):
    order = add_order(db)
    embed = build_preview(edit_draft(order, price=200), NOW)
    assert embed.title == f"✏️ แก้ไขคำสั่งซื้อ #{order['id']} (ยังไม่ได้บันทึก)"
    changes = {f.name: f.value for f in embed.fields}["🔁 สิ่งที่เปลี่ยน"]
    assert changes == "ราคา: 150 บาท → 200 บาท"
    assert "ส่งประกาศใหม่ และลบประกาศเดิม" in embed.footer.text


# --- บันทึกการแก้ไข ----------------------------------------------------------

def test_save_edit_sends_new_announcement_updates_db_and_deletes_old(db):
    order = add_order(db)
    channel = FakeChannel()
    events = FakeEvents()
    text = run(save_edit(edit_draft(order, price=200, remaining_days=20), getter(channel), db, events, now=NOW))

    saved = fetch_order(db, order["id"])
    assert saved["price"] == 200
    assert saved["remaining_days"] == 20
    # วันหมดอายุคำนวณใหม่จากวันที่ซื้อเดิม 23/10/2026 + 20 - 1
    assert saved["expiry_date"] == "2026-11-11"
    assert saved["announcement_message_id"] == NEW_MESSAGE_ID
    assert len(channel.sent) == 1
    assert channel.deleted == [MESSAGE_ID]

    assert text.startswith(f"✅ แก้ไขคำสั่งซื้อ #{order['id']} สำเร็จ")
    assert "ราคา: 150 บาท → 200 บาท" in text
    assert "ประกาศใหม่: https://discord.com/channels/1/2/999" in text
    assert "ลบข้อความประกาศเดิมแล้ว" in text
    [(event, kwargs)] = events.logged
    assert event == Event.ORDER_UPDATED
    assert kwargs["admin_id"] == EDITOR
    assert kwargs["message_id"] == NEW_MESSAGE_ID
    assert f"ประกาศเดิม={MESSAGE_ID}" in kwargs["details"]


def test_new_announcement_looks_like_normal_one_with_original_admin(db):
    order = add_order(db)
    channel = FakeChannel()
    run(save_edit(edit_draft(order, price=200), getter(channel), db, FakeEvents(), now=NOW))
    embed = channel.sent[0]["embed"]
    fields = {f.name: f.value for f in embed.fields}
    assert embed.title == "🛒 คำสั่งซื้อใหม่"
    assert fields["💰 ราคา"] == "```200 บาท```"
    assert fields["🛡️ ผู้บันทึก"] == f"<@{ADMIN}>"
    # ซื้อวันนี้ ไม่แสดงวันที่ซื้อ (เหมือน /order ปกติ)
    assert "📅 วันที่ซื้อ" not in fields
    assert channel.sent[0]["allowed_mentions"].users is False


def test_new_announcement_shows_purchase_date_when_not_today(db):
    order = add_order(db)
    draft = edit_draft(order)
    draft.purchase_date = date(2026, 10, 1)
    channel = FakeChannel()
    run(save_edit(draft, getter(channel), db, FakeEvents(), now=NOW))
    fields = {f.name: f.value for f in channel.sent[0]["embed"].fields}
    assert fields["📅 วันที่ซื้อ"] == "```01/10/2026```"
    saved = fetch_order(db, order["id"])
    assert saved["purchase_date"] == "2026-10-01"
    assert saved["expiry_date"] == "2026-10-10"


def test_new_announcement_of_temporary_product_uses_given_image(db):
    order = add_order(db, product="สินค้าพิเศษ")
    draft = edit_draft(order)
    draft.temp_image_url = "https://example.com/new.png"
    channel = FakeChannel()
    text = run(save_edit(draft, getter(channel), db, FakeEvents(), now=NOW))
    assert channel.sent[0]["embed"].image.url == "https://example.com/new.png"
    assert "รูปสินค้า" in text


def test_save_edit_without_changes_sends_and_writes_nothing(db):
    order = add_order(db)
    channel = FakeChannel()
    events = FakeEvents()
    text = run(save_edit(edit_draft(order), getter(channel), db, events, now=NOW))
    assert text.startswith("ℹ️ ไม่มีข้อมูลเปลี่ยนแปลง")
    assert channel.sent == [] and channel.deleted == []
    assert events.logged == []
    assert fetch_order(db, order["id"]) == order


def test_announce_failure_changes_nothing(db):
    order = add_order(db)
    channel = FakeChannel(send_fails_with=http_error(discord.Forbidden, 403))
    events = FakeEvents()
    text = run(save_edit(edit_draft(order, price=200), getter(channel), db, events, now=NOW))
    assert text.startswith("❌ ส่งประกาศใหม่ไม่สำเร็จ")
    assert fetch_order(db, order["id"]) == order
    assert channel.deleted == []
    assert events.events() == [Event.PERMISSION_ERROR, Event.ANNOUNCE_FAILED]


def test_db_failure_removes_new_announcement_and_keeps_old(db):
    order = add_order(db)
    delete_order(db, order["id"])  # ทำให้แก้ไม่ได้เพราะไม่พบแถว
    channel = FakeChannel()
    events = FakeEvents()
    text = run(save_edit(edit_draft(order, price=200), getter(channel), db, events, now=NOW))
    assert text.startswith("❌ บันทึกการแก้ไข")
    assert "ลบข้อความประกาศใหม่แล้ว" in text
    assert channel.deleted == [NEW_MESSAGE_ID]  # ลบเฉพาะประกาศใหม่ ประกาศเดิมยังอยู่
    assert events.events() == [Event.DB_FAILED]


def test_old_announcement_delete_failure_gives_link(db):
    order = add_order(db)
    channel = FakeChannel(fail_with=http_error(discord.Forbidden, 403))
    text = run(save_edit(edit_draft(order, price=200), getter(channel), db, FakeEvents(), now=NOW))
    assert text.startswith("✅")
    assert fetch_order(db, order["id"])["announcement_message_id"] == NEW_MESSAGE_ID
    assert f"กรุณาลบเอง: {orders.announcement_url(MESSAGE_ID)}" in text


def test_edit_is_reflected_in_next_excel_export(db):
    order = add_order(db)
    run(save_edit(edit_draft(order, price=999), getter(FakeChannel()), db, FakeEvents(), now=NOW))
    ws = build_workbook(fetch_all_orders(db)).active
    headers = [c.value for c in ws[1]]
    assert ws.cell(row=2, column=headers.index("ราคา (บาท)") + 1).value == 999
    assert ws.cell(row=2, column=headers.index("Message ID ประกาศ") + 1).value == str(NEW_MESSAGE_ID)


# --- ลบ ---------------------------------------------------------------------

def test_delete_removes_row_and_announcement_and_logs_old_data(db):
    order = add_order(db)
    channel = FakeChannel()
    events = FakeEvents()
    text = run(order_admin.delete_saved_order(order, getter(channel), db, events, EDITOR))

    assert fetch_order(db, order["id"]) is None
    assert channel.deleted == [MESSAGE_ID]
    assert text == f"✅ ลบคำสั่งซื้อ #{order['id']} ออกจากฐานข้อมูลแล้ว\nลบข้อความประกาศแล้ว"
    [(event, kwargs)] = events.logged
    assert event == Event.ORDER_DELETED
    assert kwargs["admin_id"] == EDITOR
    assert kwargs["message_id"] == MESSAGE_ID
    # หลักฐาน: ข้อมูลเดิมครบทุกช่อง
    for part in ("สินค้า=Discord Nitro", "ราคา=150 บาท", f"ลูกค้า={CUSTOMER}", f"ผู้บันทึก={ADMIN}"):
        assert part in kwargs["details"]


def test_delete_when_announcement_already_gone_still_succeeds(db):
    order = add_order(db)
    channel = FakeChannel(fail_with=http_error(discord.NotFound, 404))
    text = run(order_admin.delete_saved_order(order, getter(channel), db, FakeEvents(), EDITOR))
    assert fetch_order(db, order["id"]) is None
    assert "ไม่พบข้อความประกาศ" in text


def test_delete_without_permission_gives_link_to_delete_manually(db):
    order = add_order(db)
    channel = FakeChannel(fail_with=http_error(discord.Forbidden, 403))
    events = FakeEvents()
    text = run(order_admin.delete_saved_order(order, getter(channel), db, events, EDITOR))
    assert fetch_order(db, order["id"]) is None
    assert "⚠️ ลบข้อความประกาศไม่สำเร็จ" in text
    assert order_admin.announcement_url(MESSAGE_ID) in text
    assert events.events() == [Event.ORDER_DELETED, Event.PERMISSION_ERROR]


def test_delete_database_failure_keeps_announcement(db):
    order = add_order(db)
    delete_order(db, order["id"])  # ทำให้ลบรอบสองไม่พบแถว
    channel = FakeChannel()
    events = FakeEvents()
    text = run(order_admin.delete_saved_order(order, getter(channel), db, events, EDITOR))
    assert text.startswith("❌")
    assert channel.deleted == []
    assert events.events() == [Event.DB_FAILED]


def test_deleted_order_is_gone_from_next_excel_export(db):
    first = add_order(db)
    add_order(db, message_id=MESSAGE_ID + 1)
    run(order_admin.delete_saved_order(first, getter(FakeChannel()), db, FakeEvents(), EDITOR))
    ws = build_workbook(fetch_all_orders(db)).active
    assert ws.max_row == 2  # หัวตาราง + 1 รายการ


def test_delete_confirm_embed_shows_order_and_warning(db):
    order = add_order(db)
    embed = order_admin.build_delete_confirm(order)
    assert embed.title == f"🗑️ ลบคำสั่งซื้อ #{order['id']} ?"
    assert "Discord Nitro" in embed.description
    assert "กู้คืนไม่ได้" in embed.footer.text

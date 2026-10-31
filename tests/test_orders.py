"""ระยะ 5: ระบบคำสั่งซื้อ (ส่วนที่ทดสอบได้โดยไม่ต้องต่อ Discord จริง)"""

import asyncio
from dataclasses import replace
from datetime import date, datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import discord
import pytest

import config
import orders
from bot_logging import Event
from database import fetch_all_orders, init_db
from order_utils import OrderInput
from orders import (
    OrderDraft,
    PaymentView,
    ReviewView,
    build_announcement,
    build_preview,
    describe_send_error,
    has_admin_role,
    result_message,
    submit_order,
)

TZ = ZoneInfo("Asia/Bangkok")
NOW = datetime(2026, 10, 23, 14, 30, tzinfo=TZ)
CUSTOMER = 123456789012345678
ADMIN = 987654321098765432
MESSAGE_ID = 1563000000000000001


def make_draft(product="Discord Nitro", temp_image=None, **order_changes):
    order = OrderInput(product, 30, 150, CUSTOMER, 10)
    draft = OrderDraft(admin_id=ADMIN, order=replace(order, **order_changes), payment_method="PromptPay")
    draft.temp_image_url = temp_image
    return draft


class FakeEvents:
    def __init__(self):
        self.logged = []

    async def log(self, event, **kwargs):
        self.logged.append((event, kwargs))
        return True

    def names(self):
        return [e.name for e, _ in self.logged]


class FakeMessage:
    id = MESSAGE_ID
    jump_url = "https://discord.com/channels/1/2/3"


class FakeChannel:
    def __init__(self, fail_with=None):
        self.sent = []
        self.fail_with = fail_with

    async def send(self, **kwargs):
        if self.fail_with:
            raise self.fail_with
        self.sent.append(kwargs)
        return FakeMessage()


def http_error(cls, status):
    return cls(SimpleNamespace(status=status, reason="x"), "error")


def run(coro):
    return asyncio.run(coro)


def getter(channel):
    async def get():
        return channel
    return get


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "orders.db"
    init_db(path)
    return path


# --- สิทธิ์ ------------------------------------------------------------------

def test_admin_role_allowed():
    user = SimpleNamespace(roles=[SimpleNamespace(id=1), SimpleNamespace(id=config.ADMIN_ROLE_ID)])
    assert has_admin_role(user)


def test_without_admin_role_denied():
    assert not has_admin_role(SimpleNamespace(roles=[SimpleNamespace(id=1)]))


def test_user_outside_guild_denied():
    # discord.User (ไม่ใช่ Member) ไม่มี roles
    assert not has_admin_role(SimpleNamespace())


# --- สินค้าและรูป ------------------------------------------------------------

def test_catalog_product_uses_catalog_name_and_image():
    draft = make_draft(product="  discord nitro ")
    assert not draft.is_temporary
    assert draft.product_name == "Discord Nitro"
    assert draft.image_url == "https://i.ibb.co/CKyv4TRc/Nitro.png"


def test_catalog_image_wins_over_temp_url():
    draft = make_draft(temp_image="https://example.com/other.png")
    assert draft.image_url == "https://i.ibb.co/CKyv4TRc/Nitro.png"


def test_temporary_product_without_url_uses_default_image():
    draft = make_draft(product="สินค้าใหม่")
    assert draft.is_temporary
    assert draft.product_name == "สินค้าใหม่"
    assert draft.image_url == config.DEFAULT_IMAGE_URL


def test_temporary_product_with_url_uses_it():
    assert make_draft(product="สินค้าใหม่", temp_image="https://x.com/a.png").image_url == "https://x.com/a.png"


# --- ประกาศ ------------------------------------------------------------------

def fields(embed):
    return {f.name: f.value for f in embed.fields}


def test_announcement_contains_required_fields():
    _, embed, _ = build_announcement(make_draft(), date(2026, 11, 1), NOW)
    f = fields(embed)
    assert f["📦 แพ็กเกจ"] == "```30 วัน```"
    assert f["💰 ราคา"] == "```150 บาท```"
    assert f["💳 ชำระผ่าน"] == "```PromptPay```"
    assert f["⏳ หมดอายุ"] == "```01/11/2026```"
    # Mention ไม่ใส่กล่องโค้ด เพื่อให้แสดงเป็นชื่อ
    assert f["👤 ลูกค้า"] == f"<@{CUSTOMER}>"
    assert f["🛡️ ผู้บันทึก"] == f"<@{ADMIN}>"
    assert embed.footer.text == "ส่งเมื่อ 23/10/2026 14:30 น."
    assert embed.title == "🛒 คำสั่งซื้อใหม่"
    assert embed.color.value == 0x9B84EE


def test_product_name_is_large_heading():
    _, embed, _ = build_announcement(make_draft(), date(2026, 11, 1), NOW)
    assert embed.description == "# Discord Nitro"
    assert "สินค้า" not in fields(embed)


def test_product_name_markdown_is_escaped():
    _, embed, _ = build_announcement(make_draft(product="**ตัวหนา**"), date(2026, 11, 1), NOW)
    assert embed.description == r"# \*\*ตัวหนา\*\*"


def test_backticks_cannot_break_code_block():
    assert orders.code_block("a```b") == "```aˋˋˋb```"


def test_announcement_does_not_show_remaining_days():
    _, embed, _ = build_announcement(make_draft(), date(2026, 11, 1), NOW)
    assert not any("คงเหลือ" in name for name in fields(embed))


def test_announcement_has_no_tag_above_embed_and_pings_nobody():
    content, _, allowed = build_announcement(make_draft(), date(2026, 11, 1), NOW)
    assert content is None
    assert allowed.everyone is False and allowed.users is False and allowed.roles is False


def test_preview_shows_remaining_days_and_temp_note():
    embed = build_preview(make_draft(product="สินค้าใหม่"), NOW)
    f = fields(embed)
    assert "วันคงเหลือ: **10 วัน**" in f["🔒 สำหรับแอดมิน (ไม่แสดงในประกาศ)"]
    assert f["⏳ หมดอายุ"] == "```01/11/2026```"
    assert "สินค้าชั่วคราว" in embed.footer.text
    assert "ยังไม่ได้ส่ง" in embed.title


# --- ส่งประกาศแล้วบันทึก -----------------------------------------------------

def test_success_announces_then_saves(db):
    channel, events = FakeChannel(), FakeEvents()
    result = run(submit_order(make_draft(), getter(channel), db, events, now=NOW))

    assert result.status == "success" and result.message_id == MESSAGE_ID
    assert len(channel.sent) == 1
    [row] = fetch_all_orders(db)
    assert row["announcement_message_id"] == MESSAGE_ID
    assert row["id"] == result.order_id
    assert (row["package_days"], row["remaining_days"]) == (30, 10)
    assert row["expiry_date"] == "2026-11-01"
    assert row["payment_method"] == "PromptPay"
    assert (row["customer_id"], row["admin_id"]) == (CUSTOMER, ADMIN)
    assert events.names() == ["ORDER_CONFIRMED", "ANNOUNCE_OK", "DB_OK"]


def test_announcement_is_sent_before_db_write(db, monkeypatch):
    order_of_calls = []
    channel = FakeChannel()
    original_send = channel.send

    async def tracking_send(**kwargs):
        order_of_calls.append("announce")
        return await original_send(**kwargs)

    def tracking_insert(path, record):
        order_of_calls.append("db")
        return 1

    channel.send = tracking_send
    monkeypatch.setattr(orders, "insert_order", tracking_insert)
    run(submit_order(make_draft(), getter(channel), db, FakeEvents(), now=NOW))
    assert order_of_calls == ["announce", "db"]


def test_expiry_uses_confirmation_time(db):
    channel = FakeChannel()
    late = datetime(2026, 10, 24, 0, 5, tzinfo=TZ)  # ยืนยันหลังเที่ยงคืน
    run(submit_order(make_draft(), getter(channel), db, FakeEvents(), now=late))
    assert fields(channel.sent[0]["embed"])["⏳ หมดอายุ"] == "```02/11/2026```"


@pytest.mark.parametrize("error, expected", [
    (http_error(discord.Forbidden, 403), "ไม่มีสิทธิ์"),
    (http_error(discord.NotFound, 404), "ไม่พบช่องประกาศ"),
    (http_error(discord.HTTPException, 500), "HTTP 500"),
    (RuntimeError("boom"), "ไม่คาดคิด"),
])
def test_announce_failure_is_not_saved(db, error, expected):
    events = FakeEvents()
    result = run(submit_order(make_draft(), getter(FakeChannel(fail_with=error)), db, events, now=NOW))
    assert result.status == "announce_failed"
    assert expected in result.reason
    assert fetch_all_orders(db) == []
    assert "ANNOUNCE_FAILED" in events.names()
    assert "ANNOUNCE_OK" not in events.names() and "DB_OK" not in events.names()


def test_forbidden_also_logs_permission_error(db):
    events = FakeEvents()
    run(submit_order(make_draft(), getter(FakeChannel(fail_with=http_error(discord.Forbidden, 403))),
                     db, events, now=NOW))
    assert "PERMISSION_ERROR" in events.names()


def test_channel_lookup_failure_is_announce_failure(db):
    async def broken_getter():
        raise http_error(discord.NotFound, 404)

    result = run(submit_order(make_draft(), broken_getter, db, FakeEvents(), now=NOW))
    assert result.status == "announce_failed"
    assert fetch_all_orders(db) == []


def test_db_failure_after_announce_does_not_resend(tmp_path):
    # ไม่เรียก init_db: ไม่มีตาราง → บันทึกล้มเหลว
    broken_db = tmp_path / "no_table.db"
    channel, events = FakeChannel(), FakeEvents()
    result = run(submit_order(make_draft(), getter(channel), broken_db, events, now=NOW))

    assert result.status == "db_failed"
    assert result.message_id == MESSAGE_ID
    assert len(channel.sent) == 1  # ส่งประกาศครั้งเดียว ไม่ส่งซ้ำ
    assert events.names() == ["ORDER_CONFIRMED", "ANNOUNCE_OK", "DB_FAILED"]

    _, kwargs = events.logged[-1]
    assert kwargs["message_id"] == MESSAGE_ID
    assert kwargs["admin_id"] == ADMIN
    assert kwargs["exc"] is not None
    # รายละเอียดคำสั่งซื้อครบใน Log เพื่อกระทบยอดด้วยตนเอง
    for expected in ("Discord Nitro", "แพ็กเกจ=30", "คงเหลือ=10", "ราคา=150", "PromptPay", str(CUSTOMER)):
        assert expected in kwargs["details"]


def test_unexpected_db_exception_is_db_failure(db, monkeypatch):
    def explode(path, record):
        raise MemoryError("x")

    monkeypatch.setattr(orders, "insert_order", explode)
    channel = FakeChannel()
    result = run(submit_order(make_draft(), getter(channel), db, FakeEvents(), now=NOW))
    assert result.status == "db_failed" and len(channel.sent) == 1


# --- ข้อความแจ้งแอดมิน --------------------------------------------------------

def test_result_messages():
    ok = result_message(orders.SubmitResult("success", message_id=1, jump_url="URL", order_id=7))
    assert "สำเร็จ" in ok and "#7" in ok and "URL" in ok

    fail = result_message(orders.SubmitResult("announce_failed", reason="ไม่มีสิทธิ์"))
    assert "ไม่สำเร็จ" in fail and "ยังไม่ถูกบันทึก" in fail and "สำเร็จ" not in fail.replace("ไม่สำเร็จ", "")

    db_fail = result_message(orders.SubmitResult("db_failed", reason="locked", message_id=MESSAGE_ID, jump_url="URL"))
    assert str(MESSAGE_ID) in db_fail and "ไม่ส่งประกาศซ้ำ" in db_fail and "locked" in db_fail


def test_describe_send_error_unknown():
    assert "ValueError" in describe_send_error(ValueError())


# --- UI ----------------------------------------------------------------------

def view_labels(view):
    return [getattr(item, "label", None) for item in view.children]


def test_review_buttons_for_catalog_product():
    async def build():
        return ReviewView(SimpleNamespace(), make_draft())
    assert view_labels(run(build())) == ["ยืนยัน", "แก้ไข", "📅 ซื้อย้อนหลัง", "ยกเลิก"]


def test_review_buttons_for_temporary_product_include_add_image():
    async def build():
        return ReviewView(SimpleNamespace(), make_draft(product="สินค้าใหม่"))
    assert view_labels(run(build())) == ["ยืนยัน", "แก้ไข", "เพิ่มรูป", "📅 ซื้อย้อนหลัง", "ยกเลิก"]


def test_payment_dropdown_has_only_configured_methods():
    async def build():
        return PaymentView(SimpleNamespace(), make_draft())
    view = run(build())
    assert [o.label for o in view.select.options] == list(config.PAYMENT_METHODS)


def test_payment_dropdown_never_preselects_when_editing():
    # Discord ไม่ส่ง interaction เมื่อเลือกตัวเลือก default ซ้ำ ทำให้ /edit_order ค้าง
    draft = make_draft()
    draft.edit_of = {"payment_method": "PromptPay"}

    async def build():
        return PaymentView(SimpleNamespace(), draft)
    view = run(build())
    assert not any(o.default for o in view.select.options)
    assert "PromptPay" in view.select.placeholder
    assert len(view.select.placeholder) <= 150


def test_views_use_configured_timeout():
    async def build():
        return ReviewView(SimpleNamespace(), make_draft())
    assert run(build()).timeout == config.VIEW_TIMEOUT_SECONDS == 300


def test_only_owner_can_press_buttons():
    sent = []

    async def check(user_id, closed=False):
        draft = make_draft()
        draft.closed = closed
        view = ReviewView(SimpleNamespace(), draft)

        async def send_message(text, ephemeral):
            sent.append(text)

        interaction = SimpleNamespace(user=SimpleNamespace(id=user_id),
                                      response=SimpleNamespace(send_message=send_message))
        return await view.interaction_check(interaction)

    assert run(check(ADMIN)) is True
    assert run(check(111)) is False
    assert run(check(ADMIN, closed=True)) is False
    assert len(sent) == 2


def test_timeout_logs_and_closes_once():
    events = FakeEvents()
    edits = []

    async def edit_original_response(**kwargs):
        edits.append(kwargs)

    flow = orders.OrderFlow(client=None, events=events)
    draft = make_draft()
    draft.message_interaction = SimpleNamespace(edit_original_response=edit_original_response)

    run(flow.close_on_timeout(draft))
    run(flow.close_on_timeout(draft))
    assert draft.closed
    assert events.names() == ["ORDER_TIMEOUT"]
    assert len(edits) == 1 and "หมดเวลา" in edits[0]["content"] and edits[0]["view"] is None


def test_timeout_after_confirm_does_nothing():
    events = FakeEvents()
    draft = make_draft()
    draft.closed = True
    run(orders.OrderFlow(client=None, events=events).close_on_timeout(draft))
    assert events.logged == []


def test_modal_text_within_discord_limits():
    # Discord ปฏิเสธ Modal ถ้า title/label เกิน 45 หรือ placeholder/description เกิน 100 ตัวอักษร
    async def build():
        draft = make_draft(product="สินค้าใหม่")
        return [orders.OrderModal(SimpleNamespace(), draft),
                orders.ImageModal(SimpleNamespace(), draft, previous_view=None),
                orders.ProductNameModal(SimpleNamespace(), draft, previous_view=None)]

    for modal in run(build()):
        assert len(modal.title) <= 45
        assert len(modal.children) <= 5
        for label in modal.children:
            assert isinstance(label, discord.ui.Label)
            assert len(label.text) <= 45, label.text
            assert label.description is None or len(label.description) <= 100
            component = label.component
            assert component.placeholder is None or len(component.placeholder) <= 100


def product_select(modal):
    return modal.children[0].component


def test_order_modal_first_field_is_product_dropdown():
    async def build():
        return orders.OrderModal(SimpleNamespace(), OrderDraft(admin_id=ADMIN))

    modal = run(build())
    assert modal.children[0].text == "สินค้า"
    select = product_select(modal)
    assert isinstance(select, discord.ui.Select)
    assert [o.value for o in select.options] == [*orders.PRODUCTS, orders.OTHER_PRODUCT]
    assert select.min_values == 1 and select.max_values == 1
    assert [label.text for label in modal.children[1:]] == [
        "ระยะเวลาแพ็กเกจที่ซื้อ (วัน)", "ราคา (บาท)", "Discord User ID ของลูกค้า", "จำนวนวันคงเหลือของสินค้า",
    ]


def test_dropdown_limited_to_24_catalog_items(monkeypatch):
    monkeypatch.setattr(orders, "PRODUCTS", {f"สินค้า {i}": "https://x/a.png" for i in range(30)})

    async def build():
        return orders.OrderModal(SimpleNamespace(), OrderDraft(admin_id=ADMIN))

    options = product_select(run(build())).options
    assert len(options) == 25
    assert options[-1].value == orders.OTHER_PRODUCT


def test_edit_modal_is_prefilled_with_previous_values():
    async def build():
        draft = make_draft()
        draft.form.update({"product_choice": "Discord Nitro", "package_days": "30", "price": "150",
                           "customer_id": str(CUSTOMER), "remaining_days": "10"})
        return orders.OrderModal(SimpleNamespace(), draft)

    modal = run(build())
    assert [o.value for o in product_select(modal).options if o.default] == ["Discord Nitro"]
    assert [label.component.default for label in modal.children[1:]] == ["30", "150", str(CUSTOMER), "10"]


def test_edit_modal_preselects_other_product():
    async def build():
        draft = make_draft(product="สินค้าใหม่")
        draft.form.update({"product_choice": orders.OTHER_PRODUCT, "custom_name": "สินค้าใหม่"})
        return orders.OrderModal(SimpleNamespace(), draft)

    assert [o.value for o in product_select(run(build())).options if o.default] == [orders.OTHER_PRODUCT]


def test_new_modal_is_empty():
    async def build():
        return orders.OrderModal(SimpleNamespace(), OrderDraft(admin_id=ADMIN))

    modal = run(build())
    assert not any(o.default for o in product_select(modal).options)
    assert all(not label.component.default for label in modal.children[1:])


def test_modal_serializes_to_discord_payload():
    # ตรวจว่า discord.py แปลง Modal เป็น payload ได้โดยไม่ error
    async def build():
        draft = make_draft(product="สินค้าใหม่")
        return [orders.OrderModal(SimpleNamespace(), draft).to_dict(),
                orders.ImageModal(SimpleNamespace(), draft, previous_view=None).to_dict(),
                orders.ProductNameModal(SimpleNamespace(), draft, previous_view=None).to_dict()]

    order_payload, image_payload, name_payload = run(build())
    assert len(order_payload["components"]) == 5
    first = order_payload["components"][0]
    assert first["label"] == "สินค้า" and first["component"]["type"] == 3  # String Select
    assert len(image_payload["components"]) == 1
    assert len(name_payload["components"]) == 2


class FakeFlow:
    events = None

    def __init__(self):
        self.shown = []

    async def show(self, interaction, draft, *, content=None, embed=None, view=None):
        self.shown.append((content, view))

    async def show_payment(self, interaction, draft):
        self.shown.append(("payment", None))


def submit_order_modal(choice, texts, draft=None):
    """จำลองการกดส่งฟอร์ม (Label = 18, Select = 3, TextInput = 4) แล้วเรียก on_submit"""
    flow = FakeFlow()
    draft = draft or OrderDraft(admin_id=ADMIN)

    async def go():
        modal = orders.OrderModal(flow, draft)
        select = product_select(modal)
        components = [{"type": 18, "component": {"type": 3, "custom_id": select.custom_id, "values": [choice]}}]
        components += [
            {"type": 18, "component": {"type": 4, "custom_id": label.component.custom_id, "value": value}}
            for label, value in zip(modal.children[1:], texts)
        ]
        modal._refresh(SimpleNamespace(), components, {})

        async def defer(**kwargs):
            pass

        interaction = SimpleNamespace(
            message=None,
            response=SimpleNamespace(defer=defer),
            guild=SimpleNamespace(get_member=lambda user_id: SimpleNamespace()),
        )
        await modal.on_submit(interaction)

    run(go())
    return draft, flow.shown


VALID_TEXTS = ["30", "1,500", str(CUSTOMER), "10"]


def test_submit_catalog_product_goes_to_payment():
    draft, shown = submit_order_modal("Discord Nitro", VALID_TEXTS)
    assert shown == [("payment", None)]
    assert draft.order.product_name == "Discord Nitro"
    assert (draft.order.package_days, draft.order.price, draft.order.remaining_days) == (30, 1500, 10)
    assert not draft.is_temporary
    assert draft.form["product_choice"] == "Discord Nitro"


def test_submit_other_product_asks_for_name():
    _, shown = submit_order_modal(orders.OTHER_PRODUCT, VALID_TEXTS)
    [(content, view)] = shown
    assert "ชื่อสินค้า" in content
    assert isinstance(view, orders.ProductNameView)


def test_submit_invalid_fields_shows_errors_even_for_other_product():
    _, shown = submit_order_modal(orders.OTHER_PRODUCT, ["0", "abc", str(CUSTOMER), "10"])
    [(content, view)] = shown
    assert "ข้อมูลไม่ถูกต้อง" in content and isinstance(view, orders.RetryView)
    assert "ชื่อสินค้า" not in content  # ชื่อชั่วคราวต้องไม่ทำให้เกิด error


def submit_name_modal(name, url, draft):
    flow = FakeFlow()

    async def go():
        modal = orders.ProductNameModal(flow, draft, previous_view=SimpleNamespace(stop=lambda: None))
        modal.name._value = name
        modal.url._value = url
        await modal.on_submit(SimpleNamespace())

    run(go())
    return flow.shown


def test_product_name_modal_sets_name_and_image():
    draft, _ = submit_order_modal(orders.OTHER_PRODUCT, VALID_TEXTS)
    shown = submit_name_modal("  สินค้าใหม่  ", "https://i.ibb.co/x.png", draft)
    assert shown == [("payment", None)]
    assert draft.order.product_name == "สินค้าใหม่"
    assert draft.is_temporary
    assert draft.image_url == "https://i.ibb.co/x.png"
    assert draft.form["custom_name"] == "สินค้าใหม่"


def test_product_name_modal_without_image_uses_default():
    draft, _ = submit_order_modal(orders.OTHER_PRODUCT, VALID_TEXTS)
    submit_name_modal("สินค้าใหม่", "", draft)
    assert draft.image_url == config.DEFAULT_IMAGE_URL


def test_product_name_modal_invalid_url_asks_again():
    draft, _ = submit_order_modal(orders.OTHER_PRODUCT, VALID_TEXTS)
    [(content, view)] = submit_name_modal("สินค้าใหม่", "http://insecure", draft)
    assert "URL" in content and isinstance(view, orders.ProductNameView)


def test_typed_name_matching_catalog_uses_catalog():
    # พิมพ์ชื่อที่ตรงกับแค็ตตาล็อกในช่องสินค้าอื่น ก็ยังได้รูปจากแค็ตตาล็อก
    draft, _ = submit_order_modal(orders.OTHER_PRODUCT, VALID_TEXTS)
    submit_name_modal("discord nitro", "", draft)
    assert not draft.is_temporary
    assert draft.product_name == "Discord Nitro"


def test_catalog_over_limit_is_reported():
    from config_check import check_products
    problems = check_products({f"สินค้า {i}": "https://x/a.png" for i in range(25)})
    assert any("เกิน 24" in p for p in problems)
    assert check_products({f"สินค้า {i}": "https://x/a.png" for i in range(24)}) == []


# --- emoji ของสินค้า -----------------------------------------------------------

def test_heading_shows_emoji_before_and_after_name():
    _, embed, _ = build_announcement(make_draft(product="netflix"), date(2026, 11, 1), NOW)
    assert embed.description == "# <a:netflix:1080128433591427214> Netflix <:hot:1154052018105761845>"


def test_heading_without_emoji_is_plain_name():
    _, embed, _ = build_announcement(make_draft(), date(2026, 11, 1), NOW)
    assert embed.description == "# Discord Nitro"


def test_temporary_product_heading_has_no_emoji_and_is_escaped():
    _, embed, _ = build_announcement(make_draft(product="<a:x:1080128433591427214> ปลอม"), date(2026, 11, 1), NOW)
    # ชื่อที่พิมพ์เองต้องไม่ถูกแปลงเป็น emoji หรือ markdown
    assert embed.description == r"# <a:x:1080128433591427214\> ปลอม"


def test_dropdown_option_shows_product_emoji():
    async def build():
        return orders.OrderModal(SimpleNamespace(), OrderDraft(admin_id=ADMIN))

    options = {o.value: o for o in product_select(run(build())).options}
    assert options["Netflix"].label == "Netflix"
    assert str(options["Netflix"].emoji) == "<a:netflix:1080128433591427214>"
    assert options["Discord Nitro"].emoji is None


def test_saved_product_name_has_no_emoji(db):
    channel = FakeChannel()
    run(submit_order(make_draft(product="netflix"), getter(channel), db, FakeEvents(), now=NOW))
    [row] = fetch_all_orders(db)
    assert row["product_name"] == "Netflix"


def test_dropdown_payload_with_emoji_serializes():
    async def build():
        return orders.OrderModal(SimpleNamespace(), OrderDraft(admin_id=ADMIN)).to_dict()

    options = run(build())["components"][0]["component"]["options"]
    netflix = next(o for o in options if o["value"] == "Netflix")
    assert netflix["emoji"] == {"name": "netflix", "id": 1080128433591427214, "animated": True}


@pytest.mark.real_catalog
def test_real_catalog_dropdown_builds():
    # แค็ตตาล็อกจริงต้องสร้าง Dropdown ได้ไม่ error และไม่เกิน 25 ตัวเลือก
    async def build():
        return orders.OrderModal(SimpleNamespace(), OrderDraft(admin_id=ADMIN)).to_dict()

    options = run(build())["components"][0]["component"]["options"]
    assert len(options) <= 25
    assert all("<" not in o["label"] for o in options)

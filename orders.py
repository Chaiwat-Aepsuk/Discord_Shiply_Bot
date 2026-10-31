"""ขั้นตอนสร้าง ยืนยัน แก้ไข และยกเลิกคำสั่งซื้อ

ลำดับ: /order → Modal → Dropdown วิธีชำระเงิน → หน้าตรวจสอบ (ยืนยัน / แก้ไข / เพิ่มรูป / ยกเลิก)
เมื่อยืนยัน: ส่งประกาศ Discord ก่อน แล้วจึงบันทึก SQLite
ข้อความระหว่างทำรายการทั้งหมดเป็น ephemeral เห็นเฉพาะแอดมินที่ทำรายการ
"""

import asyncio
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from pathlib import Path

import discord
from discord import app_commands

import config
from bot_logging import Event, EventLogger
from database import DatabaseError, OrderRecord, insert_order, update_order
from order_utils import (
    OrderInput,
    calculate_expiry,
    expiry_status,
    format_date,
    format_datetime,
    format_price,
    now_bangkok,
    parse_purchase_date,
    validate_image_url,
    validate_order_form,
)
from products import PRODUCTS, Product, find_product, to_product

EMBED_COLOR = discord.Color(0x9B84EE)  # ม่วง Discord Nitro
TEXT_FIELDS = ("package_days", "price", "customer_id", "remaining_days")
# product_choice = ชื่อในแค็ตตาล็อกที่เลือกจาก Dropdown หรือ OTHER_PRODUCT
# custom_name = ชื่อที่พิมพ์เองเมื่อเลือก "สินค้าอื่น"
FORM_FIELDS = ("product_choice", "custom_name", *TEXT_FIELDS)
OTHER_PRODUCT = "__other__"
MAX_CATALOG_IN_DROPDOWN = 24  # Dropdown มีได้ 25 ตัวเลือก เหลือ 1 ช่องให้ "สินค้าอื่น"


# ---------------------------------------------------------------------------
# ข้อมูลคำสั่งซื้อระหว่างทำรายการ
# ---------------------------------------------------------------------------

@dataclass
class OrderDraft:
    admin_id: int
    form: dict[str, str] = field(default_factory=lambda: dict.fromkeys(FORM_FIELDS, ""))
    order: OrderInput | None = None
    payment_method: str | None = None
    temp_image_url: str | None = None
    purchase_date: date | None = None  # None = ซื้อวันเดียวกับที่ส่ง (ไม่ย้อนหลัง)
    closed: bool = False  # ยืนยัน ยกเลิก หรือหมดเวลาแล้ว
    # แถวเดิมจาก SQLite เมื่อแก้คำสั่งซื้อที่บันทึกแล้ว (/edit_order) None = สร้างใหม่ (/order)
    edit_of: dict | None = None
    # interaction ล่าสุดที่ใช้แก้ข้อความ ephemeral ของรายการนี้ได้ (ใช้ตอนหมดเวลา)
    message_interaction: discord.Interaction | None = None

    @property
    def catalog_match(self) -> Product | None:
        return find_product(self.order.product_name) if self.order else None

    @property
    def is_temporary(self) -> bool:
        return self.catalog_match is None

    @property
    def product_name(self) -> str:
        """ชื่อสินค้าตัวหนังสือล้วน (ไม่มี emoji) ใช้บันทึก SQLite/Excel/Log"""
        match = self.catalog_match
        return match.name if match else self.order.product_name

    @property
    def product_heading(self) -> str:
        """ชื่อสินค้าสำหรับหัวข้อประกาศ พร้อม emoji จากแค็ตตาล็อก"""
        match = self.catalog_match
        parts = [match.emoji if match else None, escape_markdown(self.product_name),
                 match.emoji_after if match else None]
        return " ".join(p for p in parts if p)

    @property
    def image_url(self) -> str:
        """รูปจากแค็ตตาล็อก → รูปที่ระบุสำหรับสินค้าชั่วคราว → รูปเริ่มต้นของร้าน"""
        match = self.catalog_match
        if match and match.image_url:
            return match.image_url
        return self.temp_image_url or config.DEFAULT_IMAGE_URL

    def expiry(self, today: date) -> date:
        """นับวันคงเหลือจากวันที่ซื้อย้อนหลังถ้ามี ไม่เช่นนั้นนับจากวันที่ส่ง"""
        return calculate_expiry(self.order.remaining_days, self.purchase_date or today)


def has_admin_role(user: discord.abc.User) -> bool:
    roles = getattr(user, "roles", None)
    return roles is not None and any(role.id == config.ADMIN_ROLE_ID for role in roles)


# ---------------------------------------------------------------------------
# ประกาศและหน้าตรวจสอบ
# ---------------------------------------------------------------------------

_MARKDOWN_CHARS = re.compile(r"([\\*_~`|>#\[\]()])")


def escape_markdown(text: str) -> str:
    # ไม่ใช้ discord.utils.escape_markdown เพราะเรียก re.sub แบบที่ Python 3.13+ เลิกใช้
    return _MARKDOWN_CHARS.sub(r"\\\1", text)


def code_block(text: str) -> str:
    """ครอบข้อความด้วยกล่องโค้ดให้มีพื้นหลังเข้ม แยกจากหัวข้อ"""
    return f"```{text.replace('`', 'ˋ')}```"


def build_announcement(draft: OrderDraft, expiry: date, sent_at: datetime):
    """คืน (content, embed, allowed_mentions) ของประกาศคำสั่งซื้อ

    ไม่มีข้อความแท็กด้านบน Embed ลูกค้าและแอดมินแสดงเป็น Mention ภายใน Embed (ไม่แจ้งเตือน)
    Mention ไม่ใส่กล่องโค้ด เพราะในกล่องโค้ดจะแสดงเป็น <@ID> แทนชื่อ
    """
    order = draft.order
    embed = discord.Embed(
        title="🛒 คำสั่งซื้อใหม่",
        description=f"# {draft.product_heading}",
        color=EMBED_COLOR,
    )
    # แถวที่ 1: ข้อมูลสินค้า
    embed.add_field(name="📦 แพ็กเกจ", value=code_block(f"{order.package_days:,} วัน"), inline=True)
    embed.add_field(name="💰 ราคา", value=code_block(format_price(order.price)), inline=True)
    embed.add_field(name="💳 ชำระผ่าน", value=code_block(draft.payment_method), inline=True)

    dates = []
    if draft.purchase_date is not None:
        dates.append(("📅 วันที่ซื้อ", code_block(format_date(draft.purchase_date))))
    dates.append(("⏳ หมดอายุ", code_block(format_date(expiry))))
    people = [("👤 ลูกค้า", f"<@{order.customer_id}>"), ("🛡️ ผู้บันทึก", f"<@{draft.admin_id}>")]

    # แถวที่ 2: วันที่ แถวที่ 3: ลูกค้าและผู้บันทึก
    _add_row(embed, dates)
    _add_row(embed, people)

    embed.set_image(url=draft.image_url)
    embed.set_footer(text=f"ส่งเมื่อ {format_datetime(sent_at)} น.")
    return None, embed, discord.AllowedMentions.none()


def _add_row(embed: discord.Embed, items: list[tuple[str, str]]) -> None:
    """เพิ่มฟิลด์ทีละแถว (แถวละ 3 ช่อง) เติมช่องว่างให้ครบแถว เพื่อให้แถวถัดไปขึ้นบรรทัดใหม่"""
    for name, value in items:
        embed.add_field(name=name, value=value, inline=True)
    for _ in range(-len(items) % 3):
        embed.add_field(name="​", value="​", inline=True)


def build_preview(draft: OrderDraft, now: datetime) -> discord.Embed:
    """Embed ตัวอย่างในหน้าตรวจสอบ แสดงข้อมูลเพิ่มที่แอดมินต้องตรวจแต่ไม่อยู่ในประกาศ"""
    today = now.date()
    expiry = draft.expiry(today)
    _, embed, _ = build_announcement(draft, expiry, now)
    embed.title = "📝 ตรวจสอบคำสั่งซื้อ (ยังไม่ได้ส่ง)"
    remaining_label = "วันคงเหลือ ณ วันที่ซื้อ" if draft.purchase_date else "วันคงเหลือ"
    admin_lines = [f"{remaining_label}: **{draft.order.remaining_days:,} วัน**"]
    if draft.purchase_date is not None:
        admin_lines.append(f"สถานะ ณ วันนี้: {expiry_status(expiry, today)}")
    embed.add_field(name="🔒 สำหรับแอดมิน (ไม่แสดงในประกาศ)", value="\n".join(admin_lines), inline=False)

    if draft.edit_of is not None:
        embed.title = f"✏️ แก้ไขคำสั่งซื้อ #{draft.edit_of['id']} (ยังไม่ได้บันทึก)"
        changes = describe_changes(draft.edit_of, edit_values(draft, today))
        embed.add_field(name="🔁 สิ่งที่เปลี่ยน", value="\n".join(changes) or "ยังไม่มีการเปลี่ยนแปลง", inline=False)
        notes = ["บันทึกแล้วจะส่งประกาศใหม่ และลบประกาศเดิม"]
        if draft.is_temporary:
            source = "รูปที่ระบุ" if draft.temp_image_url else "รูปเริ่มต้นของร้าน"
            notes.append(f"สินค้าชั่วคราว · ประกาศใหม่ใช้{source} · กด 'เพิ่มรูป' เพื่อเปลี่ยน")
        embed.set_footer(text="\n".join(notes))
        return embed

    notes = []
    if draft.is_temporary:
        source = "รูปที่ระบุ" if draft.temp_image_url else "รูปเริ่มต้นของร้าน"
        notes.append(f"สินค้าชั่วคราว (ไม่อยู่ในแค็ตตาล็อก) · ใช้{source} · กด 'เพิ่มรูป' เพื่อเปลี่ยน")
    else:
        notes.append("สินค้าในแค็ตตาล็อก · ใช้รูปจาก products.py")
    if draft.purchase_date is None:
        notes.append("ลูกค้าซื้อไว้ก่อนวันนี้? กด '📅 ซื้อย้อนหลัง'")
    embed.set_footer(text="\n".join(notes))
    return embed


# ---------------------------------------------------------------------------
# ส่งประกาศแล้วบันทึก SQLite
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class SubmitResult:
    status: str  # "success" | "announce_failed" | "db_failed"
    reason: str | None = None
    message_id: int | None = None
    jump_url: str | None = None
    order_id: int | None = None


def describe_send_error(e: BaseException) -> str:
    if isinstance(e, discord.Forbidden):
        return "บอทไม่มีสิทธิ์ส่งข้อความในช่องประกาศ (ต้องมี View Channel, Send Messages, Embed Links)"
    if isinstance(e, discord.NotFound):
        return "ไม่พบช่องประกาศ (ตรวจ ORDER_CHANNEL_ID ใน config.py)"
    if isinstance(e, discord.HTTPException):
        return f"Discord ตอบกลับข้อผิดพลาด (HTTP {e.status})"
    return f"ข้อผิดพลาดที่ไม่คาดคิด ({type(e).__name__})"


def _order_details(draft: OrderDraft, expiry: date, sent_at: datetime) -> str:
    o = draft.order
    return (
        f"สินค้า={draft.product_name}; แพ็กเกจ={o.package_days} วัน; คงเหลือ={o.remaining_days} วัน; "
        f"ซื้อ={format_date(draft.purchase_date or sent_at.date())}"
        f"{' (ย้อนหลัง)' if draft.purchase_date else ''}; "
        f"หมดอายุ={format_date(expiry)}; ราคา={o.price} บาท; ชำระ={draft.payment_method}; "
        f"ลูกค้า={o.customer_id}; ผู้บันทึก={draft.admin_id}; เวลา={format_datetime(sent_at)}"
    )


ChannelGetter = Callable[[], Awaitable[discord.abc.Messageable]]


async def submit_order(
    draft: OrderDraft,
    get_channel: ChannelGetter,
    db_path: Path,
    events: EventLogger,
    now: datetime | None = None,
) -> SubmitResult:
    """ส่งประกาศก่อน แล้วจึงบันทึก SQLite ไม่ส่งประกาศซ้ำไม่ว่ากรณีใด"""
    sent_at = now or now_bangkok()
    expiry = draft.expiry(sent_at.date())
    details = _order_details(draft, expiry, sent_at)
    await events.log(Event.ORDER_CONFIRMED, status="กำลังส่งประกาศ", admin_id=draft.admin_id, details=details)

    # 1. ส่งประกาศ
    try:
        channel = await get_channel()
        content, embed, allowed = build_announcement(draft, expiry, sent_at)
        message = await channel.send(content=content, embed=embed, allowed_mentions=allowed)
    except Exception as e:
        reason = describe_send_error(e)
        if isinstance(e, discord.Forbidden):
            await events.log(Event.PERMISSION_ERROR, status="ล้มเหลว", admin_id=draft.admin_id, details=reason, exc=e)
        await events.log(
            Event.ANNOUNCE_FAILED, status="ล้มเหลว ไม่ได้บันทึกคำสั่งซื้อ", admin_id=draft.admin_id,
            details=f"{reason} | {details}", exc=e,
        )
        return SubmitResult("announce_failed", reason=reason)

    await events.log(Event.ANNOUNCE_OK, status="สำเร็จ", admin_id=draft.admin_id, message_id=message.id)

    # 2. บันทึก SQLite
    record = OrderRecord(
        product_name=draft.product_name,
        package_days=draft.order.package_days,
        remaining_days=draft.order.remaining_days,
        expiry_date=expiry,
        price=draft.order.price,
        payment_method=draft.payment_method,
        customer_id=draft.order.customer_id,
        admin_id=draft.admin_id,
        created_at=sent_at,
        announcement_message_id=message.id,
        purchase_date=draft.purchase_date or sent_at.date(),
    )
    try:
        order_id = await asyncio.to_thread(insert_order, db_path, record)
    except Exception as e:
        reason = str(e) if isinstance(e, DatabaseError) else f"ข้อผิดพลาดที่ไม่คาดคิด ({type(e).__name__})"
        await events.log(
            Event.DB_FAILED,
            status="ประกาศสำเร็จแล้ว แต่บันทึก SQLite ไม่สำเร็จ ต้องกระทบยอดด้วยตนเอง (ไม่ส่งประกาศซ้ำ)",
            admin_id=draft.admin_id, message_id=message.id, details=f"{reason} | {details}", exc=e,
        )
        return SubmitResult("db_failed", reason=reason, message_id=message.id, jump_url=message.jump_url)

    await events.log(
        Event.DB_OK, status="สำเร็จ", admin_id=draft.admin_id, message_id=message.id, details=f"order_id={order_id}"
    )
    return SubmitResult("success", message_id=message.id, jump_url=message.jump_url, order_id=order_id)


def result_message(result: SubmitResult) -> str:
    if result.status == "success":
        return f"✅ บันทึกคำสั่งซื้อสำเร็จ (เลขที่ #{result.order_id})\nประกาศ: {result.jump_url}"
    if result.status == "announce_failed":
        return (
            f"❌ ส่งประกาศไม่สำเร็จ: {result.reason}\n"
            "คำสั่งซื้อนี้**ยังไม่ถูกบันทึก** แก้ปัญหาแล้วใช้ /order ใหม่"
        )
    return (
        "⚠️ **ส่งประกาศสำเร็จแล้ว แต่บันทึกฐานข้อมูลไม่สำเร็จ**\n"
        f"Message ID: `{result.message_id}`\n"
        f"ประกาศ: {result.jump_url}\n"
        f"สาเหตุ: {result.reason}\n"
        "ระบบจะไม่ส่งประกาศซ้ำ รายละเอียดถูกบันทึกใน Log แล้ว กรุณากระทบยอดด้วยตนเอง"
    )


# ---------------------------------------------------------------------------
# แก้คำสั่งซื้อที่บันทึกแล้ว (/edit_order): ส่งประกาศใหม่ แก้ SQLite แล้วลบประกาศเดิม
# ---------------------------------------------------------------------------

CHANGE_LABELS = {
    "product_name": "สินค้า",
    "package_days": "แพ็กเกจ",
    "remaining_days": "วันคงเหลือ",
    "purchase_date": "วันที่ซื้อ",
    "expiry_date": "วันหมดอายุ",
    "price": "ราคา",
    "payment_method": "ชำระผ่าน",
    "customer_id": "ลูกค้า (ID)",
}


def draft_from_order(order: dict, admin_id: int) -> OrderDraft:
    """สร้าง draft ที่กรอกข้อมูลของคำสั่งซื้อเดิมไว้แล้ว admin_id = แอดมินที่กำลังแก้"""
    in_dropdown = list(PRODUCTS)[:MAX_CATALOG_IN_DROPDOWN]
    match = find_product(order["product_name"])
    choice = match.name if match and match.name in in_dropdown else OTHER_PRODUCT
    form = {
        "product_choice": choice,
        "custom_name": "" if choice != OTHER_PRODUCT else order["product_name"],
        "package_days": str(order["package_days"]),
        "price": str(order["price"]),
        "customer_id": str(order["customer_id"]),
        "remaining_days": str(order["remaining_days"]),
    }
    return OrderDraft(admin_id=admin_id, form=form, purchase_date=date.fromisoformat(order["purchase_date"]),
                      edit_of=order)


def edit_values(draft: OrderDraft, today: date) -> dict:
    """ค่าใหม่ที่จะบันทึก ในรูปแบบที่ database.update_order รับ"""
    o = draft.order
    return {
        "product_name": draft.product_name,
        "package_days": o.package_days,
        "remaining_days": o.remaining_days,
        "purchase_date": draft.purchase_date or today,
        "expiry_date": draft.expiry(today),
        "price": o.price,
        "payment_method": draft.payment_method,
        "customer_id": o.customer_id,
    }


def _display(column: str, value) -> str:
    if column in ("purchase_date", "expiry_date"):
        return format_date(value if isinstance(value, date) else date.fromisoformat(value))
    if column == "price":
        return format_price(value)
    if column in ("package_days", "remaining_days"):
        return f"{value:,} วัน"
    return str(value)


def describe_changes(old: dict, new: dict) -> list[str]:
    """รายการ 'ชื่อ: ค่าเดิม → ค่าใหม่' เฉพาะช่องที่เปลี่ยน"""
    changes = []
    for column, label in CHANGE_LABELS.items():
        before, after = _display(column, old[column]), _display(column, new[column])
        if before != after:
            changes.append(f"{label}: {before} → {after}")
    return changes


def announcement_url(message_id: int) -> str:
    return f"https://discord.com/channels/{config.GUILD_ID}/{config.ORDER_CHANNEL_ID}/{message_id}"


async def delete_announcement(
    get_channel: ChannelGetter, message_id: int, events: EventLogger, admin_id: int, order_id: int,
    label: str = "ข้อความประกาศ",
) -> str:
    """ลบข้อความประกาศ คืนข้อความผลลัพธ์ (ลบไม่ได้ = บอกลิงก์ให้ลบเอง)

    บอทลบข้อความของตัวเองได้โดยไม่ต้องมีสิทธิ์ Manage Messages
    """
    try:
        channel = await get_channel()
        await channel.get_partial_message(message_id).delete()
        return f"ลบ{label}แล้ว"
    except discord.NotFound:
        return f"ไม่พบ{label} (อาจถูกลบไปก่อนแล้ว)"
    except Exception as e:
        if isinstance(e, discord.Forbidden):
            reason = "บอทไม่มีสิทธิ์ลบข้อความในช่องประกาศ"
        elif isinstance(e, discord.HTTPException):
            reason = f"Discord ตอบกลับข้อผิดพลาด (HTTP {e.status})"
        else:
            reason = f"ข้อผิดพลาดที่ไม่คาดคิด ({type(e).__name__})"
        event = Event.PERMISSION_ERROR if isinstance(e, discord.Forbidden) else Event.UNEXPECTED_ERROR
        await events.log(event, status="ลบประกาศไม่สำเร็จ", admin_id=admin_id, message_id=message_id,
                         details=f"order_id={order_id}; {reason}", exc=e)
        return f"⚠️ ลบ{label}ไม่สำเร็จ ({reason}) กรุณาลบเอง: {announcement_url(message_id)}"


async def save_edit(
    draft: OrderDraft,
    get_channel: ChannelGetter,
    db_path: Path,
    events: EventLogger,
    now: datetime | None = None,
) -> str:
    """ส่งประกาศใหม่ → บันทึก SQLite → ลบประกาศเดิม คืนข้อความที่จะแสดงให้แอดมิน

    ส่งประกาศไม่สำเร็จ หรือบันทึกไม่สำเร็จ (ลบประกาศใหม่ทิ้ง) = ข้อมูลและประกาศเดิมไม่เปลี่ยน
    """
    sent_at = now or now_bangkok()
    today = sent_at.date()
    old = draft.edit_of
    order_id, old_message_id = old["id"], old["announcement_message_id"]
    values = edit_values(draft, today)
    changes = describe_changes(old, values)
    if draft.temp_image_url:
        changes.append("รูปสินค้า: เปลี่ยนเป็นรูปที่ระบุ")
    if not changes:
        return f"ℹ️ ไม่มีข้อมูลเปลี่ยนแปลง คำสั่งซื้อ #{order_id} ยังเหมือนเดิม (ไม่ได้ส่งประกาศใหม่)"

    # 1. ส่งประกาศใหม่ หน้าตาเหมือนประกาศปกติ ผู้บันทึก = แอดมินเดิม
    # วันที่ซื้อแสดงเฉพาะเมื่อไม่ใช่วันนี้ (เหมือนการซื้อย้อนหลังใน /order)
    shown = replace(draft, admin_id=old["admin_id"],
                    purchase_date=None if values["purchase_date"] == today else values["purchase_date"])
    try:
        channel = await get_channel()
        content, embed, allowed = build_announcement(shown, values["expiry_date"], sent_at)
        message = await channel.send(content=content, embed=embed, allowed_mentions=allowed)
    except Exception as e:
        reason = describe_send_error(e)
        if isinstance(e, discord.Forbidden):
            await events.log(Event.PERMISSION_ERROR, status="ล้มเหลว", admin_id=draft.admin_id, details=reason, exc=e)
        await events.log(
            Event.ANNOUNCE_FAILED, status="แก้ไขคำสั่งซื้อไม่สำเร็จ ข้อมูลเดิมไม่เปลี่ยน", admin_id=draft.admin_id,
            details=f"order_id={order_id}; {reason}", exc=e,
        )
        return f"❌ ส่งประกาศใหม่ไม่สำเร็จ: {reason}\nคำสั่งซื้อ #{order_id} **ยังไม่ถูกแก้ไข** ข้อมูลและประกาศเดิมยังอยู่"

    # 2. บันทึก SQLite พร้อม Message ID ของประกาศใหม่
    try:
        await asyncio.to_thread(update_order, db_path, order_id, {**values, "announcement_message_id": message.id})
    except Exception as e:
        reason = str(e) if isinstance(e, DatabaseError) else f"ข้อผิดพลาดที่ไม่คาดคิด ({type(e).__name__})"
        await events.log(
            Event.DB_FAILED, status="แก้ไขคำสั่งซื้อไม่สำเร็จ กำลังลบประกาศใหม่", admin_id=draft.admin_id,
            message_id=message.id, details=f"order_id={order_id}; {reason}", exc=e,
        )
        cleanup = await delete_announcement(get_channel, message.id, events, draft.admin_id, order_id,
                                            label="ข้อความประกาศใหม่")
        return (f"❌ บันทึกการแก้ไขคำสั่งซื้อ #{order_id} ไม่สำเร็จ: {reason}\n"
                f"ข้อมูลและประกาศเดิมไม่เปลี่ยน · {cleanup}")

    await events.log(
        Event.ORDER_UPDATED, status="สำเร็จ ส่งประกาศใหม่แล้ว", admin_id=draft.admin_id, message_id=message.id,
        details=f"order_id={order_id}; ประกาศเดิม={old_message_id}; " + "; ".join(changes),
    )

    # 3. ลบประกาศเดิม
    removed = await delete_announcement(get_channel, old_message_id, events, draft.admin_id, order_id,
                                        label="ข้อความประกาศเดิม")
    return (
        f"✅ แก้ไขคำสั่งซื้อ #{order_id} สำเร็จ\n" + "\n".join(f"• {c}" for c in changes)
        + f"\nประกาศใหม่: {message.jump_url}\n{removed}"
    )


# ---------------------------------------------------------------------------
# UI
# ---------------------------------------------------------------------------

class OrderFlow:
    """รวมทุกอย่างที่ UI ต้องใช้ และลงทะเบียน /order"""

    def __init__(self, client: discord.Client, events: EventLogger, db_path: Path = config.DB_PATH):
        self.client = client
        self.events = events
        self.db_path = db_path

    async def get_announce_channel(self):
        channel = self.client.get_channel(config.ORDER_CHANNEL_ID)
        return channel or await self.client.fetch_channel(config.ORDER_CHANNEL_ID)

    def register(self, tree: app_commands.CommandTree, guild: discord.abc.Snowflake | None) -> None:
        @tree.command(name="order", description="บันทึกคำสั่งซื้อใหม่", guild=guild)
        @app_commands.guild_only()
        async def order_command(interaction: discord.Interaction):
            await self.start(interaction)

    async def start(self, interaction: discord.Interaction) -> None:
        if not has_admin_role(interaction.user):
            await interaction.response.send_message("❌ คุณไม่มีสิทธิ์ใช้คำสั่งนี้", ephemeral=True)
            await self.events.log(
                Event.PERMISSION_ERROR, status="ปฏิเสธ", admin_id=interaction.user.id,
                details="ผู้ใช้ไม่มี Role ที่อนุญาตพยายามใช้ /order",
            )
            return
        draft = OrderDraft(admin_id=interaction.user.id)
        await interaction.response.send_modal(OrderModal(self, draft))
        await self.events.log(Event.ORDER_STARTED, status="เปิดฟอร์ม", admin_id=draft.admin_id)

    # --- ช่วยแสดงผล ---

    async def show(self, interaction: discord.Interaction, draft: OrderDraft, *, content=None, embed=None, view=None):
        """แสดงข้อความของรายการ: แก้ข้อความเดิมถ้ามี ไม่เช่นนั้นส่งข้อความ ephemeral ใหม่"""
        draft.message_interaction = interaction
        if interaction.response.is_done():
            await interaction.edit_original_response(content=content, embed=embed, view=view)
        elif interaction.message is not None:
            await interaction.response.edit_message(content=content, embed=embed, view=view)
        else:
            kwargs = {"content": content, "ephemeral": True}
            if embed is not None:
                kwargs["embed"] = embed
            if view is not None:
                kwargs["view"] = view
            await interaction.response.send_message(**kwargs)

    async def show_payment(self, interaction: discord.Interaction, draft: OrderDraft):
        await self.show(interaction, draft, content="เลือกวิธีชำระเงิน", embed=None, view=PaymentView(self, draft))

    async def show_review(self, interaction: discord.Interaction, draft: OrderDraft, note: str | None = None):
        intro = "ตรวจสอบการแก้ไขก่อนบันทึก" if draft.edit_of is not None else "ตรวจสอบข้อมูลก่อนส่งประกาศ"
        content = intro + (f"\n{note}" if note else "")
        await self.show(interaction, draft, content=content, embed=build_preview(draft, now_bangkok()),
                        view=ReviewView(self, draft))

    async def close_on_timeout(self, draft: OrderDraft) -> None:
        if draft.closed:
            return
        draft.closed = True
        if draft.edit_of is not None:
            status = f"หมดเวลา ไม่ได้แก้ไขคำสั่งซื้อ #{draft.edit_of['id']}"
            text = f"⏱️ หมดเวลา ไม่ได้บันทึกการแก้ไข ใช้ /edit_order {draft.edit_of['id']} เพื่อเริ่มใหม่"
        else:
            status = "หมดเวลา ไม่ได้บันทึกคำสั่งซื้อ"
            text = "⏱️ หมดเวลา คำสั่งซื้อนี้ไม่ได้ถูกบันทึก ใช้ /order เพื่อเริ่มใหม่"
        await self.events.log(Event.ORDER_TIMEOUT, status=status, admin_id=draft.admin_id)
        if draft.message_interaction is not None:
            try:
                await draft.message_interaction.edit_original_response(content=text, embed=None, view=None)
            except discord.HTTPException:
                pass


class _DraftView(discord.ui.View):
    """View ที่กดได้เฉพาะแอดมินเจ้าของรายการ และปิดรายการเมื่อหมดเวลา"""

    def __init__(self, flow: OrderFlow, draft: OrderDraft):
        super().__init__(timeout=config.VIEW_TIMEOUT_SECONDS)
        self.flow = flow
        self.draft = draft

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.draft.admin_id:
            await interaction.response.send_message("รายการนี้เป็นของแอดมินคนอื่น", ephemeral=True)
            return False
        if self.draft.closed:
            await interaction.response.send_message("รายการนี้ปิดไปแล้ว ใช้ /order เพื่อเริ่มใหม่", ephemeral=True)
            return False
        return True

    async def on_timeout(self) -> None:
        await self.flow.close_on_timeout(self.draft)

    async def on_error(self, interaction: discord.Interaction, error: Exception, item) -> None:
        await self.flow.events.log(
            Event.UNEXPECTED_ERROR, status="ล้มเหลว", admin_id=self.draft.admin_id,
            details=f"ปุ่ม/เมนูในขั้นตอนคำสั่งซื้อ ({type(item).__name__})", exc=error,
        )
        message = "❌ เกิดข้อผิดพลาด รายละเอียดถูกบันทึกใน Log แล้ว"
        try:
            if interaction.response.is_done():
                await interaction.followup.send(message, ephemeral=True)
            else:
                await interaction.response.send_message(message, ephemeral=True)
        except discord.HTTPException:
            pass


class OrderModal(discord.ui.Modal):
    def __init__(self, flow: OrderFlow, draft: OrderDraft, previous_view: discord.ui.View | None = None):
        title = f"แก้ไขคำสั่งซื้อ #{draft.edit_of['id']}" if draft.edit_of is not None else "บันทึกคำสั่งซื้อ"
        super().__init__(title=title, timeout=config.VIEW_TIMEOUT_SECONDS)
        self.flow = flow
        self.draft = draft
        self.previous_view = previous_view
        f = draft.form
        options = []
        for name, value in list(PRODUCTS.items())[:MAX_CATALOG_IN_DROPDOWN]:
            product = to_product(name, value)
            options.append(discord.SelectOption(
                label=product.name, value=product.name, default=f["product_choice"] == product.name,
                emoji=discord.PartialEmoji.from_str(product.emoji) if product.emoji else None,
            ))
        options.append(discord.SelectOption(
            label="➕ สินค้าอื่น (พิมพ์ชื่อเอง)", value=OTHER_PRODUCT, default=f["product_choice"] == OTHER_PRODUCT,
        ))
        self.product = discord.ui.Select(placeholder="เลือกสินค้า", options=options, min_values=1, max_values=1)
        self.add_item(discord.ui.Label(
            text="สินค้า", description="ไม่มีในรายการ? เลือก 'สินค้าอื่น' แล้วพิมพ์ชื่อในขั้นถัดไป",
            component=self.product,
        ))
        self.package_days = self._field("ระยะเวลาแพ็กเกจที่ซื้อ (วัน)", f["package_days"], max_length=6,
                                        placeholder="เช่น 30")
        self.price = self._field("ราคา (บาท)", f["price"], max_length=12, placeholder="จำนวนเต็ม เช่น 150")
        self.customer_id = self._field("Discord User ID ของลูกค้า", f["customer_id"], max_length=30,
                                       placeholder="ตัวเลข 17-20 หลัก")
        self.remaining_days = self._field("จำนวนวันคงเหลือของสินค้า", f["remaining_days"], max_length=6,
                                          placeholder="นับวันนี้เป็นวันที่ 1")

    def _field(self, text: str, default: str, **kwargs) -> discord.ui.TextInput:
        text_input = discord.ui.TextInput(default=default or None, **kwargs)
        self.add_item(discord.ui.Label(text=text, component=text_input))
        return text_input

    async def on_submit(self, interaction: discord.Interaction) -> None:
        draft = self.draft
        if draft.closed:
            await interaction.response.send_message("รายการนี้ปิดไปแล้ว ใช้ /order เพื่อเริ่มใหม่", ephemeral=True)
            return
        if self.previous_view is not None:
            self.previous_view.stop()

        choice = self.product.values[0]
        draft.form.update({name: getattr(self, name).value for name in TEXT_FIELDS})
        draft.form["product_choice"] = choice
        is_other = choice == OTHER_PRODUCT
        # สินค้าอื่น: ชื่อจะได้ในขั้นถัดไป ใช้ชื่อชั่วคราวเพื่อตรวจช่องอื่นก่อน
        product_name = (draft.form["custom_name"] or "-") if is_other else choice
        order, errors = validate_order_form(
            product_name, *(draft.form[name] for name in TEXT_FIELDS)
        )

        # ตรวจสมาชิกต้องเรียก Discord API จึง defer ไว้ก่อนกันหมดเวลา 3 วินาที
        if interaction.message is not None:
            await interaction.response.defer()
        else:
            await interaction.response.defer(ephemeral=True, thinking=True)

        # แก้คำสั่งซื้อเดิมโดยไม่เปลี่ยนลูกค้า: ไม่ต้องตรวจ เผื่อลูกค้าออกจากเซิร์ฟเวอร์ไปแล้ว
        same_customer = draft.edit_of is not None and order is not None \
            and order.customer_id == draft.edit_of["customer_id"]
        if order is not None and not same_customer:
            member_error =await self._check_member(interaction.guild, order.customer_id)
            if member_error:
                errors.append(member_error)

        if errors:
            text = "❌ ข้อมูลไม่ถูกต้อง:\n" + "\n".join(f"• {e}" for e in errors)
            await self.flow.show(interaction, draft, content=text, embed=None, view=RetryView(self.flow, draft))
            return

        draft.order = order
        draft.payment_method = None
        if is_other:
            await self.flow.show(interaction, draft, content="กดปุ่มด้านล่างเพื่อพิมพ์ชื่อสินค้า", embed=None,
                                 view=ProductNameView(self.flow, draft))
        else:
            await self.flow.show_payment(interaction, draft)

    async def _check_member(self, guild: discord.Guild | None, user_id: int) -> str | None:
        if guild is None:
            return "ใช้คำสั่งนี้ในเซิร์ฟเวอร์เท่านั้น"
        if guild.get_member(user_id) is not None:
            return None
        try:
            await guild.fetch_member(user_id)
            return None
        except discord.NotFound:
            return f"ไม่พบลูกค้า ID {user_id} ในเซิร์ฟเวอร์นี้"
        except discord.HTTPException as e:
            await self.flow.events.log(
                Event.UNEXPECTED_ERROR, status="ตรวจสมาชิกไม่สำเร็จ", admin_id=self.draft.admin_id, exc=e)
            return "ตรวจสอบสมาชิกกับ Discord ไม่สำเร็จ ลองใหม่อีกครั้ง"

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        await self.flow.events.log(
            Event.UNEXPECTED_ERROR, status="ล้มเหลว", admin_id=self.draft.admin_id,
            details="ฟอร์มคำสั่งซื้อ", exc=error)
        message = "❌ เกิดข้อผิดพลาด รายละเอียดถูกบันทึกใน Log แล้ว"
        try:
            if interaction.response.is_done():
                await interaction.followup.send(message, ephemeral=True)
            else:
                await interaction.response.send_message(message, ephemeral=True)
        except discord.HTTPException:
            pass


class ProductNameView(_DraftView):
    """แสดงเมื่อเลือก 'สินค้าอื่น' (Modal เปิด Modal ต่อกันไม่ได้ จึงต้องมีปุ่มคั่น)"""

    @discord.ui.button(label="พิมพ์ชื่อสินค้า", style=discord.ButtonStyle.primary)
    async def enter_name(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(ProductNameModal(self.flow, self.draft, previous_view=self))


class ProductNameModal(discord.ui.Modal):
    """ชื่อและรูปของสินค้าที่ไม่อยู่ในแค็ตตาล็อก"""

    def __init__(self, flow: OrderFlow, draft: OrderDraft, previous_view: discord.ui.View):
        super().__init__(title="สินค้าอื่น", timeout=config.VIEW_TIMEOUT_SECONDS)
        self.flow = flow
        self.draft = draft
        self.previous_view = previous_view
        self.name = discord.ui.TextInput(max_length=100, default=draft.form["custom_name"] or None)
        self.add_item(discord.ui.Label(text="ชื่อสินค้า", component=self.name))
        self.url = discord.ui.TextInput(
            required=False, max_length=2000, placeholder="https://...", default=draft.temp_image_url,
        )
        self.add_item(discord.ui.Label(
            text="URL รูปภาพ (ไม่บังคับ)", description="เว้นว่างเพื่อใช้รูปเริ่มต้นของร้าน", component=self.url,
        ))

    async def on_submit(self, interaction: discord.Interaction) -> None:
        draft = self.draft
        if draft.closed:
            await interaction.response.send_message("รายการนี้ปิดไปแล้ว ใช้ /order เพื่อเริ่มใหม่", ephemeral=True)
            return
        self.previous_view.stop()

        name = self.name.value.strip()
        url_text = self.url.value.strip()
        url = validate_image_url(url_text) if url_text else None
        draft.form["custom_name"] = name
        errors = []
        if not name:
            errors.append("ชื่อสินค้าต้องไม่ว่าง")
        if url_text and url is None:
            errors.append("URL รูปไม่ถูกต้อง (ต้องขึ้นต้นด้วย https://)")
        if errors:
            text = "❌ " + " · ".join(errors)
            await self.flow.show(interaction, draft, content=text, embed=None, view=ProductNameView(self.flow, draft))
            return

        draft.order = replace(draft.order, product_name=name)
        draft.temp_image_url = url
        await self.flow.show_payment(interaction, draft)


class RetryView(_DraftView):
    """แสดงเมื่อข้อมูลไม่ถูกต้อง กดเพื่อเปิดฟอร์มเดิมที่กรอกไว้"""

    @discord.ui.button(label="แก้ไขข้อมูล", style=discord.ButtonStyle.primary)
    async def retry(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(OrderModal(self.flow, self.draft, previous_view=self))


class PaymentView(_DraftView):
    def __init__(self, flow: OrderFlow, draft: OrderDraft):
        super().__init__(flow, draft)
        # ไม่ตั้ง default: Discord ไม่ส่ง interaction เมื่อเลือกตัวเลือกที่ถูกเลือกอยู่แล้ว จึงบอกค่าเดิมใน placeholder แทน
        previous = draft.edit_of["payment_method"] if draft.edit_of is not None else None
        select = discord.ui.Select(
            placeholder=f"เลือกวิธีชำระเงิน (เดิม: {previous})" if previous else "เลือกวิธีชำระเงิน",
            options=[discord.SelectOption(label=m, value=m) for m in config.PAYMENT_METHODS],
        )
        select.callback = self._on_select
        self.add_item(select)
        self.select = select

    async def _on_select(self, interaction: discord.Interaction):
        self.draft.payment_method = self.select.values[0]
        self.stop()
        await self.flow.show_review(interaction, self.draft)


class ReviewView(_DraftView):
    def __init__(self, flow: OrderFlow, draft: OrderDraft):
        super().__init__(flow, draft)
        if draft.edit_of is not None:
            self.confirm.label = "บันทึกและส่งประกาศใหม่"
            self.backdate.label = "📅 วันที่ซื้อ"
        if not draft.is_temporary:
            self.remove_item(self.add_image)

    @discord.ui.button(label="ยืนยัน", style=discord.ButtonStyle.success, row=0)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        draft = self.draft
        draft.closed = True  # กันกดซ้ำจนส่งประกาศสองครั้ง
        self.stop()
        if draft.edit_of is not None:
            await self.flow.show(interaction, draft, content="⏳ กำลังบันทึกการแก้ไข...", embed=None, view=None)
            text = await save_edit(draft, self.flow.get_announce_channel, self.flow.db_path, self.flow.events)
            await interaction.edit_original_response(content=text, embed=None, view=None)
            return
        await self.flow.show(interaction, draft, content="⏳ กำลังส่งประกาศ...", embed=None, view=None)
        result = await submit_order(draft, self.flow.get_announce_channel, self.flow.db_path, self.flow.events)
        await interaction.edit_original_response(content=result_message(result), embed=None, view=None)

    @discord.ui.button(label="แก้ไข", style=discord.ButtonStyle.secondary, row=0)
    async def edit(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(OrderModal(self.flow, self.draft, previous_view=self))
        await self.flow.events.log(Event.ORDER_EDIT, status="เปิดฟอร์มเดิมเพื่อแก้ไข", admin_id=self.draft.admin_id)

    @discord.ui.button(label="เพิ่มรูป", style=discord.ButtonStyle.secondary, row=0)
    async def add_image(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(ImageModal(self.flow, self.draft, previous_view=self))

    @discord.ui.button(label="📅 ซื้อย้อนหลัง", style=discord.ButtonStyle.secondary, row=0)
    async def backdate(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(BackdateModal(self.flow, self.draft, previous_view=self))

    @discord.ui.button(label="ยกเลิก", style=discord.ButtonStyle.danger, row=0)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        if self.draft.edit_of is not None:
            text = "ต้องการยกเลิกการแก้ไขจริงหรือไม่? ข้อมูลเดิมจะไม่เปลี่ยน"
        else:
            text = "ต้องการยกเลิกคำสั่งซื้อนี้จริงหรือไม่? ข้อมูลที่กรอกจะไม่ถูกบันทึก"
        await self.flow.show(interaction, self.draft, content=text, embed=None,
                             view=CancelConfirmView(self.flow, self.draft))


class CancelConfirmView(_DraftView):
    @discord.ui.button(label="ยืนยันการยกเลิก", style=discord.ButtonStyle.danger)
    async def yes(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.draft.closed = True
        self.stop()
        if self.draft.edit_of is not None:
            text, status = "🚫 ยกเลิกการแก้ไขแล้ว ข้อมูลเดิมไม่เปลี่ยน", f"ยกเลิกการแก้ไข #{self.draft.edit_of['id']}"
        else:
            text, status = "🚫 ยกเลิกคำสั่งซื้อแล้ว", "ยกเลิกโดยแอดมิน"
        await self.flow.show(interaction, self.draft, content=text, embed=None, view=None)
        await self.flow.events.log(Event.ORDER_CANCELLED, status=status, admin_id=self.draft.admin_id)

    @discord.ui.button(label="กลับไปหน้าตรวจสอบ", style=discord.ButtonStyle.secondary)
    async def no(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await self.flow.show_review(interaction, self.draft)


class ImageModal(discord.ui.Modal):
    """ใส่ URL รูปของสินค้าชั่วคราว (เว้นว่างเพื่อใช้รูปเริ่มต้นของร้าน)"""

    def __init__(self, flow: OrderFlow, draft: OrderDraft, previous_view: discord.ui.View):
        super().__init__(title="รูปสินค้าชั่วคราว", timeout=config.VIEW_TIMEOUT_SECONDS)
        self.flow = flow
        self.draft = draft
        self.previous_view = previous_view
        self.url = discord.ui.TextInput(
            required=False, max_length=2000, placeholder="https://...", default=draft.temp_image_url,
        )
        self.add_item(discord.ui.Label(
            text="URL รูปภาพ", description="เว้นว่างเพื่อใช้รูปเริ่มต้นของร้าน", component=self.url,
        ))

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if self.draft.closed:
            await interaction.response.send_message("รายการนี้ปิดไปแล้ว ใช้ /order เพื่อเริ่มใหม่", ephemeral=True)
            return
        self.previous_view.stop()
        text = self.url.value.strip()
        note = None
        if not text:
            self.draft.temp_image_url = None
        elif (url := validate_image_url(text)) is not None:
            self.draft.temp_image_url = url
        else:
            note = "❌ URL รูปไม่ถูกต้อง (ต้องขึ้นต้นด้วย https://) ยังใช้รูปเดิมอยู่"
        await self.flow.show_review(interaction, self.draft, note=note)


class BackdateModal(discord.ui.Modal):
    """ใส่วันที่ลูกค้าซื้อ เมื่อแอดมินส่งสินค้าช้ากว่าวันที่ซื้อ (เว้นว่างเพื่อยกเลิกการย้อนหลัง)"""

    def __init__(self, flow: OrderFlow, draft: OrderDraft, previous_view: discord.ui.View):
        super().__init__(title="ซื้อย้อนหลัง", timeout=config.VIEW_TIMEOUT_SECONDS)
        self.flow = flow
        self.draft = draft
        self.previous_view = previous_view
        current = format_date(draft.purchase_date) if draft.purchase_date else None
        self.purchase = discord.ui.TextInput(
            required=False, max_length=10, placeholder="วว/ดด/ปปปป เช่น 1/1/2569", default=current,
        )
        self.add_item(discord.ui.Label(
            text="วันที่ลูกค้าซื้อ",
            description="วันคงเหลือจะนับจากวันที่ซื้อ · ปี พ.ศ. หรือ ค.ศ. ก็ได้ · เว้นว่าง = ซื้อวันนี้",
            component=self.purchase,
        ))

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if self.draft.closed:
            await interaction.response.send_message("รายการนี้ปิดไปแล้ว ใช้ /order เพื่อเริ่มใหม่", ephemeral=True)
            return
        self.previous_view.stop()
        text = self.purchase.value.strip()
        today = now_bangkok().date()
        note = None
        if not text:
            self.draft.purchase_date = None
        else:
            value, error = parse_purchase_date(text, today)
            if error:
                note = f"❌ {error} (ยังใช้ค่าเดิมอยู่)"
            else:
                # ซื้อวันนี้ไม่นับเป็นย้อนหลัง
                self.draft.purchase_date = value if value != today else None
        await self.flow.show_review(interaction, self.draft, note=note)

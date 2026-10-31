"""ตรรกะของคำสั่งซื้อที่ไม่ต้องพึ่ง Discord: คำนวณวันหมดอายุ ตรวจข้อมูลที่กรอก และจัดรูปแบบวันที่"""

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import config

TZ = ZoneInfo(config.TIMEZONE)

# ขีดจำกัดเพื่อกันค่าผิดปกติจนคำนวณวันที่หรือเก็บลงฐานข้อมูลไม่ได้
MAX_DAYS = 36500             # ระยะเวลาแพ็กเกจ ราว 100 ปี
MAX_REMAINING_DAYS = 365     # จำนวนวันคงเหลือของสินค้า
MAX_PRICE = 100_000_000      # บาท
MAX_PRODUCT_NAME = 100
MAX_URL_LENGTH = 2000

_DIGITS = re.compile(r"[0-9]+")
_USER_ID = re.compile(r"(?:<@!?)?([0-9]{17,20})>?")


def now_bangkok() -> datetime:
    return datetime.now(TZ)


def calculate_expiry(remaining_days: int, today: date) -> date:
    """นับวันที่บันทึกเป็นวันที่ 1: วันหมดอายุ = วันนี้ + (จำนวนวันคงเหลือ - 1)"""
    if remaining_days < 1:
        raise ValueError("remaining_days ต้องไม่น้อยกว่า 1")
    return today + timedelta(days=remaining_days - 1)


def format_date(d: date) -> str:
    return d.strftime("%d/%m/%Y")


def format_datetime(dt: datetime) -> str:
    return dt.astimezone(TZ).strftime("%d/%m/%Y %H:%M")


def format_price(price: int) -> str:
    return f"{price:,} บาท"


# ---------------------------------------------------------------------------
# ตรวจข้อมูลที่กรอกใน Modal
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class OrderInput:
    product_name: str
    package_days: int
    price: int
    customer_id: int
    remaining_days: int


def _parse_int(text: str, label: str, minimum: int, maximum: int, errors: list[str]) -> int | None:
    cleaned = text.strip().replace(",", "")
    if not _DIGITS.fullmatch(cleaned):
        errors.append(f"{label} ต้องเป็นตัวเลขจำนวนเต็ม (กรอกมา: {text.strip()!r})")
        return None
    value = int(cleaned)
    if not minimum <= value <= maximum:
        errors.append(f"{label} ต้องอยู่ระหว่าง {minimum:,} ถึง {maximum:,}")
        return None
    return value


def parse_user_id(text: str) -> int | None:
    """รับ Discord User ID ตัวเลข 17-20 หลัก หรือรูปแบบ Mention เช่น <@123...>"""
    match = _USER_ID.fullmatch(text.strip())
    return int(match.group(1)) if match else None


def validate_order_form(
    product_name: str,
    package_days: str,
    price: str,
    customer_id: str,
    remaining_days: str,
) -> tuple[OrderInput | None, list[str]]:
    """ตรวจข้อมูลจาก Modal คืน (OrderInput, []) ถ้าถูกต้อง หรือ (None, รายการปัญหาทั้งหมด)"""
    errors: list[str] = []

    name = product_name.strip()
    if not name:
        errors.append("ชื่อสินค้าต้องไม่ว่าง")
    elif len(name) > MAX_PRODUCT_NAME:
        errors.append(f"ชื่อสินค้ายาวได้ไม่เกิน {MAX_PRODUCT_NAME} ตัวอักษร")

    package = _parse_int(package_days, "ระยะเวลาแพ็กเกจ (วัน)", 1, MAX_DAYS, errors)
    price_value = _parse_int(price, "ราคา", 0, MAX_PRICE, errors)

    customer = parse_user_id(customer_id)
    if customer is None:
        errors.append("Discord User ID ของลูกค้าต้องเป็นตัวเลข 17-20 หลัก")

    remaining = _parse_int(remaining_days, "จำนวนวันคงเหลือ", 1, MAX_REMAINING_DAYS, errors)

    if errors:
        return None, errors
    return OrderInput(name, package, price_value, customer, remaining), []


# ---------------------------------------------------------------------------
# วันที่ซื้อย้อนหลัง
# ---------------------------------------------------------------------------

MAX_BACKDATE_DAYS = 730      # ย้อนหลังได้ไม่เกินราว 2 ปี
BUDDHIST_YEAR_OFFSET = 543
_DATE = re.compile(r"([0-9]{1,2})[/.-]([0-9]{1,2})[/.-]([0-9]{4})")


def parse_purchase_date(text: str, today: date) -> tuple[date | None, str | None]:
    """แปลง วว/ดด/ปปปป เป็นวันที่ ปีตั้งแต่ 2400 ถือเป็น พ.ศ. คืน (วันที่, None) หรือ (None, ข้อความปัญหา)"""
    match = _DATE.fullmatch(text.strip())
    if not match:
        return None, "วันที่ซื้อต้องอยู่ในรูปแบบ วว/ดด/ปปปป เช่น 1/1/2569 หรือ 1/1/2026"
    day, month, year = (int(g) for g in match.groups())
    if year >= 2400:
        year -= BUDDHIST_YEAR_OFFSET
    try:
        value = date(year, month, day)
    except ValueError:
        return None, f"ไม่มีวันที่ {text.strip()} ในปฏิทิน"
    if value > today:
        return None, "วันที่ซื้อต้องไม่เป็นวันในอนาคต"
    if (today - value).days > MAX_BACKDATE_DAYS:
        return None, f"วันที่ซื้อย้อนหลังได้ไม่เกิน {MAX_BACKDATE_DAYS} วัน"
    return value, None


def expiry_status(expiry: date, today: date) -> str:
    """สถานะเทียบกับวันนี้ (นับวันนี้เป็นวันที่ 1) ใช้แสดงในหน้าตรวจสอบ"""
    if expiry < today:
        days_ago = (today - expiry).days
        return f"⚠️ หมดอายุแล้วเมื่อ {format_date(expiry)} ({days_ago:,} วันที่แล้ว)"
    days_left = (expiry - today).days + 1
    if days_left == 1:
        return "⚠️ เหลือวันนี้เป็นวันสุดท้าย"
    return f"เหลืออีก {days_left:,} วัน (นับวันนี้)"


def validate_image_url(text: str) -> str | None:
    """ตรวจ URL รูปของสินค้าชั่วคราว คืน URL ที่ตัดช่องว่างแล้ว หรือ None ถ้าไม่ถูกต้อง"""
    url = text.strip()
    if url.startswith("https://") and len(url) > len("https://") and len(url) <= MAX_URL_LENGTH and " " not in url:
        return url
    return None

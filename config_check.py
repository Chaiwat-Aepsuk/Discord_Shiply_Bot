"""ตรวจความถูกต้องของค่าตั้งค่าก่อนเริ่มบอท

ทุกฟังก์ชันคืนรายการข้อความปัญหาที่อ่านเข้าใจได้ และไม่ใส่ค่า Token ลงในข้อความ
"""

import json
import re
from pathlib import Path
from types import ModuleType
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from products import normalize_name

# ขีดจำกัดของ Discord
MAX_SELECT_OPTIONS = 25
MAX_SELECT_LABEL = 100
MAX_MESSAGE_LENGTH = 2000
MAX_INTERACTION_SECONDS = 15 * 60


MAX_FOOTER_LENGTH = 2048
_HEX_COLOR = re.compile(r"#?([0-9A-Fa-f]{6})")


def parse_color(value) -> int | None:
    """แปลง "#3B82F6" เป็นตัวเลขสี คืน None ถ้ารูปแบบไม่ถูกต้อง"""
    match = _HEX_COLOR.fullmatch(value.strip()) if isinstance(value, str) else None
    return int(match.group(1), 16) if match else None


class KeywordConfigError(Exception):
    """keywords.json อ่านไม่ได้หรือมีรูปแบบไม่ถูกต้อง"""


def _is_snowflake(value) -> bool:
    return type(value) is int and 17 <= len(str(value)) <= 20


def _is_https_url(value) -> bool:
    return isinstance(value, str) and value.startswith("https://") and len(value) > len("https://")


def check_config(cfg: ModuleType) -> list[str]:
    problems = []

    for name in ("ORDER_CHANNEL_ID", "ADMIN_ROLE_ID", "LOG_CHANNEL_ID"):
        if not _is_snowflake(getattr(cfg, name, None)):
            problems.append(f"{name} ต้องเป็นตัวเลข Discord ID 17-20 หลัก")

    if cfg.GUILD_ID is not None and not _is_snowflake(cfg.GUILD_ID):
        problems.append("GUILD_ID ต้องเป็น None หรือตัวเลข Discord ID 17-20 หลัก")

    if cfg.ORDER_CHANNEL_ID == cfg.LOG_CHANNEL_ID:
        problems.append("ORDER_CHANNEL_ID และ LOG_CHANNEL_ID ต้องเป็นคนละช่อง")

    try:
        ZoneInfo(cfg.TIMEZONE)
    except (ZoneInfoNotFoundError, ValueError):
        problems.append(f"ไม่พบเขตเวลา {cfg.TIMEZONE!r} (ตรวจว่าติดตั้ง tzdata แล้ว)")

    if not _is_https_url(cfg.DEFAULT_IMAGE_URL):
        problems.append("DEFAULT_IMAGE_URL ต้องเป็น URL ที่ขึ้นต้นด้วย https://")

    methods = cfg.PAYMENT_METHODS
    if not methods:
        problems.append("PAYMENT_METHODS ต้องมีอย่างน้อย 1 รายการ")
    if len(methods) > MAX_SELECT_OPTIONS:
        problems.append(f"PAYMENT_METHODS มีได้ไม่เกิน {MAX_SELECT_OPTIONS} รายการ (ขีดจำกัด Dropdown ของ Discord)")
    if len(set(methods)) != len(methods):
        problems.append("PAYMENT_METHODS มีชื่อซ้ำกัน")
    for method in methods:
        if not isinstance(method, str) or not method.strip() or len(method) > MAX_SELECT_LABEL:
            problems.append(f"วิธีชำระเงิน {method!r} ต้องเป็นข้อความ 1-{MAX_SELECT_LABEL} ตัวอักษร")

    timeout = cfg.VIEW_TIMEOUT_SECONDS
    if type(timeout) is not int or not 1 <= timeout <= MAX_INTERACTION_SECONDS:
        problems.append(f"VIEW_TIMEOUT_SECONDS ต้องอยู่ระหว่าง 1-{MAX_INTERACTION_SECONDS} วินาที")

    cooldown = cfg.KEYWORD_COOLDOWN_SECONDS
    if type(cooldown) is not int or cooldown < 0:
        problems.append("KEYWORD_COOLDOWN_SECONDS ต้องเป็นจำนวนเต็มตั้งแต่ 0 ขึ้นไป")

    if cfg.get_token() is None:
        problems.append("ไม่พบ DISCORD_TOKEN ในไฟล์ .env")

    return problems


MAX_PRODUCTS = MAX_SELECT_OPTIONS - 1  # เหลือ 1 ตัวเลือกให้ "สินค้าอื่น" ใน Dropdown


def check_products(products: dict) -> list[str]:
    problems = []
    if len(products) > MAX_PRODUCTS:
        problems.append(
            f"PRODUCTS มี {len(products)} รายการ เกิน {MAX_PRODUCTS} รายการที่ Dropdown ของ Discord แสดงได้"
        )
    seen = {}
    for name, value in products.items():
        if not isinstance(name, str) or not name.strip():
            problems.append(f"ชื่อสินค้า {name!r} ต้องไม่ว่าง")
            continue
        if _CUSTOM_EMOJI.search(name):
            problems.append(f"ชื่อสินค้า {name!r} มี emoji อยู่ในชื่อ ให้ย้ายไปใส่ในช่อง \"emoji\" แทน")
        if len(name.strip()) > MAX_SELECT_LABEL:
            problems.append(f"ชื่อสินค้า {name!r} ยาวเกิน {MAX_SELECT_LABEL} ตัวอักษร")
        key = normalize_name(name)
        if key in seen:
            problems.append(f"สินค้า {name!r} ซ้ำกับ {seen[key]!r} (ไม่สนตัวพิมพ์เล็ก/ใหญ่)")
        seen[key] = name

        if isinstance(value, dict):
            unknown = set(value) - PRODUCT_KEYS
            if unknown:
                problems.append(f"สินค้า {name!r} มีช่องที่ไม่รู้จัก: {', '.join(sorted(unknown))}")
            image_url = value.get("image", "")
            for field in ("emoji", "emoji_after"):
                emoji = value.get(field)
                if emoji and not is_valid_emoji(emoji):
                    problems.append(
                        f"{field} ของสินค้า {name!r} ไม่ถูกต้อง ต้องเป็น <:ชื่อ:ID>, <a:ชื่อ:ID> หรือ emoji ทั่วไป"
                    )
        elif isinstance(value, str):
            image_url = value
        else:
            problems.append(f"สินค้า {name!r} ต้องเป็น {{\"image\": ..., \"emoji\": ...}}")
            continue
        # เว้นว่างได้ = ใช้รูปเริ่มต้นของร้าน
        if image_url and not _is_https_url(image_url):
            problems.append(f"รูปของสินค้า {name!r} ต้องเป็น URL ที่ขึ้นต้นด้วย https:// หรือเว้นว่าง")
    return problems


PRODUCT_KEYS = {"image", "emoji", "emoji_after"}
_CUSTOM_EMOJI = re.compile(r"<a?:[A-Za-z0-9_~]+:[0-9]{17,20}>")


def is_valid_emoji(text: str) -> bool:
    """emoji ของ Discord (<:ชื่อ:ID> / <a:ชื่อ:ID>) 1 ตัว หรือ emoji ทั่วไป (ไม่มีตัวอักษร ASCII)"""
    if not isinstance(text, str):
        return False
    text = text.strip()
    if _CUSTOM_EMOJI.fullmatch(text):
        return True
    return 0 < len(text) <= 10 and not any(c.isascii() for c in text)


def load_keywords(path: Path) -> list[dict]:
    """อ่าน keywords.json แล้วคืนรายการที่เรียงตาม priority (เลขน้อยมาก่อน ถ้าเท่ากันคงลำดับในไฟล์)"""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise KeywordConfigError(f"ไม่พบไฟล์ {Path(path).name}")
    except json.JSONDecodeError as e:
        raise KeywordConfigError(f"{Path(path).name} มีรูปแบบ JSON ผิด บรรทัด {e.lineno}: {e.msg}")

    entries = data.get("keywords") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        raise KeywordConfigError('keywords.json ต้องมีรายการ "keywords" เป็น list')

    problems = []
    seen = set()
    for i, entry in enumerate(entries, start=1):
        where = f"รายการที่ {i}"
        if not isinstance(entry, dict):
            problems.append(f"{where}: ต้องเป็น object")
            continue
        keyword = entry.get("keyword")
        reply = entry.get("reply")
        image_url = entry.get("image_url")
        priority = entry.get("priority")

        if not isinstance(keyword, str) or not keyword.strip():
            problems.append(f"{where}: keyword ต้องเป็นข้อความที่ไม่ว่าง")
        elif keyword.strip().casefold() in seen:
            problems.append(f"{where}: keyword {keyword!r} ซ้ำ")
        else:
            seen.add(keyword.strip().casefold())

        if reply is not None and not isinstance(reply, str):
            problems.append(f"{where}: reply ต้องเป็นข้อความหรือ null")
        elif isinstance(reply, str) and len(reply) > MAX_MESSAGE_LENGTH:
            problems.append(f"{where}: reply ยาวเกิน {MAX_MESSAGE_LENGTH} ตัวอักษร")
        if image_url is not None and not _is_https_url(image_url):
            problems.append(f"{where}: image_url ต้องเป็น null หรือ URL ที่ขึ้นต้นด้วย https://")
        has_reply = isinstance(reply, str) and bool(reply.strip())
        if not has_reply and image_url is None:
            problems.append(f"{where}: ต้องมี reply หรือ image_url อย่างน้อยหนึ่งอย่าง")
        if type(priority) is not int:
            problems.append(f"{where}: priority ต้องเป็นจำนวนเต็ม")

        footer = entry.get("footer")
        if footer is not None and (not isinstance(footer, str) or len(footer) > MAX_FOOTER_LENGTH):
            problems.append(f"{where}: footer ต้องเป็น null หรือข้อความไม่เกิน {MAX_FOOTER_LENGTH} ตัวอักษร")
        color = entry.get("color")
        if color is not None and parse_color(color) is None:
            problems.append(f'{where}: color ต้องเป็น null หรือรหัสสีแบบ "#3B82F6"')

    if problems:
        raise KeywordConfigError("keywords.json ไม่ถูกต้อง:\n- " + "\n- ".join(problems))

    return sorted(entries, key=lambda e: e["priority"])


def check_all(cfg: ModuleType, products: dict) -> list[str]:
    problems = check_config(cfg) + check_products(products)
    try:
        load_keywords(cfg.KEYWORDS_FILE)
    except KeywordConfigError as e:
        problems.append(str(e))
    return problems

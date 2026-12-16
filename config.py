"""ค่าตั้งค่าทั่วไปของ Heaven Shop Bot

Token และความลับอยู่ใน .env เท่านั้น ห้ามใส่ไว้ในไฟล์นี้
"""

import os
from pathlib import Path

from dotenv import load_dotenv

# ---------------------------------------------------------------------------
# Discord IDs
# ---------------------------------------------------------------------------
ORDER_CHANNEL_ID = 1567805608973836418  # ช่องส่งประกาศคำสั่งซื้อ
ADMIN_ROLE_ID = 1048859473508319274     # Role ที่ใช้ /order และ /export_orders ได้
LOG_CHANNEL_ID = 1567806705193058314    # ช่อง Log หลัก

# Guild ID ของเซิร์ฟเวอร์ ใส่แล้ว Slash Command จะขึ้นทันที
# ถ้าเป็น None จะลงทะเบียนแบบ global ซึ่งอาจใช้เวลาสักพักกว่าคำสั่งจะขึ้น
GUILD_ID = 1048853547640442901

# ---------------------------------------------------------------------------
# คำสั่งซื้อ
# ---------------------------------------------------------------------------
TIMEZONE = "Asia/Bangkok"

# รูปเริ่มต้นของร้าน ใช้เมื่อสินค้าไม่มีในแค็ตตาล็อกและไม่ได้ระบุรูป
DEFAULT_IMAGE_URL = "https://i.ibb.co/CKyv4TRc/Nitro.png"

# วิธีชำระเงินที่แสดงใน Dropdown (ห้ามเพิ่มโดยไม่ได้รับอนุมัติ)
PAYMENT_METHODS = (
    "PromptPay",
    "โอนธนาคาร",
    "TrueMoney Wallet",
)

# หน้า Dropdown/ตรวจสอบ หมดเวลาหลังไม่มีการกด (วินาที)
VIEW_TIMEOUT_SECONDS = 5 * 60

# ---------------------------------------------------------------------------
# คีย์เวิร์ด
# ---------------------------------------------------------------------------
# คีย์เวิร์ดเดิมในช่องเดิมตอบได้ 1 ครั้งต่อช่วงเวลานี้ (วินาที)
KEYWORD_COOLDOWN_SECONDS = 30

# ---------------------------------------------------------------------------
# ไฟล์และโฟลเดอร์
# ---------------------------------------------------------------------------
PROJECT_DIR = Path(__file__).resolve().parent
KEYWORDS_FILE = PROJECT_DIR / "keywords.json"

# เก็บข้อมูลไว้นอก OneDrive เพื่อไม่ให้การ sync ล็อกหรือทำไฟล์ SQLite เสียหาย
# เมื่อย้ายไป VPS ให้แก้เฉพาะ DATA_DIR เช่น Path("/opt/heaven-shop-data")
DATA_DIR = Path(r"C:\HeavenShopData") if os.name == "nt" else Path.home() / "heaven-shop-data"
DB_PATH = DATA_DIR / "orders.db"
LOG_DIR = DATA_DIR / "logs"
EXPORT_DIR = DATA_DIR / "exports"

# ---------------------------------------------------------------------------
# ความลับ
# ---------------------------------------------------------------------------
ENV_FILE = PROJECT_DIR / ".env"


def get_token() -> str | None:
    """อ่าน DISCORD_TOKEN จาก .env คืนค่า None ถ้าไม่มี"""
    load_dotenv(ENV_FILE)
    token = os.getenv("DISCORD_TOKEN", "").strip()
    return token or None

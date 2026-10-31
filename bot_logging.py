"""ระบบ Log: ส่งเข้า Discord Log Channel เป็นหลัก และแสดงใน terminal เสมอ

ไฟล์ log ใช้เป็นช่องทางสำรองเท่านั้น จะถูกเขียนเมื่อ
- ส่งเข้า Log Channel ไม่สำเร็จ หรือยังไม่ได้เชื่อม Log Channel
- เกิดปัญหาตอนเริ่มบอท (ใช้ extra=TO_FILE)
ถ้าไม่มีปัญหา ไฟล์ log จะไม่ถูกสร้างเลย

ทุกข้อความผ่านการปิดบัง Token ก่อนบันทึก
"""

import asyncio
import logging
import re
import sys
import traceback
from collections.abc import Awaitable, Callable
from enum import Enum
from logging.handlers import RotatingFileHandler
from pathlib import Path

from order_utils import format_datetime, now_bangkok

LOGGER_NAME = "heaven_shop"
LOG_FILE_NAME = "bot.log"
LOG_FILE_MAX_BYTES = 5 * 1024 * 1024
LOG_FILE_BACKUPS = 5
DISCORD_SEND_TIMEOUT = 10
DISCORD_MAX_LENGTH = 2000
REDACTED = "[ปิดบังข้อมูลลับ]"

# รูปแบบ Discord Bot Token: base64 ของ ID . timestamp . HMAC
_TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{23,28}\.[A-Za-z0-9_-]{6,7}\.[A-Za-z0-9_-]{27,}")


class Event(Enum):
    # (ข้อความที่แสดง, เป็นข้อผิดพลาดหรือไม่)
    ORDER_STARTED = ("เริ่มสร้างคำสั่งซื้อ", False)
    ORDER_CONFIRMED = ("ยืนยันและสร้างคำสั่งซื้อ", False)
    ANNOUNCE_OK = ("ส่งประกาศ Discord สำเร็จ", False)
    DB_OK = ("บันทึก SQLite สำเร็จ", False)
    ORDER_EDIT = ("แก้ไข/เริ่มกรอกคำสั่งซื้อใหม่", False)
    ORDER_CANCELLED = ("ยกเลิกคำสั่งซื้อ", False)
    ORDER_TIMEOUT = ("คำสั่งซื้อหมดเวลา", False)
    ORDER_UPDATED = ("แก้ไขคำสั่งซื้อที่บันทึกแล้ว", False)
    ORDER_DELETED = ("ลบคำสั่งซื้อ", False)
    EXPORT_OK = ("ส่งออก Excel สำเร็จ", False)
    BOT_READY = ("บอทพร้อมทำงาน", False)

    ANNOUNCE_FAILED = ("ส่งประกาศ Discord ไม่สำเร็จ", True)
    DB_FAILED = ("บันทึก SQLite ไม่สำเร็จ", True)
    EXPORT_FAILED = ("ส่งออก Excel ไม่สำเร็จ", True)
    PERMISSION_ERROR = ("ปัญหาสิทธิ์ Discord", True)
    CONFIG_ERROR = ("ปัญหาการตั้งค่าหรือ Channel/Role ID", True)
    LOG_DELIVERY_FAILED = ("ส่ง Log ไป Discord ไม่สำเร็จ", True)
    UNEXPECTED_ERROR = ("ข้อผิดพลาดที่ไม่คาดคิด", True)

    @property
    def label(self) -> str:
        return self.value[0]

    @property
    def is_error(self) -> bool:
        return self.value[1]


# ---------------------------------------------------------------------------
# ปิดบังความลับ
# ---------------------------------------------------------------------------

class Redactor:
    def __init__(self, secrets: list[str | None] = ()):
        self._secrets = [s for s in secrets if s]

    def __call__(self, text: str) -> str:
        for secret in self._secrets:
            text = text.replace(secret, REDACTED)
        return _TOKEN_PATTERN.sub(REDACTED, text)


class RedactingFormatter(logging.Formatter):
    """ปิดบังความลับในข้อความที่จัดรูปแบบแล้ว รวมถึง traceback"""

    def __init__(self, redactor: Redactor, fmt: str):
        super().__init__(fmt)
        self._redact = redactor

    def format(self, record: logging.LogRecord) -> str:
        return self._redact(super().format(record))


# ---------------------------------------------------------------------------
# ไฟล์ log (สำรอง) และ terminal
# ---------------------------------------------------------------------------

# ใส่ใน logger.log(..., extra=TO_FILE) เพื่อให้ข้อความนั้นถูกเขียนลงไฟล์สำรองด้วย
TO_FILE = {"to_file": True}


class _FallbackOnlyFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        return getattr(record, "to_file", False)


class _LazyRotatingFileHandler(RotatingFileHandler):
    """สร้างโฟลเดอร์และไฟล์เมื่อมีข้อความแรกที่ต้องเขียนเท่านั้น"""

    def _open(self):
        Path(self.baseFilename).parent.mkdir(parents=True, exist_ok=True)
        return super()._open()


def setup_local_logging(log_dir: Path, redactor: Redactor, terminal_stream=None) -> logging.Logger:
    """ตั้งค่า terminal (ค่าเริ่มต้น sys.stderr) และไฟล์ log สำรอง (UTF-8 หมุนไฟล์อัตโนมัติ)"""
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()

    formatter = RedactingFormatter(redactor, "%(asctime)s [%(levelname)s] %(message)s")

    if terminal_stream is None:
        terminal_stream = sys.stderr
        # terminal ของ Windows อาจไม่รองรับภาษาไทย ให้แทนอักขระที่แสดงไม่ได้แทนการพัง
        if hasattr(terminal_stream, "reconfigure"):
            try:
                terminal_stream.reconfigure(errors="replace")
            except (ValueError, OSError):
                pass
    terminal = logging.StreamHandler(terminal_stream)
    terminal.setFormatter(formatter)
    logger.addHandler(terminal)

    # delay=True: ไม่เปิดไฟล์จนกว่าจะมีข้อความสำรองแรก ถ้าเขียนไม่ได้ logging จะรายงานใน stderr โดยไม่ทำให้บอทล่ม
    file_handler = _LazyRotatingFileHandler(
        Path(log_dir) / LOG_FILE_NAME,
        maxBytes=LOG_FILE_MAX_BYTES,
        backupCount=LOG_FILE_BACKUPS,
        encoding="utf-8",
        delay=True,
    )
    file_handler.setFormatter(formatter)
    file_handler.addFilter(_FallbackOnlyFilter())
    logger.addHandler(file_handler)

    return logger


# ---------------------------------------------------------------------------
# Event logger
# ---------------------------------------------------------------------------

LogSender = Callable[[str], Awaitable[None]]


class EventLogger:
    """ส่งเหตุการณ์เข้า Log Channel และแสดงใน terminal ถ้าส่ง Discord ไม่ได้จะเขียนลงไฟล์สำรองด้วย

    send_to_discord: ฟังก์ชัน async รับข้อความแล้วส่งเข้า Log Channel
    (ฝั่งบอทต้องตั้ง allowed_mentions ไม่ให้แท็กใคร) ถ้าเป็น None จะไม่ส่ง Discord
    """

    def __init__(self, logger: logging.Logger, redactor: Redactor, send_to_discord: LogSender | None = None):
        self._logger = logger
        self._redact = redactor
        self.send_to_discord = send_to_discord

    async def log(
        self,
        event: Event,
        *,
        status: str,
        admin_id: int | None = None,
        message_id: int | None = None,
        details: str | None = None,
        exc: BaseException | None = None,
    ) -> bool:
        """บันทึกเหตุการณ์ คืน True ถ้าส่งเข้า Log Channel สำเร็จ"""
        timestamp = format_datetime(now_bangkok())
        fields = [f"event={event.name}", f"status={status}"]
        if admin_id is not None:
            fields.append(f"admin_id={admin_id}")
        if message_id is not None:
            fields.append(f"message_id={message_id}")
        if details:
            fields.append(f"details={details}")
        if exc is not None:
            fields.append(f"exception={type(exc).__name__}: {exc}")
        line = f"{event.label} | " + " | ".join(fields)

        delivered = False
        delivery_error = None
        if self.send_to_discord is not None:
            content = self._discord_message(event, timestamp, status, admin_id, message_id, details, exc)
            try:
                await asyncio.wait_for(self.send_to_discord(content), timeout=DISCORD_SEND_TIMEOUT)
                delivered = True
            except Exception as e:
                delivery_error = e

        # terminal เสมอ ไฟล์สำรองเฉพาะเมื่อส่ง Discord ไม่ได้ (รายละเอียดเต็มรวม traceback)
        level = logging.ERROR if event.is_error else logging.INFO
        extra = None if delivered else TO_FILE
        self._logger.log(level, line, exc_info=(type(exc), exc, exc.__traceback__) if exc else None, extra=extra)
        if delivery_error is not None:
            # ไม่เรียก self.log ซ้ำเพื่อกันวนไม่รู้จบ
            self._logger.error(
                "%s | event=%s | exception=%s: %s",
                Event.LOG_DELIVERY_FAILED.label, event.name, type(delivery_error).__name__, delivery_error,
                extra=TO_FILE,
            )
        return delivered

    def _discord_message(self, event, timestamp, status, admin_id, message_id, details, exc) -> str:
        # ปิดบังก่อนตัดความยาว เพื่อไม่ให้ Token ที่ถูกตัดครึ่งหลุดการตรวจจับ
        icon = "🔴" if event.is_error else "🟢"
        lines = [
            f"{icon} **{event.label}**",
            f"เวลา: {timestamp}",
            f"สถานะ: {status}",
        ]
        if admin_id is not None:
            lines.append(f"แอดมิน: <@{admin_id}> (`{admin_id}`)")
        if message_id is not None:
            lines.append(f"Message ID: `{message_id}`")
        if details:
            lines.append(f"รายละเอียด: {details}")
        if exc is not None:
            lines.append(f"Exception: `{type(exc).__name__}`")
        head = self._redact("\n".join(lines))

        if exc is None:
            return head[:DISCORD_MAX_LENGTH]

        # ใส่ท้าย traceback ให้พอดีขีดจำกัด 2000 ตัวอักษร (ฉบับเต็มอยู่ในไฟล์ log)
        tb = self._redact("".join(traceback.format_exception(type(exc), exc, exc.__traceback__)))
        room = DISCORD_MAX_LENGTH - len(head) - len("\n```\n\n```") - len("…\n")
        if room <= 0:
            return head[:DISCORD_MAX_LENGTH]
        if len(tb) > room:
            tb = "…\n" + tb[-room:]
        return f"{head}\n```\n{tb}\n```"

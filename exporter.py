"""ส่งออกคำสั่งซื้อจาก SQLite เป็นไฟล์ Excel ผ่าน /export_orders"""

import asyncio
from datetime import date, datetime
from pathlib import Path

import discord
from discord import app_commands
from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

import config
from bot_logging import Event, EventLogger
from database import DatabaseError, fetch_all_orders
from order_utils import TZ, now_bangkok
from orders import has_admin_role

SHEET_TITLE = "คำสั่งซื้อ"

# (หัวคอลัมน์, คีย์ใน SQLite, ชนิดข้อมูล, ความกว้าง)
COLUMNS = (
    ("เลขที่", "id", "int", 8),
    ("วันที่สร้าง", "created_at", "datetime", 18),
    ("วันที่ซื้อ", "purchase_date", "date", 13),
    ("สินค้า", "product_name", "text", 28),
    ("ระยะเวลาแพ็กเกจ (วัน)", "package_days", "int", 20),
    ("จำนวนวันคงเหลือ (วัน)", "remaining_days", "int", 20),
    ("วันหมดอายุ", "expiry_date", "date", 13),
    ("ราคา (บาท)", "price", "price", 12),
    ("วิธีชำระเงิน", "payment_method", "text", 18),
    # Discord ID เก็บเป็นข้อความ เพราะ Excel เก็บตัวเลขได้แม่นยำแค่ 15 หลัก
    ("Discord ID ลูกค้า", "customer_id", "text", 22),
    ("Discord ID แอดมิน", "admin_id", "text", 22),
    ("Message ID ประกาศ", "announcement_message_id", "text", 22),
)

NUMBER_FORMATS = {
    "datetime": "DD/MM/YYYY HH:MM",
    "date": "DD/MM/YYYY",
    "price": "#,##0",
    "int": "0",
}


class ExportError(Exception):
    """ส่งออกไม่สำเร็จ ข้อความเข้าใจได้อยู่ใน str(e)"""


def _cell_value(kind: str, value):
    if kind == "datetime":
        # Excel ไม่รองรับเขตเวลา แปลงเป็นเวลากรุงเทพฯ แล้วตัดเขตเวลาออก
        return datetime.fromisoformat(value).astimezone(TZ).replace(tzinfo=None)
    if kind == "date":
        return date.fromisoformat(value)
    if kind == "text":
        return str(value)
    return value


def build_workbook(orders: list[dict]) -> Workbook:
    wb = Workbook()
    ws = wb.active
    ws.title = SHEET_TITLE
    ws.append([header for header, *_ in COLUMNS])
    for cell in ws[1]:
        cell.font = Font(bold=True)

    for row_index, order in enumerate(orders, start=2):
        for col_index, (_, key, kind, _) in enumerate(COLUMNS, start=1):
            cell = ws.cell(row=row_index, column=col_index, value=_cell_value(kind, order[key]))
            if kind == "text":
                # กันข้อความที่ขึ้นต้นด้วย = ถูกตีความเป็นสูตร Excel
                cell.data_type = "s"
            elif kind in NUMBER_FORMATS:
                cell.number_format = NUMBER_FORMATS[kind]

    for col_index, (*_, width) in enumerate(COLUMNS, start=1):
        ws.column_dimensions[get_column_letter(col_index)].width = width
    ws.freeze_panes = "A2"
    return wb


def export_orders(db_path: Path, export_dir: Path, now: datetime) -> tuple[Path, int]:
    """อ่านคำสั่งซื้อทั้งหมดแล้วบันทึกเป็นไฟล์ .xlsx คืน (path, จำนวนรายการ)"""
    try:
        orders = fetch_all_orders(db_path)
    except DatabaseError as e:
        raise ExportError(f"อ่านฐานข้อมูลไม่สำเร็จ: {e}") from e

    path = Path(export_dir) / f"orders_{now.strftime('%Y%m%d_%H%M%S')}.xlsx"
    try:
        Path(export_dir).mkdir(parents=True, exist_ok=True)
        build_workbook(orders).save(path)
    except OSError as e:
        path.unlink(missing_ok=True)
        raise ExportError(f"บันทึกไฟล์ Excel ไม่สำเร็จ ({type(e).__name__})") from e
    except Exception as e:
        path.unlink(missing_ok=True)
        raise ExportError(f"สร้างไฟล์ Excel ไม่สำเร็จ ({type(e).__name__})") from e
    return path, len(orders)


class ExportCommand:
    def __init__(self, events: EventLogger, db_path: Path = config.DB_PATH, export_dir: Path = config.EXPORT_DIR):
        self.events = events
        self.db_path = db_path
        self.export_dir = export_dir

    def register(self, tree: app_commands.CommandTree, guild: discord.abc.Snowflake | None) -> None:
        @tree.command(name="export_orders", description="ส่งออกคำสั่งซื้อทั้งหมดเป็นไฟล์ Excel", guild=guild)
        @app_commands.guild_only()
        async def export_command(interaction: discord.Interaction):
            await self.run(interaction)

    async def run(self, interaction: discord.Interaction) -> None:
        admin_id = interaction.user.id
        if not has_admin_role(interaction.user):
            await interaction.response.send_message("❌ คุณไม่มีสิทธิ์ใช้คำสั่งนี้", ephemeral=True)
            await self.events.log(
                Event.PERMISSION_ERROR, status="ปฏิเสธ", admin_id=admin_id,
                details="ผู้ใช้ไม่มี Role ที่อนุญาตพยายามใช้ /export_orders",
            )
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            path, count = await asyncio.to_thread(export_orders, self.db_path, self.export_dir, now_bangkok())
        except Exception as e:
            reason = str(e) if isinstance(e, ExportError) else f"ข้อผิดพลาดที่ไม่คาดคิด ({type(e).__name__})"
            await self.events.log(Event.EXPORT_FAILED, status="ล้มเหลว", admin_id=admin_id, details=reason, exc=e)
            await interaction.followup.send(f"❌ ส่งออก Excel ไม่สำเร็จ: {reason}", ephemeral=True)
            return

        try:
            await interaction.followup.send(
                f"✅ ส่งออกคำสั่งซื้อ {count:,} รายการ", file=discord.File(path), ephemeral=True
            )
        except discord.HTTPException as e:
            reason = f"สร้างไฟล์แล้วแต่แนบไฟล์ใน Discord ไม่สำเร็จ (HTTP {e.status})"
            await self.events.log(
                Event.EXPORT_FAILED, status="ล้มเหลว", admin_id=admin_id,
                details=f"{reason} | ไฟล์อยู่ที่ {path}", exc=e,
            )
            try:
                await interaction.followup.send(
                    f"⚠️ {reason}\nไฟล์ถูกบันทึกไว้ในเครื่องที่ `{path}`", ephemeral=True)
            except discord.HTTPException:
                pass
            return

        await self.events.log(
            Event.EXPORT_OK, status="สำเร็จ", admin_id=admin_id, details=f"{count} รายการ | ไฟล์ {path.name}"
        )

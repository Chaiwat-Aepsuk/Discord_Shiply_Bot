"""แก้ไขและลบคำสั่งซื้อที่บันทึกแล้ว: /edit_order และ /delete_order

ทั้งสองคำสั่งอ้างถึงคำสั่งซื้อด้วยเลขที่ (id ใน SQLite = คอลัมน์ "เลขที่" ใน Excel)
/edit_order ส่งประกาศใหม่ แก้ SQLite แล้วลบประกาศเดิม (ดู orders.save_edit)
/delete_order ลบแถวใน SQLite แล้วลบข้อความประกาศ ข้อมูลเดิมทั้งหมดถูกส่งเข้า Log ไว้เป็นหลักฐาน
Excel ไม่ต้องแก้ เพราะ /export_orders อ่านจาก SQLite ทุกครั้ง
"""

import asyncio
from datetime import date, datetime
from pathlib import Path

import discord
from discord import app_commands

import config
from bot_logging import Event, EventLogger
from database import DatabaseError, delete_order, fetch_order
from order_utils import format_date, format_datetime, format_price
from orders import (
    ChannelGetter,
    OrderFlow,
    OrderModal,
    announcement_url,
    delete_announcement,
    draft_from_order,
    has_admin_role,
)


def describe_order(order: dict) -> str:
    """ข้อมูลทุกช่องของคำสั่งซื้อ บรรทัดเดียว ใช้เป็นหลักฐานใน Log"""
    return (
        f"order_id={order['id']}; สินค้า={order['product_name']}; แพ็กเกจ={order['package_days']} วัน; "
        f"คงเหลือ={order['remaining_days']} วัน; ซื้อ={format_date(date.fromisoformat(order['purchase_date']))}; "
        f"หมดอายุ={format_date(date.fromisoformat(order['expiry_date']))}; ราคา={order['price']} บาท; "
        f"ชำระ={order['payment_method']}; ลูกค้า={order['customer_id']}; ผู้บันทึก={order['admin_id']}; "
        f"สร้าง={format_datetime(datetime.fromisoformat(order['created_at']))}; "
        f"message_id={order['announcement_message_id']}"
    )


def build_delete_confirm(order: dict) -> discord.Embed:
    embed = discord.Embed(title=f"🗑️ ลบคำสั่งซื้อ #{order['id']} ?", color=discord.Color.red())
    lines = [
        f"**สินค้า:** {order['product_name']}",
        f"**แพ็กเกจ:** {order['package_days']:,} วัน · **ราคา:** {format_price(order['price'])}"
        f" · **ชำระผ่าน:** {order['payment_method']}",
        f"**วันที่ซื้อ:** {format_date(date.fromisoformat(order['purchase_date']))}"
        f" · **หมดอายุ:** {format_date(date.fromisoformat(order['expiry_date']))}",
        f"**ลูกค้า:** <@{order['customer_id']}> · **ผู้บันทึก:** <@{order['admin_id']}>",
        f"**ประกาศ:** {announcement_url(order['announcement_message_id'])}",
    ]
    embed.description = "\n".join(lines)
    embed.set_footer(text="ลบแล้วกู้คืนไม่ได้ (ข้อมูลเดิมจะถูกบันทึกในช่อง Log) · ข้อความประกาศจะถูกลบด้วย")
    return embed


async def delete_saved_order(
    order: dict, get_channel: ChannelGetter, db_path: Path, events: EventLogger, admin_id: int,
) -> str:
    """ลบจาก SQLite ก่อน แล้วจึงลบประกาศ คืนข้อความที่จะแสดงให้แอดมิน"""
    order_id, message_id = order["id"], order["announcement_message_id"]

    # 1. ลบจาก SQLite ถ้าไม่สำเร็จ หยุดทันที ไม่แตะประกาศ
    try:
        await asyncio.to_thread(delete_order, db_path, order_id)
    except Exception as e:
        reason = str(e) if isinstance(e, DatabaseError) else f"ข้อผิดพลาดที่ไม่คาดคิด ({type(e).__name__})"
        await events.log(
            Event.DB_FAILED, status="ลบคำสั่งซื้อไม่สำเร็จ", admin_id=admin_id, message_id=message_id,
            details=f"order_id={order_id}; {reason}", exc=e,
        )
        return f"❌ ลบคำสั่งซื้อ #{order_id} ไม่สำเร็จ: {reason}\nข้อมูลและประกาศยังอยู่ครบ"

    # 2. หลักฐานข้อมูลเดิม
    await events.log(
        Event.ORDER_DELETED, status="ลบจากฐานข้อมูลแล้ว", admin_id=admin_id, message_id=message_id,
        details=f"ข้อมูลเดิม: {describe_order(order)}",
    )

    # 3. ลบประกาศ
    announce = await delete_announcement(get_channel, message_id, events, admin_id, order_id)
    return f"✅ ลบคำสั่งซื้อ #{order_id} ออกจากฐานข้อมูลแล้ว\n{announce}"


class OrderAdminCommands:
    """ลงทะเบียน /edit_order และ /delete_order ใช้ OrderFlow เดียวกับ /order"""

    def __init__(self, flow: OrderFlow):
        self.flow = flow

    def register(self, tree: app_commands.CommandTree, guild: discord.abc.Snowflake | None) -> None:
        @tree.command(name="edit_order", description="แก้ไขคำสั่งซื้อที่บันทึกแล้ว (แก้เฉพาะฐานข้อมูล)", guild=guild)
        @app_commands.guild_only()
        @app_commands.describe(order_id="เลขที่คำสั่งซื้อ (#) ดูได้จากข้อความหลังบันทึกหรือคอลัมน์ 'เลขที่' ใน Excel")
        async def edit_command(interaction: discord.Interaction, order_id: app_commands.Range[int, 1]):
            await self.edit(interaction, order_id)

        @tree.command(name="delete_order", description="ลบคำสั่งซื้อและข้อความประกาศ", guild=guild)
        @app_commands.guild_only()
        @app_commands.describe(order_id="เลขที่คำสั่งซื้อ (#) ดูได้จากข้อความหลังบันทึกหรือคอลัมน์ 'เลขที่' ใน Excel")
        async def delete_command(interaction: discord.Interaction, order_id: app_commands.Range[int, 1]):
            await self.delete(interaction, order_id)

    async def _load(self, interaction: discord.Interaction, order_id: int, command: str) -> dict | None:
        """ตรวจสิทธิ์และอ่านคำสั่งซื้อ ถ้าใช้ต่อไม่ได้จะตอบผู้ใช้แล้วคืน None"""
        events = self.flow.events
        if not has_admin_role(interaction.user):
            await interaction.response.send_message("❌ คุณไม่มีสิทธิ์ใช้คำสั่งนี้", ephemeral=True)
            await events.log(Event.PERMISSION_ERROR, status="ปฏิเสธ", admin_id=interaction.user.id,
                             details=f"ผู้ใช้ไม่มี Role ที่อนุญาตพยายามใช้ /{command}")
            return None
        try:
            order = await asyncio.to_thread(fetch_order, self.flow.db_path, order_id)
        except DatabaseError as e:
            await interaction.response.send_message(f"❌ อ่านฐานข้อมูลไม่สำเร็จ: {e}", ephemeral=True)
            await events.log(Event.DB_FAILED, status=f"อ่านคำสั่งซื้อ #{order_id} ไม่สำเร็จ",
                             admin_id=interaction.user.id, exc=e)
            return None
        if order is None:
            await interaction.response.send_message(f"❌ ไม่พบคำสั่งซื้อเลขที่ #{order_id}", ephemeral=True)
            return None
        return order

    async def edit(self, interaction: discord.Interaction, order_id: int) -> None:
        order = await self._load(interaction, order_id, "edit_order")
        if order is None:
            return
        draft = draft_from_order(order, interaction.user.id)
        await interaction.response.send_modal(OrderModal(self.flow, draft))
        await self.flow.events.log(Event.ORDER_EDIT, status=f"เปิดฟอร์มแก้ไขคำสั่งซื้อ #{order_id}",
                                   admin_id=interaction.user.id, message_id=order["announcement_message_id"])

    async def delete(self, interaction: discord.Interaction, order_id: int) -> None:
        order = await self._load(interaction, order_id, "delete_order")
        if order is None:
            return
        view = DeleteConfirmView(self.flow, order, interaction.user.id)
        await interaction.response.send_message(
            "ตรวจสอบให้แน่ใจว่าเป็นรายการที่ต้องการลบ", embed=build_delete_confirm(order), view=view,
            ephemeral=True, allowed_mentions=discord.AllowedMentions.none(),
        )
        view.interaction = interaction


class DeleteConfirmView(discord.ui.View):
    def __init__(self, flow: OrderFlow, order: dict, admin_id: int):
        super().__init__(timeout=config.VIEW_TIMEOUT_SECONDS)
        self.flow = flow
        self.order = order
        self.admin_id = admin_id
        self.interaction: discord.Interaction | None = None  # ใช้แก้ข้อความตอนหมดเวลา

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.admin_id:
            await interaction.response.send_message("รายการนี้เป็นของแอดมินคนอื่น", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="🗑️ ยืนยันลบ", style=discord.ButtonStyle.danger)
    async def yes(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()  # กันกดซ้ำ
        await interaction.response.edit_message(content="⏳ กำลังลบ...", embed=None, view=None)
        text = await delete_saved_order(self.order, self.flow.get_announce_channel, self.flow.db_path,
                                        self.flow.events, self.admin_id)
        await interaction.edit_original_response(content=text)

    @discord.ui.button(label="ยกเลิก", style=discord.ButtonStyle.secondary)
    async def no(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await interaction.response.edit_message(
            content=f"🚫 ยกเลิกแล้ว คำสั่งซื้อ #{self.order['id']} ไม่ถูกลบ", embed=None, view=None)

    async def on_timeout(self) -> None:
        if self.interaction is None:
            return
        try:
            await self.interaction.edit_original_response(
                content=f"⏱️ หมดเวลา คำสั่งซื้อ #{self.order['id']} ไม่ถูกลบ", embed=None, view=None)
        except discord.HTTPException:
            pass

    async def on_error(self, interaction: discord.Interaction, error: Exception, item) -> None:
        await self.flow.events.log(Event.UNEXPECTED_ERROR, status="ล้มเหลว", admin_id=self.admin_id,
                                   details=f"ปุ่มลบคำสั่งซื้อ #{self.order['id']}", exc=error)
        message = "❌ เกิดข้อผิดพลาด รายละเอียดถูกบันทึกใน Log แล้ว"
        try:
            if interaction.response.is_done():
                await interaction.followup.send(message, ephemeral=True)
            else:
                await interaction.response.send_message(message, ephemeral=True)
        except discord.HTTPException:
            pass

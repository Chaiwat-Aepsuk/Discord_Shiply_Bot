"""เริ่มต้น Heaven Shop Bot และลงทะเบียน Slash Commands

รัน: .venv\\Scripts\\python.exe main.py
"""

import asyncio
import logging
import sys
from pathlib import Path

import discord
from discord import app_commands

import config
from bot_logging import TO_FILE, Event, EventLogger, Redactor, setup_local_logging
from config_check import check_all
from database import DatabaseError, init_db
from exporter import ExportCommand
from keyword_responder import KeywordResponder
from order_admin import OrderAdminCommands
from orders import OrderFlow
from products import PRODUCTS

# สิทธิ์ที่บอทต้องมีในแต่ละช่อง
REQUIRED_PERMISSIONS = {
    "ORDER_CHANNEL_ID": ("view_channel", "send_messages", "embed_links"),
    "LOG_CHANNEL_ID": ("view_channel", "send_messages"),
}

READY_TIMEOUT_SECONDS = 60

PERMISSION_NAMES = {
    "view_channel": "View Channel",
    "send_messages": "Send Messages",
    "embed_links": "Embed Links",
}


LOCK_FILE_NAME = "bot.lock"


def acquire_single_instance_lock(lock_path: Path):
    """ล็อกไฟล์ไว้ตลอดอายุโปรเซส คืน None ถ้ามีบอทอีกตัวถือล็อกอยู่

    ระบบปฏิบัติการปลดล็อกให้เองเมื่อโปรเซสจบ (รวมถึงตอนแครช) จึงไม่มีล็อกค้าง
    """
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(lock_path, "a+")
    try:
        if sys.platform == "win32":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle


def missing_permissions(permissions: discord.Permissions, required: tuple[str, ...]) -> list[str]:
    return [PERMISSION_NAMES[name] for name in required if not getattr(permissions, name)]


class HeavenShopBot(discord.Client):
    def __init__(self, events: EventLogger, logger: logging.Logger):
        intents = discord.Intents.default()
        intents.message_content = True  # ใช้ตรวจคีย์เวิร์ด
        intents.members = True          # ใช้ตรวจว่าลูกค้าอยู่ในเซิร์ฟเวอร์
        super().__init__(intents=intents)
        self.events = events
        self.logger = logger
        self.tree = app_commands.CommandTree(self)
        self.tree.on_error = self.on_app_command_error
        self.guild_object = discord.Object(id=config.GUILD_ID) if config.GUILD_ID else None
        self.responder = KeywordResponder(
            config.KEYWORDS_FILE, events, config.LOG_CHANNEL_ID, config.KEYWORD_COOLDOWN_SECONDS
        )
        order_flow = OrderFlow(self, events)
        order_flow.register(self.tree, self.guild_object)
        OrderAdminCommands(order_flow).register(self.tree, self.guild_object)
        ExportCommand(events).register(self.tree, self.guild_object)
        self._ready_once = False

    async def setup_hook(self) -> None:
        synced = await self.tree.sync(guild=self.guild_object)
        scope = f"เซิร์ฟเวอร์ {config.GUILD_ID}" if self.guild_object else "global"
        self.logger.info("ลงทะเบียน Slash Command %d คำสั่ง (%s): %s",
                         len(synced), scope, ", ".join(f"/{c.name}" for c in synced))
        self.loop.create_task(self._warn_if_not_ready())

    async def _warn_if_not_ready(self) -> None:
        # ถ้าไม่ได้เปิด Message Content Intent ใน Developer Portal
        # Discord จะตัดการเชื่อมต่อซ้ำๆ โดยไม่แจ้ง error ที่ชัดเจน
        await asyncio.sleep(READY_TIMEOUT_SECONDS)
        if not self._ready_once:
            self.logger.error(
                "%s: บอทยังเชื่อมต่อไม่สำเร็จหลัง %d วินาที ตรวจว่าเปิด Message Content Intent และ "
                "Server Members Intent ใน Developer Portal > Bot > Privileged Gateway Intents แล้ว",
                Event.CONFIG_ERROR.label, READY_TIMEOUT_SECONDS, extra=TO_FILE,
            )

    async def on_ready(self) -> None:
        # on_ready อาจถูกเรียกซ้ำเมื่อเชื่อมต่อใหม่
        if self._ready_once:
            return
        self._ready_once = True
        self.logger.info("เข้าสู่ระบบเป็น %s (ID %s)", self.user, self.user.id)

        problems = await self._check_channels()
        if not problems:
            await self.events.log(Event.BOT_READY, status="พร้อมใช้งาน", details=f"บอท {self.user}")
        for event, text in problems:
            await self.events.log(event, status="ต้องแก้ไข", details=text)

    async def _check_channels(self) -> list[tuple[Event, str]]:
        problems = []
        guild = self.get_guild(config.GUILD_ID) if config.GUILD_ID else None
        if config.GUILD_ID and guild is None:
            problems.append((Event.CONFIG_ERROR, f"บอทไม่ได้อยู่ในเซิร์ฟเวอร์ GUILD_ID {config.GUILD_ID}"))

        for name, required in REQUIRED_PERMISSIONS.items():
            channel_id = getattr(config, name)
            channel = self.get_channel(channel_id)
            if channel is None:
                problems.append((Event.CONFIG_ERROR, f"ไม่พบช่อง {name} ({channel_id}) หรือบอทมองไม่เห็น"))
                continue
            if guild is not None and channel.guild.id != guild.id:
                problems.append((Event.CONFIG_ERROR, f"ช่อง {name} ไม่ได้อยู่ในเซิร์ฟเวอร์ GUILD_ID"))
            missing = missing_permissions(channel.permissions_for(channel.guild.me), required)
            if missing:
                problems.append((Event.PERMISSION_ERROR, f"บอทขาดสิทธิ์ในช่อง {name}: {', '.join(missing)}"))
            elif name == "LOG_CHANNEL_ID":
                self.events.send_to_discord = self._make_log_sender(channel)
        return problems

    @staticmethod
    def _make_log_sender(channel):
        async def send(content: str) -> None:
            await channel.send(content, allowed_mentions=discord.AllowedMentions.none())
        return send

    async def on_message(self, message: discord.Message) -> None:
        await self.responder.on_message(message)

    async def on_app_command_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError):
        await self.events.log(
            Event.UNEXPECTED_ERROR, status="ล้มเหลว", admin_id=interaction.user.id,
            details=f"คำสั่ง /{interaction.command.name if interaction.command else '?'}", exc=error,
        )
        message = "❌ เกิดข้อผิดพลาด รายละเอียดถูกบันทึกใน Log แล้ว"
        try:
            if interaction.response.is_done():
                await interaction.followup.send(message, ephemeral=True)
            else:
                await interaction.response.send_message(message, ephemeral=True)
        except discord.HTTPException:
            pass


def main() -> int:
    token = config.get_token()
    redactor = Redactor([token])
    logger = setup_local_logging(config.LOG_DIR, redactor)

    # ส่ง log ของ discord.py เข้าไฟล์และ terminal เดียวกัน (ผ่านการปิดบัง Token)
    discord_logger = logging.getLogger("discord")
    discord_logger.setLevel(logging.INFO)
    for handler in logger.handlers:
        discord_logger.addHandler(handler)

    # เปิดบอทซ้อน 2 ตัวจะแย่งกันตอบ ทำให้เกิด "Unknown interaction" และตอบคีย์เวิร์ดซ้ำ
    lock = acquire_single_instance_lock(config.DATA_DIR / LOCK_FILE_NAME)  # ต้องเก็บตัวแปรไว้จนบอทปิด
    if lock is None:
        logger.error("มีบอทอีกตัวเปิดอยู่แล้วบนเครื่องนี้ ปิดตัวเก่าก่อนแล้วค่อยเปิดใหม่", extra=TO_FILE)
        return 1

    problems = check_all(config, PRODUCTS)
    if problems:
        logger.error("%s: พบปัญหา %d ข้อ บอทจะไม่เริ่มทำงาน", Event.CONFIG_ERROR.label, len(problems), extra=TO_FILE)
        for problem in problems:
            logger.error("- %s", problem, extra=TO_FILE)
        return 1

    try:
        init_db(config.DB_PATH)
    except DatabaseError as e:
        logger.error("%s: %s (%s)", Event.CONFIG_ERROR.label, e, config.DB_PATH, exc_info=e, extra=TO_FILE)
        return 1

    events = EventLogger(logger, redactor)
    bot = HeavenShopBot(events, logger)
    try:
        bot.run(token, log_handler=None)
    except discord.LoginFailure:
        logger.error("เข้าสู่ระบบไม่สำเร็จ: DISCORD_TOKEN ใน .env ไม่ถูกต้อง", extra=TO_FILE)
        return 1
    except discord.PrivilegedIntentsRequired:
        logger.error(
            "Discord ปฏิเสธการเชื่อมต่อ: ต้องเปิด Message Content Intent และ Server Members Intent "
            "ใน Developer Portal > Bot > Privileged Gateway Intents",
            extra=TO_FILE,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""ตอบกลับอัตโนมัติเมื่อข้อความมีคีย์เวิร์ดที่กำหนดใน keywords.json

- ไม่สนตัวพิมพ์เล็ก/ใหญ่ ตรวจแบบ contains
- หลายคีย์เวิร์ดตรงกัน ตอบเฉพาะ priority เลขน้อยที่สุด (เท่ากันใช้อันที่อยู่ก่อนในไฟล์)
- ทำงานทุกช่องในเซิร์ฟเวอร์ ยกเว้นช่อง Log และไม่ทำงานใน DM
- ไม่ตอบข้อความจากบอทหรือ webhook
- คีย์เวิร์ดเดิมในช่องเดิมตอบได้ 1 ครั้งต่อ KEYWORD_COOLDOWN_SECONDS
"""

import time
from collections.abc import Callable
from pathlib import Path

import discord

from bot_logging import Event, EventLogger
from config_check import load_keywords, parse_color


DEFAULT_COLOR = 0x5865F2  # สีน้ำเงิน Discord ใช้เมื่อไม่ได้กำหนด color


def build_reply_embed(entry: dict) -> discord.Embed:
    """ข้อความตอบกลับทั้งหมดอยู่ใน Embed เดียว: ข้อความ → รูป → ข้อความท้าย"""
    color = parse_color(entry["color"]) if entry.get("color") else DEFAULT_COLOR
    embed = discord.Embed(description=entry.get("reply") or None, color=color)
    if entry.get("image_url"):
        embed.set_image(url=entry["image_url"])
    if entry.get("footer"):
        embed.set_footer(text=entry["footer"])
    return embed


class KeywordResponder:
    def __init__(
        self,
        keywords_file: Path,
        events: EventLogger,
        log_channel_id: int,
        cooldown_seconds: int,
        clock: Callable[[], float] = time.monotonic,
    ):
        # อ่านไฟล์ตอนเริ่มบอท ถ้าไฟล์ผิดจะ raise KeywordConfigError ให้ main แจ้งปัญหา
        self.entries = load_keywords(keywords_file)
        self.events = events
        self.log_channel_id = log_channel_id
        self.cooldown_seconds = cooldown_seconds
        self._clock = clock
        self._last_reply: dict[tuple[int, str], float] = {}

    def match(self, text: str) -> dict | None:
        lowered = text.casefold()
        for entry in self.entries:  # เรียงตาม priority แล้ว
            if entry["keyword"].strip().casefold() in lowered:
                return entry
        return None

    def should_handle(self, message: discord.Message) -> bool:
        if message.author.bot or message.webhook_id is not None:
            return False
        if message.guild is None:
            return False
        channel = message.channel
        if channel.id == self.log_channel_id or getattr(channel, "parent_id", None) == self.log_channel_id:
            return False
        return bool(message.content)

    def _cooldown_ok(self, channel_id: int, keyword: str) -> bool:
        key = (channel_id, keyword)
        now = self._clock()
        last = self._last_reply.get(key)
        if last is not None and now - last < self.cooldown_seconds:
            return False
        self._last_reply[key] = now
        return True

    async def on_message(self, message: discord.Message) -> bool:
        """คืน True ถ้าส่งคำตอบสำเร็จ"""
        if not self.should_handle(message):
            return False
        entry = self.match(message.content)
        if entry is None or not self._cooldown_ok(message.channel.id, entry["keyword"]):
            return False

        try:
            await message.reply(
                embed=build_reply_embed(entry),
                mention_author=False,
                allowed_mentions=discord.AllowedMentions.none(),
            )
            return True
        except Exception as e:
            event = Event.PERMISSION_ERROR if isinstance(e, discord.Forbidden) else Event.UNEXPECTED_ERROR
            await self.events.log(
                event, status="ตอบกลับคีย์เวิร์ดไม่สำเร็จ",
                details=f"คีย์เวิร์ด {entry['keyword']!r} ในช่อง {message.channel.id}", exc=e,
            )
            return False

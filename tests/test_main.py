"""ระยะ 8: main.py (ส่วนที่ทดสอบได้โดยไม่ต้องเชื่อมต่อ Discord)"""

import asyncio

import discord

import main


def test_missing_permissions_reports_readable_names():
    perms = discord.Permissions(view_channel=True, send_messages=False, embed_links=False)
    assert main.missing_permissions(perms, main.REQUIRED_PERMISSIONS["ORDER_CHANNEL_ID"]) == \
        ["Send Messages", "Embed Links"]


def test_full_permissions_ok():
    perms = discord.Permissions(view_channel=True, send_messages=True, embed_links=True)
    for required in main.REQUIRED_PERMISSIONS.values():
        assert main.missing_permissions(perms, required) == []


def test_second_instance_cannot_take_lock(tmp_path):
    path = tmp_path / "data" / "bot.lock"
    first = main.acquire_single_instance_lock(path)
    try:
        assert first is not None
        assert main.acquire_single_instance_lock(path) is None
    finally:
        first.close()


def test_lock_is_free_again_after_first_instance_exits(tmp_path):
    path = tmp_path / "bot.lock"
    main.acquire_single_instance_lock(path).close()
    again = main.acquire_single_instance_lock(path)
    assert again is not None
    again.close()


def test_bot_registers_both_commands_for_guild():
    async def build():
        bot = main.HeavenShopBot(events=None, logger=None)
        try:
            return bot
        finally:
            await bot.close()

    bot = asyncio.run(build())
    names = sorted(c.name for c in bot.tree.get_commands(guild=bot.guild_object))
    assert names == ["delete_order", "edit_order", "export_orders", "order"]
    assert bot.intents.message_content and bot.intents.members

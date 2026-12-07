import os
import discord
from discord import app_commands
from discord.ext import commands
from database import init_db

intents = discord.Intents.default()
intents.message_content = True
intents.members = True
intents.reactions = True


class DiscordBot(commands.Bot):
    def __init__(self):
        super().__init__(command_prefix=".", intents=intents)

    async def setup_hook(self):
        init_db()
        cogs_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cogs")
        for filename in sorted(os.listdir(cogs_dir)):
            if filename.endswith(".py") and not filename.startswith("_"):
                ext_name = f"cogs.{filename[:-3]}"
                await self.load_extension(ext_name)
                print(f"已載入模組：{ext_name}")

        @self.tree.error
        async def on_app_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
            if isinstance(error, (app_commands.MissingPermissions, app_commands.CheckFailure)):
                msg = "<a:rivory_cross:1574809561204916264> 你沒有權限使用這個指令（需要管理員或團內管理員權限）。"
            else:
                msg = f"<a:rivory_cross:1574809561204916264> 發生錯誤：{error}"

            if interaction.response.is_done():
                await interaction.followup.send(msg, ephemeral=True)
            else:
                await interaction.response.send_message(msg, ephemeral=True)


bot = DiscordBot()

import asyncio
from pathlib import Path


def _load_env_token() -> str:
    env_path = Path(__file__).resolve().parent / ".env"
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if not s or s.startswith("#") or "=" not in s:
                continue
            k, v = s.split("=", 1)
            if k.strip() == "DISCORD_TOKEN":
                val = v.strip().strip('"').strip("'")
                if val:
                    os.environ.setdefault("DISCORD_TOKEN", val)
                    return val
    return os.environ.get("DISCORD_TOKEN", "").strip()


async def _run_bot():
    token = _load_env_token()
    if not token:
        print("[wo-bot] 找不到 DISCORD_TOKEN，請先在 ~/Desktop/wo-bot/.env 設定。")
        return
    async with bot:
        await bot.login(token)
        synced = await bot.tree.sync()
        print(f"[wo-bot] 斜線指令已同步，共 {len(synced)} 條指令")
        await bot.connect(reconnect=True)


if __name__ == "__main__":
    try:
        asyncio.run(_run_bot())
    except (KeyboardInterrupt, asyncio.CancelledError):
        print("\n[wo-bot] 已關閉。")

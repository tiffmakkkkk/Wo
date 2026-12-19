import time
import discord
from discord import app_commands
from discord.ext import commands
from database import DEFAULT_EMBED_COLOR, is_bot_admin, now_hk_str

TICK_EMOJI = "<a:rivory_tick:1580161845518536824>"
CROSS_EMOJI = "<a:rivory_cross:1580161520191672433>"
WARN_EMOJI = "<a:warn:1580161540601151538>"


class AdminCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._start_ts = time.monotonic()

    @app_commands.command(name="同步指令", description="立即重新同步本伺服器或全域斜線指令（管理員專用）")
    @app_commands.describe(範圍="選擇同步至當前伺服器或全域")
    @app_commands.choices(
        範圍=[
            app_commands.Choice(name="當前伺服器（即時生效）", value="guild"),
            app_commands.Choice(name="全域同步", value="global"),
        ]
    )
    @is_bot_admin()
    async def sync_commands(
        self,
        interaction: discord.Interaction,
        範圍: app_commands.Choice[str] = None,
    ):
        await interaction.response.defer(ephemeral=True)
        scope = 範圍.value if 範圍 else "guild"
        if scope == "guild" and interaction.guild:
            self.bot.tree.copy_global_to(guild=interaction.guild)
            synced = await self.bot.tree.sync(guild=interaction.guild)
            await interaction.followup.send(
                f"{TICK_EMOJI} 已同步 **`{len(synced)}`** 個斜線指令至 **{interaction.guild.name}**。",
                ephemeral=True,
            )
        else:
            synced = await self.bot.tree.sync()
            await interaction.followup.send(
                f"{TICK_EMOJI} 已同步 **`{len(synced)}`** 個全域斜線指令。",
                ephemeral=True,
            )

    @app_commands.command(name="重載模組", description="重新載入指定的 wo-* 模組檔案（管理員專用）")
    @app_commands.describe(模組檔名="例如 wo-birthday.py 或 wo-keyword.py")
    @is_bot_admin()
    async def reload_cog(self, interaction: discord.Interaction, 模組檔名: str):
        stem = 模組檔名.strip()
        if stem.endswith(".py"):
            stem = stem[:-3]
        if not stem.startswith("wo-"):
            stem = f"wo-{stem}"
        ext_name = f"cogs.{stem}"
        try:
            if ext_name in self.bot.extensions:
                await self.bot.reload_extension(ext_name)
            else:
                await self.bot.load_extension(ext_name)
            await interaction.response.send_message(
                f"{TICK_EMOJI} 已重新載入 `{ext_name}`。",
                ephemeral=True,
            )
        except Exception as e:
            await interaction.response.send_message(
                f"{CROSS_EMOJI} 重載 `{ext_name}` 失敗：{e}",
                ephemeral=True,
            )

    @app_commands.command(name="機器人狀態", description="查看 wo-bot 延遲、已載入模組與運行時間")
    async def status_info(self, interaction: discord.Interaction):
        latency_ms = round(self.bot.latency * 1000)
        uptime_sec = int(time.monotonic() - self._start_ts)
        hours, rem = divmod(uptime_sec, 3600)
        minutes, seconds = divmod(rem, 60)

        embed = discord.Embed(
            title="🤖 wo-bot 運行狀態",
            color=discord.Color.from_str(DEFAULT_EMBED_COLOR),
        )
        embed.add_field(name="API 延遲", value=f"**`{latency_ms}`** ms", inline=True)
        embed.add_field(name="已載入模組數", value=f"**`{len(self.bot.extensions)}`**", inline=True)
        embed.add_field(name="本次運行時間", value=f"`{hours}h {minutes}m {seconds}s`", inline=True)
        embed.set_footer(text=f"{now_hk_str()} (UTC+8)")
        await interaction.response.send_message(embed=embed, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(AdminCog(bot))

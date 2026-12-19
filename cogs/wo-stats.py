import time
import discord
from discord import app_commands
from discord.ext import commands, tasks
from database import DEFAULT_EMBED_COLOR, get_conn, is_bot_admin


class StatsCog(commands.Cog):
    # Discord 對同一個頻道改名大約限每 10 分鐘 2 次，超過會被限速、整個迴圈卡在那裡等。
    # 所以同一個頻道 5 分鐘內最多改一次；沒改到的，下一輪（5 分鐘一輪）會補上。
    COUNTER_EDIT_GAP = 300

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_load(self):
        with get_conn() as conn:
            self._ensure_counter_table(conn)
            conn.commit()
        if not self.member_counter_task.is_running():
            self.member_counter_task.start()

    async def cog_unload(self):
        if self.member_counter_task.is_running():
            self.member_counter_task.cancel()

    @tasks.loop(minutes=5)
    async def member_counter_task(self):
        for guild in self.bot.guilds:
            await self._sync_member_counters(guild)

    @member_counter_task.before_loop
    async def before_member_counter_task(self):
        await self.bot.wait_until_ready()

    @staticmethod
    def _ensure_counter_table(conn):
        cols = [r[1] for r in conn.execute("PRAGMA table_info(member_counter_settings)").fetchall()]
        if not cols:
            conn.execute(
                """
                CREATE TABLE member_counter_settings (
                    guild_id INTEGER NOT NULL,
                    stat_type TEXT NOT NULL DEFAULT 'all',
                    channel_id INTEGER NOT NULL,
                    name_template TEXT NOT NULL,
                    enabled INTEGER DEFAULT 1,
                    PRIMARY KEY (guild_id, stat_type)
                )
                """
            )
        elif "stat_type" not in cols:
            conn.execute("ALTER TABLE member_counter_settings RENAME TO member_counter_settings_legacy")
            conn.execute(
                """
                CREATE TABLE member_counter_settings (
                    guild_id INTEGER NOT NULL,
                    stat_type TEXT NOT NULL DEFAULT 'all',
                    channel_id INTEGER NOT NULL,
                    name_template TEXT NOT NULL,
                    enabled INTEGER DEFAULT 1,
                    PRIMARY KEY (guild_id, stat_type)
                )
                """
            )
            legacy_cols = [r[1] for r in conn.execute("PRAGMA table_info(member_counter_settings_legacy)").fetchall()]
            ch_c = next((c for c in legacy_cols if "channel" in c.lower()), None)
            tpl_c = next((c for c in legacy_cols if "template" in c.lower() or "name" in c.lower()), None)
            if ch_c:
                tpl_expr = f"COALESCE({tpl_c}, '全體成員 {{count}} 位')" if tpl_c else "'全體成員 {count} 位'"
                conn.execute(
                    f"""
                    INSERT OR IGNORE INTO member_counter_settings (guild_id, stat_type, channel_id, name_template, enabled)
                    SELECT guild_id, 'all', {ch_c}, {tpl_expr}, 1
                    FROM member_counter_settings_legacy
                    WHERE {ch_c} IS NOT NULL
                    """
                )

    @staticmethod
    def _calc_counter_value(guild: discord.Guild, stype: str) -> int:
        if stype == "humans":
            if guild.members:
                return sum(1 for m in guild.members if not m.bot)
            return max(0, guild.member_count or 0)
        if stype == "bots":
            if guild.members:
                return sum(1 for m in guild.members if m.bot)
            return 0
        return guild.member_count or len(guild.members)

    async def _sync_member_counters(self, guild: discord.Guild):
        me = guild.me
        if not me or not me.guild_permissions.manage_channels:
            return
        try:
            with get_conn() as conn:
                self._ensure_counter_table(conn)
                rows = conn.execute(
                    """
                    SELECT stat_type, channel_id, name_template, enabled
                    FROM member_counter_settings
                    WHERE guild_id = ?
                    """,
                    (guild.id,),
                ).fetchall()
                conn.commit()
        except Exception:
            return

        for stype, ch_id, tpl, enabled in rows:
            if not enabled:
                continue
            ch = guild.get_channel(ch_id)
            if ch is None:
                continue
            val = self._calc_counter_value(guild, stype)
            fmt = (tpl or "全體成員 {count} 位").strip()
            new_name = (fmt.replace("{count}", str(val)) if "{count}" in fmt else f"{fmt} {val}")[:100]
            if ch.name != new_name:
                last_edits = self.__dict__.setdefault("_counter_last_edit", {})
                now_ts = time.monotonic()
                if now_ts - last_edits.get(ch.id, -1e9) < self.COUNTER_EDIT_GAP:
                    continue
                last_edits[ch.id] = now_ts
                try:
                    await ch.edit(name=new_name, reason="自動同步伺服器人數與機器人統計")
                except (discord.Forbidden, discord.HTTPException):
                    pass

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        if member.guild:
            await self._sync_member_counters(member.guild)

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member):
        if member.guild:
            await self._sync_member_counters(member.guild)

    @app_commands.command(name="人數統計", description="設定或關閉全體成員、真人成員或機器人數量統計頻道（管理員專用）")
    @app_commands.describe(
        統計類型="選擇要統計全體成員、真人成員或機器人數量",
        頻道="要顯示統計數字的語音或文字頻道",
        名稱格式="頻道名稱格式，使用 {count} 代表數字（例如：機械 {count} 位）",
        啟用="是否啟用此統計頻道（選 False 可停用）",
    )
    @app_commands.choices(
        統計類型=[
            app_commands.Choice(name="全體成員（all）", value="all"),
            app_commands.Choice(name="真人成員（humans）", value="humans"),
            app_commands.Choice(name="機器人數量（bots）", value="bots"),
        ]
    )
    @is_bot_admin()
    async def member_counter_cmd(
        self,
        interaction: discord.Interaction,
        統計類型: app_commands.Choice[str],
        頻道: discord.abc.GuildChannel,
        名稱格式: str = None,
        啟用: bool = True,
    ):
        if not interaction.guild:
            return
        stype = 統計類型.value
        default_tpls = {
            "all": "全體成員 {count} 位",
            "humans": "真人成員 {count} 位",
            "bots": "機械成員 {count} 位",
        }
        tpl = (名稱格式 or default_tpls[stype]).strip()
        if "{count}" not in tpl:
            tpl = f"{tpl} {{count}}"

        with get_conn() as conn:
            self._ensure_counter_table(conn)
            conn.execute(
                """
                INSERT INTO member_counter_settings (guild_id, stat_type, channel_id, name_template, enabled)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(guild_id, stat_type) DO UPDATE SET
                    channel_id = excluded.channel_id,
                    name_template = excluded.name_template,
                    enabled = excluded.enabled
                """,
                (interaction.guild.id, stype, 頻道.id, tpl, 1 if 啟用 else 0),
            )
            conn.commit()

        val = self._calc_counter_value(interaction.guild, stype)
        new_name = tpl.replace("{count}", str(val))[:100]
        if 啟用 and interaction.guild.me and interaction.guild.me.guild_permissions.manage_channels:
            try:
                await 頻道.edit(name=new_name, reason="更新伺服器人數與機器人統計頻道")
            except (discord.Forbidden, discord.HTTPException):
                pass

        label_map = {"all": "全體成員", "humans": "真人成員", "bots": "機器人數量"}
        embed = discord.Embed(
            title="✅ 伺服器人數統計已更新",
            color=discord.Color.from_str(DEFAULT_EMBED_COLOR),
        )
        embed.add_field(name="統計類型", value=label_map.get(stype, stype), inline=True)
        embed.add_field(name="統計頻道", value=頻道.mention, inline=True)
        embed.add_field(name="目前數量", value=f"**`{val}`**", inline=True)
        embed.add_field(name="目前頻道名稱", value=f"`{new_name}`", inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(StatsCog(bot))

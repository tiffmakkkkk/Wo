import asyncio
import datetime
import discord
from discord import app_commands
from discord.ext import commands
from database import DEFAULT_EMBED_COLOR, HK_TZ, get_conn, is_bot_admin, now_hk_str


def _ensure_moderation_tables(conn):
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS punishment_settings (
            guild_id INTEGER PRIMARY KEY,
            channel_id INTEGER
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS punishments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER,
            record_code TEXT,
            user_id TEXT,
            user_name TEXT,
            punish_type TEXT,
            reason TEXT,
            punished_at TEXT,
            operator_id INTEGER,
            operator_name TEXT
        )
        """
    )


def _next_record_code(conn, guild_id: int) -> str:
    _ensure_moderation_tables(conn)
    row = conn.execute(
        "SELECT COUNT(*) FROM punishments WHERE guild_id = ?",
        (guild_id,),
    ).fetchone()
    seq = (row[0] if row else 0) + 1
    return f"#{seq:06d}"


async def send_punishment_notice(guild: discord.Guild, title: str, fields: list[tuple[str, str, bool]]):
    with get_conn() as conn:
        _ensure_moderation_tables(conn)
        row = conn.execute(
            "SELECT channel_id FROM punishment_settings WHERE guild_id = ?",
            (guild.id,),
        ).fetchone()
    if not row or not row[0]:
        return
    ch = guild.get_channel(row[0])
    if not isinstance(ch, discord.TextChannel):
        return
    embed = discord.Embed(title=title, color=discord.Color.from_str(DEFAULT_EMBED_COLOR))
    for name, val, inline in fields:
        embed.add_field(name=name, value=(val or "無")[:1024], inline=inline)
    embed.set_footer(text=f"{now_hk_str()} (UTC+8)")
    try:
        await ch.send(embed=embed)
    except (discord.Forbidden, discord.HTTPException):
        pass


class ModerationCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        with get_conn() as conn:
            _ensure_moderation_tables(conn)
            conn.commit()

    @app_commands.command(name="設定團內管理員", description="設定或移除無需管理員權限即可使用管理指令的成員或身份組（管理員專用）")
    @app_commands.describe(
        動作="新增或移除授權",
        成員="要授權或移除的成員",
        身份組="要授權或移除的身份組",
    )
    @app_commands.choices(
        動作=[
            app_commands.Choice(name="➕ 新增授權", value="add"),
            app_commands.Choice(name="➖ 移除授權", value="remove"),
        ]
    )
    @is_bot_admin()
    async def set_bot_admin(
        self,
        interaction: discord.Interaction,
        動作: app_commands.Choice[str],
        成員: discord.Member = None,
        身份組: discord.Role = None,
    ):
        if not interaction.guild:
            return
        if not 成員 and not 身份組:
            await interaction.response.send_message(
                "<a:rivory_cross:1574809561204916264> 請至少選擇一位成員或一個身份組。",
                ephemeral=True,
            )
            return

        targets = []
        if 成員:
            targets.append(("user", 成員.id, 成員.mention))
        if 身份組:
            targets.append(("role", 身份組.id, 身份組.mention))

        with get_conn() as conn:
            for t_type, t_id, _ in targets:
                if 動作.value == "add":
                    conn.execute(
                        "INSERT OR IGNORE INTO bot_admins (guild_id, target_type, target_id) VALUES (?, ?, ?)",
                        (interaction.guild.id, t_type, t_id),
                    )
                else:
                    conn.execute(
                        "DELETE FROM bot_admins WHERE guild_id = ? AND target_type = ? AND target_id = ?",
                        (interaction.guild.id, t_type, t_id),
                    )
            conn.commit()

        names = "、".join(m for _, _, m in targets)
        verb = "已新增授權給" if 動作.value == "add" else "已移除授權："
        await interaction.response.send_message(f"<a:rivory_tick:1574809294598053929> {verb}{names}", ephemeral=True)

    @app_commands.command(name="處罰信息頻道", description="設定或關閉停權、禁言、處罰與防炸通報頻道（管理員專用）")
    @app_commands.describe(頻道="接收通報的文字頻道（不填則關閉）")
    @is_bot_admin()
    async def set_punishment_channel(self, interaction: discord.Interaction, 頻道: discord.TextChannel = None):
        if not interaction.guild:
            return
        with get_conn() as conn:
            _ensure_moderation_tables(conn)
            conn.execute(
                """
                INSERT INTO punishment_settings (guild_id, channel_id) VALUES (?, ?)
                ON CONFLICT(guild_id) DO UPDATE SET channel_id = excluded.channel_id
                """,
                (interaction.guild.id, 頻道.id if 頻道 else None),
            )
            conn.commit()
        if 頻道:
            await interaction.response.send_message(
                f"<a:rivory_tick:1574809294598053929> 已設定處罰信息頻道為 {頻道.mention}。",
                ephemeral=True,
            )
        else:
            await interaction.response.send_message(
                "<a:rivory_tick:1574809294598053929> 已關閉處罰信息頻道。",
                ephemeral=True,
            )

    @app_commands.command(name="停權", description="輸入使用者 ID 與原因執行停權（管理員專用）")
    @app_commands.describe(使用者_id="目標使用者 ID", 原因="停權原因")
    @is_bot_admin()
    async def ban_user(self, interaction: discord.Interaction, 使用者_id: str, 原因: str):
        if not interaction.guild:
            return
        try:
            uid = int(使用者_id.strip())
        except ValueError:
            await interaction.response.send_message(
                "<a:rivory_cross:1574809561204916264> 使用者 ID 必須為純數字。",
                ephemeral=True,
            )
            return

        try:
            user = await self.bot.fetch_user(uid)
            await interaction.guild.ban(user, reason=原因, delete_message_seconds=86400)
        except Exception as e:
            await interaction.response.send_message(
                f"<a:rivory_cross:1574809561204916264> 停權失敗：{e}",
                ephemeral=True,
            )
            return

        with get_conn() as conn:
            code = _next_record_code(conn, interaction.guild.id)
            conn.execute(
                """
                INSERT INTO punishments (guild_id, record_code, user_id, user_name, punish_type, reason, punished_at, operator_id, operator_name)
                VALUES (?, ?, ?, ?, '停權', ?, ?, ?, ?)
                """,
                (
                    interaction.guild.id,
                    code,
                    str(uid),
                    user.name,
                    原因,
                    now_hk_str(),
                    interaction.user.id,
                    interaction.user.display_name,
                ),
            )
            conn.commit()

        await send_punishment_notice(
            interaction.guild,
            f"🔨 成員已停權（{code}）",
            [
                ("目標使用者", f"{user.mention} (`{uid}`)", True),
                ("執行人員", interaction.user.mention, True),
                ("原因", 原因, False),
            ],
        )
        await interaction.response.send_message(
            f"<a:rivory_tick:1574809294598053929> 已停權 `{user.name}` (`{uid}`)，紀錄編號 `{code}`。",
            ephemeral=True,
        )

    @app_commands.command(name="解除停權", description="輸入使用者 ID 與原因解除停權（管理員專用）")
    @app_commands.describe(使用者_id="目標使用者 ID", 原因="解除停權原因")
    @is_bot_admin()
    async def unban_user(self, interaction: discord.Interaction, 使用者_id: str, 原因: str):
        if not interaction.guild:
            return
        try:
            uid = int(使用者_id.strip())
        except ValueError:
            await interaction.response.send_message(
                "<a:rivory_cross:1574809561204916264> 使用者 ID 必須為純數字。",
                ephemeral=True,
            )
            return
        try:
            await interaction.guild.unban(discord.Object(id=uid), reason=原因)
        except Exception as e:
            await interaction.response.send_message(
                f"<a:rivory_cross:1574809561204916264> 解除停權失敗：{e}",
                ephemeral=True,
            )
            return

        await send_punishment_notice(
            interaction.guild,
            "🔓 成員已解除停權",
            [
                ("目標 ID", f"`{uid}`", True),
                ("執行人員", interaction.user.mention, True),
                ("原因", 原因, False),
            ],
        )
        await interaction.response.send_message(
            f"<a:rivory_tick:1574809294598053929> 已解除 `{uid}` 的停權。",
            ephemeral=True,
        )

    @app_commands.command(name="禁言", description="輸入使用者 ID 與分鐘數執行禁言（管理員專用）")
    @app_commands.describe(
        使用者_id="目標成員 ID",
        分鐘="禁言分鐘數（1 至 40320，填 0 解除）",
        原因="禁言原因",
    )
    @is_bot_admin()
    async def timeout_user(
        self,
        interaction: discord.Interaction,
        使用者_id: str,
        分鐘: app_commands.Range[int, 0, 40320],
        原因: str = "未填寫原因",
    ):
        if not interaction.guild:
            return
        try:
            uid = int(使用者_id.strip())
        except ValueError:
            await interaction.response.send_message(
                "<a:rivory_cross:1574809561204916264> 使用者 ID 必須為純數字。",
                ephemeral=True,
            )
            return
        member = interaction.guild.get_member(uid)
        if not member:
            try:
                member = await interaction.guild.fetch_member(uid)
            except Exception:
                member = None
        if not member:
            await interaction.response.send_message(
                "<a:rivory_cross:1574809561204916264> 找不到該伺服器成員。",
                ephemeral=True,
            )
            return

        until = None if 分鐘 == 0 else (datetime.datetime.now(HK_TZ) + datetime.timedelta(minutes=分鐘))
        try:
            await member.timeout(until, reason=原因)
        except Exception as e:
            await interaction.response.send_message(
                f"<a:rivory_cross:1574809561204916264> 禁言操作失敗：{e}",
                ephemeral=True,
            )
            return

        action_label = "解除禁言" if 分鐘 == 0 else f"禁言 {分鐘} 分鐘"
        with get_conn() as conn:
            code = _next_record_code(conn, interaction.guild.id)
            conn.execute(
                """
                INSERT INTO punishments (guild_id, record_code, user_id, user_name, punish_type, reason, punished_at, operator_id, operator_name)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    interaction.guild.id,
                    code,
                    str(uid),
                    member.name,
                    action_label,
                    原因,
                    now_hk_str(),
                    interaction.user.id,
                    interaction.user.display_name,
                ),
            )
            conn.commit()

        await send_punishment_notice(
            interaction.guild,
            f"🤐 {action_label}（{code}）",
            [
                ("目標成員", f"{member.mention} (`{uid}`)", True),
                ("執行人員", interaction.user.mention, True),
                ("原因", 原因, False),
            ],
        )
        await interaction.response.send_message(
            f"<a:rivory_tick:1574809294598053929> 已對 {member.mention} 執行「{action_label}」（`{code}`）。",
            ephemeral=True,
        )

    @app_commands.command(name="解除禁言", description="輸入使用者 ID 與原因解除成員禁言（管理員專用）")
    @app_commands.describe(使用者_id="目標成員 ID", 原因="解除禁言原因")
    @is_bot_admin()
    async def untimeout_user(self, interaction: discord.Interaction, 使用者_id: str, 原因: str = "解除禁言"):
        await self.timeout_user.callback(self, interaction, 使用者_id, 0, 原因)

    @app_commands.command(name="增加處罰記錄", description="登記處罰紀錄並產生專屬編號（管理員專用）")
    @app_commands.describe(成員="目標成員", 類型="處罰類型（例如：警告／口頭提醒／扣分）", 原因="處罰原因")
    @is_bot_admin()
    async def add_punishment_record(
        self,
        interaction: discord.Interaction,
        成員: discord.Member,
        類型: str,
        原因: str,
    ):
        if not interaction.guild:
            return
        with get_conn() as conn:
            code = _next_record_code(conn, interaction.guild.id)
            conn.execute(
                """
                INSERT INTO punishments (guild_id, record_code, user_id, user_name, punish_type, reason, punished_at, operator_id, operator_name)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    interaction.guild.id,
                    code,
                    str(成員.id),
                    成員.name,
                    類型.strip(),
                    原因.strip(),
                    now_hk_str(),
                    interaction.user.id,
                    interaction.user.display_name,
                ),
            )
            conn.commit()

        await send_punishment_notice(
            interaction.guild,
            f"📌 新增處罰紀錄（{code}）",
            [
                ("目標成員", f"{成員.mention} (`{成員.id}`)", True),
                ("類型", 類型.strip(), True),
                ("執行人員", interaction.user.mention, True),
                ("原因", 原因.strip(), False),
            ],
        )
        await interaction.response.send_message(
            f"<a:rivory_tick:1574809294598053929> 已登記處罰紀錄 `{code}`。",
            ephemeral=True,
        )

    @app_commands.command(name="查看處罰記錄", description="查詢成員所有處罰記錄")
    @app_commands.describe(成員="要查詢的成員")
    async def view_punishment_records(self, interaction: discord.Interaction, 成員: discord.Member):
        if not interaction.guild:
            return
        with get_conn() as conn:
            _ensure_moderation_tables(conn)
            rows = conn.execute(
                """
                SELECT record_code, punish_type, reason, punished_at, operator_name
                FROM punishments WHERE guild_id = ? AND user_id = ? ORDER BY id DESC LIMIT 20
                """,
                (interaction.guild.id, str(成員.id)),
            ).fetchall()

        if not rows:
            await interaction.response.send_message(f"{成員.mention} 目前沒有任何處罰紀錄。", ephemeral=True)
            return

        lines = [
            f"`{code}` **[{ptype}]** {reason} — `{dt}`（經手：{op}）"
            for code, ptype, reason, dt, op in rows
        ]
        embed = discord.Embed(
            title=f"📁 {成員.display_name} 的處罰紀錄",
            description="\n".join(lines),
            color=discord.Color.from_str(DEFAULT_EMBED_COLOR),
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="刪除處罰記錄", description="依編號刪除處罰紀錄（管理員專用）")
    @app_commands.describe(編號="處罰紀錄編號，例如 #000001")
    @is_bot_admin()
    async def delete_punishment_record(self, interaction: discord.Interaction, 編號: str):
        if not interaction.guild:
            return
        code = 編號.strip()
        if not code.startswith("#"):
            code = f"#{code}"
        with get_conn() as conn:
            _ensure_moderation_tables(conn)
            cur = conn.execute(
                "DELETE FROM punishments WHERE guild_id = ? AND record_code = ?",
                (interaction.guild.id, code),
            )
            conn.commit()
        if cur.rowcount == 0:
            await interaction.response.send_message(
                f"<a:rivory_cross:1574809561204916264> 找不到編號 `{code}`。",
                ephemeral=True,
            )
            return
        await interaction.response.send_message(
            f"<a:rivory_tick:1574809294598053929> 已刪除處罰紀錄 `{code}`。",
            ephemeral=True,
        )

    @app_commands.command(name="刪除訊息", description="批次刪除當前頻道訊息（支援超過 100 則）（管理員專用）")
    @app_commands.describe(數量="要刪除的訊息則數（1 至 500）", 原因="（可選）清理原因")
    @is_bot_admin()
    async def purge_messages(
        self,
        interaction: discord.Interaction,
        數量: app_commands.Range[int, 1, 500],
        原因: str = "管理員批次清理訊息",
    ):
        if not interaction.guild or not isinstance(interaction.channel, discord.TextChannel):
            return
        await interaction.response.defer(ephemeral=True)
        deleted_total = 0
        remaining = int(數量)

        while remaining > 0:
            batch_limit = min(100, remaining)
            try:
                deleted = await interaction.channel.purge(limit=batch_limit, reason=原因)
            except discord.HTTPException as e:
                await interaction.followup.send(
                    f"<a:rivory_cross:1574809561204916264> 清理過程中發生錯誤：{e}",
                    ephemeral=True,
                )
                return
            count = len(deleted)
            deleted_total += count
            remaining -= count
            if count < batch_limit:
                break
            await asyncio.sleep(0.5)

        await send_punishment_notice(
            interaction.guild,
            "🧹 批次刪除頻道訊息",
            [
                ("頻道", interaction.channel.mention, True),
                ("已刪除則數", f"`{deleted_total}` 則", True),
                ("執行人員", interaction.user.mention, True),
                ("原因", 原因.strip(), False),
            ],
        )
        await interaction.followup.send(
            f"<a:rivory_tick:1574809294598053929> 已在 {interaction.channel.mention} 刪除 **`{deleted_total}`** 則訊息。",
            ephemeral=True,
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(ModerationCog(bot))
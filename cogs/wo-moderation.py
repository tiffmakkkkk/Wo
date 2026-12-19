import datetime
import discord
from discord import app_commands
from discord.ext import commands
from database import DEFAULT_EMBED_COLOR, get_conn, is_bot_admin, now_hk_str

TICK_EMOJI = "<a:rivory_tick:1580161845518536824>"
CROSS_EMOJI = "<a:rivory_cross:1580161520191672433>"
WARN_EMOJI = "<a:warn:1580161540601151538>"
LETTER_EMOJI = "<:letter:1583351241398820885>"
ARROE_EMOJI = "<a:Double_headed_arrow:1580161597698084934>"
BIN_EMOJI = "<:Bin:1583354336715612181>"
CAKE_EMOJI = "<:Birthday_cake:1583361216204636262>"
POPPER_EMOJI = "<a:party_popper:1583363944679215125>"
MELODY_EMOJI = "<:Melody:1583370088243798139>"


def generate_next_punishment_code(guild_id: int) -> str:
    with get_conn() as conn:
        rows = conn.execute("SELECT record_code FROM punishments WHERE guild_id = ?", (guild_id,)).fetchall()

    max_num = 0
    for (code,) in rows:
        digits = code.lstrip("#")
        if digits.isdigit():
            max_num = max(max_num, int(digits))
    return f"#{max_num + 1:06d}"


def get_punishment_log_channel(guild: discord.Guild):
    with get_conn() as conn:
        row = conn.execute("SELECT channel_id FROM punishment_settings WHERE guild_id = ?", (guild.id,)).fetchone()
    return guild.get_channel(row[0]) if row and row[0] else None


class PunishmentCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def _send_to_info_channel(self, guild: discord.Guild, current_channel_id: int, embed: discord.Embed):
        """統一將處罰或解除通知發送至設定的「處罰信息頻道」"""
        log_channel = get_punishment_log_channel(guild)
        if log_channel and log_channel.id != current_channel_id:
            try:
                await log_channel.send(embed=embed)
            except discord.Forbidden:
                pass

    async def _save_and_broadcast_punishment(
        self,
        interaction: discord.Interaction,
        target_uid: str,
        target_name: str,
        punish_type: str,
        reason: str,
        extra_info: str = None
    ) -> discord.Embed:
        record_code = generate_next_punishment_code(interaction.guild.id)
        now_hk = now_hk_str()

        with get_conn() as conn:
            conn.execute("""
                INSERT INTO punishments (
                    guild_id, record_code, user_id, user_name, punish_type, reason, punished_at, operator_id, operator_name
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                interaction.guild.id, record_code, target_uid, target_name,
                punish_type, reason, now_hk, interaction.user.id, interaction.user.display_name
            ))
            conn.commit()

        target_member = interaction.guild.get_member(int(target_uid)) if target_uid.isdigit() else None
        target_display = (
            f"{target_member.mention}（{target_name} / `{target_uid}`）"
            if target_member else f"<@{target_uid}>（{target_name} / `{target_uid}`）"
        )

        embed = discord.Embed(
            title=f"⚖️ 處罰執行與存檔 | {record_code}",
            color=discord.Color.from_str(DEFAULT_EMBED_COLOR)
        )
        embed.add_field(name="記錄編號", value=f"`{record_code}`", inline=True)
        embed.add_field(name="處罰方式", value=f"**{punish_type}**", inline=True)
        if extra_info:
            embed.add_field(name="處罰詳情", value=extra_info, inline=True)
        embed.add_field(name="處罰對象", value=target_display, inline=False)
        embed.add_field(name="處罰原因", value=reason, inline=False)
        embed.add_field(name="處罰時間", value=f"{now_hk} (UTC+8)", inline=True)
        embed.add_field(name="執行管理員", value=f"{interaction.user.mention} ({interaction.user.display_name})", inline=True)

        await self._send_to_info_channel(interaction.guild, interaction.channel.id, embed)
        return embed

    @app_commands.command(name="設定團內管理員", description="設定或移除無需管理員權限即可使用本機器人管理指令的成員或身份組")
    @app_commands.describe(
        操作="選擇新增、移除或查看目前團內管理員名單",
        成員="要設定的成員（選填）",
        身份組="要設定的幹部身份組（選填）"
    )
    @app_commands.choices(操作=[
        app_commands.Choice(name="➕ 新增團內管理員", value="add"),
        app_commands.Choice(name="➖ 移除團內管理員", value="remove"),
        app_commands.Choice(name="📋 查看團內管理員名單", value="list")
    ])
    @app_commands.checks.has_permissions(administrator=True)
    async def config_bot_admin(
        self,
        interaction: discord.Interaction,
        操作: app_commands.Choice[str],
        成員: discord.Member = None,
        身份組: discord.Role = None
    ):
        guild_id = interaction.guild.id

        if 操作.value == "list":
            with get_conn() as conn:
                rows = conn.execute("SELECT target_type, target_id FROM bot_admins WHERE guild_id = ?", (guild_id,)).fetchall()

            if not rows:
                await interaction.response.send_message("📋 目前尚未設定任何額外的團內管理員或身份組。", ephemeral=True)
                return

            lines = [
                f"• 成員：<@{t_id}> (`{t_id}`)" if t_type == "user" else f"• 身份組：<@&{t_id}> (`{t_id}`)"
                for t_type, t_id in rows
            ]
            embed = discord.Embed(
                title="🛡️ 團內管理員名單",
                description="\n".join(lines),
                color=discord.Color.from_str(DEFAULT_EMBED_COLOR)
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        if not 成員 and not 身份組:
            await interaction.response.send_message(
                f"{CROSS_EMOJI} 請至少選擇一位「成員」或一個「身份組」。",
                ephemeral=True
            )
            return

        updated_items = []
        with get_conn() as conn:
            cursor = conn.cursor()
            if 操作.value == "add":
                if 成員:
                    cursor.execute(
                        "INSERT OR IGNORE INTO bot_admins (guild_id, target_type, target_id) VALUES (?, 'user', ?)",
                        (guild_id, 成員.id)
                    )
                    updated_items.append(成員.mention)
                if 身份組:
                    cursor.execute(
                        "INSERT OR IGNORE INTO bot_admins (guild_id, target_type, target_id) VALUES (?, 'role', ?)",
                        (guild_id, 身份組.id)
                    )
                    updated_items.append(身份組.mention)
                conn.commit()
                await interaction.response.send_message(
                    f"{TICK_EMOJI} 已將 {', '.join(updated_items)} 設為**團內管理員**，現可使用本機器人所有管理員指令。",
                    ephemeral=True
                )
            else:
                if 成員:
                    cursor.execute(
                        "DELETE FROM bot_admins WHERE guild_id = ? AND target_type = 'user' AND target_id = ?",
                        (guild_id, 成員.id)
                    )
                    updated_items.append(成員.mention)
                if 身份組:
                    cursor.execute(
                        "DELETE FROM bot_admins WHERE guild_id = ? AND target_type = 'role' AND target_id = ?",
                        (guild_id, 身份組.id)
                    )
                    updated_items.append(身份組.mention)
                conn.commit()
                await interaction.response.send_message(
                    f"{TICK_EMOJI} 已將 {', '.join(updated_items)} 從團內管理員名單移除。",
                    ephemeral=True
                )

    @app_commands.command(name="處罰信息頻道", description="設定所有停權、禁言、解除處罰與防炸通報統一發送的信息頻道（管理員專用）")
    @app_commands.describe(頻道="選擇接收所有處罰信息存檔的頻道（不填則關閉同步）")
    @is_bot_admin()
    async def set_punishment_info_channel(self, interaction: discord.Interaction, 頻道: discord.TextChannel = None):
        with get_conn() as conn:
            if 頻道 is None:
                conn.execute("DELETE FROM punishment_settings WHERE guild_id = ?", (interaction.guild.id,))
                conn.commit()
                await interaction.response.send_message(
                    f"{TICK_EMOJI} 已關閉處罰信息同步頻道。",
                    ephemeral=True
                )
                return

            conn.execute("""
                INSERT OR REPLACE INTO punishment_settings (guild_id, channel_id)
                VALUES (?, ?)
            """, (interaction.guild.id, 頻道.id))
            conn.commit()

        await interaction.response.send_message(
            f"{TICK_EMOJI} 處罰信息頻道已設定為 {頻道.mention}！之後所有停權、禁言、解除處罰及防炸通報都會統一發送至該頻道。"
        )

    @app_commands.command(name="停權", description="將指定使用者 ID 停權（Ban）並同步發送至處罰信息頻道（管理員專用）")
    @app_commands.describe(
        使用者編號="請輸入要停權的 Discord 使用者 ID（或直接標記成員）",
        原因="請寫明停權原因"
    )
    @is_bot_admin()
    async def ban_member_cmd(self, interaction: discord.Interaction, 使用者編號: str, 原因: str):
        clean_uid = 使用者編號.strip("<@!> ")
        if not clean_uid.isdigit():
            await interaction.response.send_message(
                f"{CROSS_EMOJI} 使用者 ID 格式不正確，請輸入純數字 Discord ID。",
                ephemeral=True
            )
            return

        uid_int = int(clean_uid)
        if uid_int == interaction.user.id:
            await interaction.response.send_message(
                f"{CROSS_EMOJI} 不能對自己執行停權。",
                ephemeral=True
            )
            return

        target_member = interaction.guild.get_member(uid_int)
        if target_member and target_member.top_role >= interaction.guild.me.top_role:
            await interaction.response.send_message(
                f"{CROSS_EMOJI} 停權失敗：目標成員的身份組高於或等於機器人。",
                ephemeral=True
            )
            return

        try:
            user_obj = target_member or await self.bot.fetch_user(uid_int)
            target_name = user_obj.name
        except discord.NotFound:
            await interaction.response.send_message(
                f"{CROSS_EMOJI} 找不到 ID 為 `{clean_uid}` 的 Discord 帳號。",
                ephemeral=True
            )
            return

        try:
            await interaction.guild.ban(
                discord.Object(id=uid_int),
                reason=f"[{interaction.user.name}] {原因}",
                delete_message_seconds=86400
            )
        except discord.Forbidden:
            await interaction.response.send_message(
                f"{CROSS_EMOJI} 停權失敗：機器人缺少「停權成員」權限。",
                ephemeral=True
            )
            return
        except discord.HTTPException as e:
            await interaction.response.send_message(
                f"{CROSS_EMOJI} 停權時發生錯誤：{e}",
                ephemeral=True
            )
            return

        embed = await self._save_and_broadcast_punishment(
            interaction=interaction,
            target_uid=clean_uid,
            target_name=target_name,
            punish_type="停權",
            reason=原因
        )
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="解除停權", description="解除指定使用者 ID 的停權（Unban）並發送至處罰信息頻道（管理員專用）")
    @app_commands.describe(
        使用者編號="請輸入要解除停權的 Discord 使用者 ID",
        原因="解除停權原因（選填）"
    )
    @is_bot_admin()
    async def unban_member_cmd(self, interaction: discord.Interaction, 使用者編號: str, 原因: str = "管理員解除停權"):
        clean_uid = 使用者編號.strip("<@!> ")
        if not clean_uid.isdigit():
            await interaction.response.send_message(
                f"{CROSS_EMOJI} 使用者 ID 格式不正確，請輸入純數字 Discord ID。",
                ephemeral=True
            )
            return

        uid_int = int(clean_uid)
        try:
            ban_entry = await interaction.guild.fetch_ban(discord.Object(id=uid_int))
            target_name = ban_entry.user.name
            await interaction.guild.unban(ban_entry.user, reason=f"[{interaction.user.name}] {原因}")
        except discord.NotFound:
            await interaction.response.send_message(
                f"{WARN_EMOJI} 使用者 ID `{clean_uid}` 目前並不在本伺服器的停權名單中。",
                ephemeral=True
            )
            return
        except discord.Forbidden:
            await interaction.response.send_message(
                f"{CROSS_EMOJI} 解除停權失敗：機器人缺少「停權成員」權限。",
                ephemeral=True
            )
            return
        except discord.HTTPException as e:
            await interaction.response.send_message(
                f"{CROSS_EMOJI} 解除停權時發生錯誤：{e}",
                ephemeral=True
            )
            return

        now_hk = now_hk_str()
        embed = discord.Embed(
            title="🔓 解除停權通知",
            color=discord.Color.from_str(DEFAULT_EMBED_COLOR)
        )
        embed.add_field(name="解除對象", value=f"<@{clean_uid}>（{target_name} / `{clean_uid}`）", inline=False)
        embed.add_field(name="解除原因", value=原因, inline=False)
        embed.add_field(name="操作時間", value=f"{now_hk} (UTC+8)", inline=True)
        embed.add_field(name="執行管理員", value=f"{interaction.user.mention} ({interaction.user.display_name})", inline=True)

        await self._send_to_info_channel(interaction.guild, interaction.channel.id, embed)
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="禁言", description="將指定使用者 ID 禁言（Timeout）指定分鐘數並發送至處罰信息頻道（管理員專用）")
    @app_commands.describe(
        使用者編號="請輸入要禁言的 Discord 使用者 ID（或直接標記成員）",
        分鐘="要禁言多少分鐘（1 ~ 40320 分鐘，即最長 28 天）",
        原因="禁言原因（選填）"
    )
    @is_bot_admin()
    async def timeout_member_cmd(
        self,
        interaction: discord.Interaction,
        使用者編號: str,
        分鐘: app_commands.Range[int, 1, 40320],
        原因: str = "違反伺服器規定"
    ):
        clean_uid = 使用者編號.strip("<@!> ")
        if not clean_uid.isdigit():
            await interaction.response.send_message(
                f"{CROSS_EMOJI} 使用者 ID 格式不正確，請輸入純數字 Discord ID。",
                ephemeral=True
            )
            return

        uid_int = int(clean_uid)
        target_member = interaction.guild.get_member(uid_int)
        if not target_member:
            try:
                target_member = await interaction.guild.fetch_member(uid_int)
            except discord.HTTPException:
                target_member = None

        if not target_member:
            await interaction.response.send_message(
                f"{CROSS_EMOJI} 該使用者 (`{clean_uid}`) 目前不在伺服器內，無法執行禁言。",
                ephemeral=True
            )
            return

        if target_member.guild_permissions.administrator:
            await interaction.response.send_message(
                f"{CROSS_EMOJI} Discord 系統不允許對擁有「管理員」權限的成員執行禁言。",
                ephemeral=True
            )
            return

        if target_member.top_role >= interaction.guild.me.top_role:
            await interaction.response.send_message(
                f"{CROSS_EMOJI} 禁言失敗：目標成員的身份組高於或等於機器人。",
                ephemeral=True
            )
            return

        duration = datetime.timedelta(minutes=分鐘)
        try:
            await target_member.timeout(duration, reason=f"[{interaction.user.name}] {原因}")
        except discord.Forbidden:
            await interaction.response.send_message(
                f"{CROSS_EMOJI} 禁言失敗：機器人缺少「禁言成員（Moderate Members）」權限。",
                ephemeral=True
            )
            return
        except discord.HTTPException as e:
            await interaction.response.send_message(
                f"{CROSS_EMOJI} 禁言時發生錯誤：{e}",
                ephemeral=True
            )
            return

        embed = await self._save_and_broadcast_punishment(
            interaction=interaction,
            target_uid=clean_uid,
            target_name=target_member.name,
            punish_type="禁言",
            reason=原因,
            extra_info=f"時長：**{分鐘}** 分鐘"
        )
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="解除禁言", description="解除指定使用者 ID 的禁言（Remove Timeout）並發送至處罰信息頻道（管理員專用）")
    @app_commands.describe(
        使用者編號="請輸入要解除禁言的 Discord 使用者 ID（或直接標記成員）",
        原因="解除禁言原因（選填）"
    )
    @is_bot_admin()
    async def untimeout_member_cmd(
        self,
        interaction: discord.Interaction,
        使用者編號: str,
        原因: str = "管理員解除禁言"
    ):
        clean_uid = 使用者編號.strip("<@!> ")
        if not clean_uid.isdigit():
            await interaction.response.send_message(
                f"{CROSS_EMOJI} 使用者 ID 格式不正確，請輸入純數字 Discord ID。",
                ephemeral=True
            )
            return

        uid_int = int(clean_uid)
        target_member = interaction.guild.get_member(uid_int)
        if not target_member:
            try:
                target_member = await interaction.guild.fetch_member(uid_int)
            except discord.HTTPException:
                target_member = None

        if not target_member:
            await interaction.response.send_message(
                f"{CROSS_EMOJI} 該使用者 (`{clean_uid}`) 目前不在伺服器內。",
                ephemeral=True
            )
            return

        if not target_member.is_timed_out():
            await interaction.response.send_message(
                f"{WARN_EMOJI} {target_member.mention} 目前並沒有處於禁言狀態。",
                ephemeral=True
            )
            return

        try:
            await target_member.timeout(None, reason=f"[{interaction.user.name}] {原因}")
        except discord.Forbidden:
            await interaction.response.send_message(
                f"{CROSS_EMOJI} 解除禁言失敗：機器人缺少「禁言成員（Moderate Members）」權限。",
                ephemeral=True
            )
            return
        except discord.HTTPException as e:
            await interaction.response.send_message(
                f"{CROSS_EMOJI} 解除禁言時發生錯誤：{e}",
                ephemeral=True
            )
            return

        now_hk = now_hk_str()
        embed = discord.Embed(
            title="🔊 解除禁言通知",
            color=discord.Color.from_str(DEFAULT_EMBED_COLOR)
        )
        embed.add_field(name="解除對象", value=f"{target_member.mention}（{target_member.name} / `{clean_uid}`）", inline=False)
        embed.add_field(name="解除原因", value=原因, inline=False)
        embed.add_field(name="操作時間", value=f"{now_hk} (UTC+8)", inline=True)
        embed.add_field(name="執行管理員", value=f"{interaction.user.mention} ({interaction.user.display_name})", inline=True)

        await self._send_to_info_channel(interaction.guild, interaction.channel.id, embed)
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="增加處罰記錄", description="僅手動登記成員處罰記錄並自動產生編號（團內管理員／管理員專用）")
    @app_commands.describe(
        使用者編號="被處罰者的 Discord 使用者 ID（或直接標記成員）",
        使用者名稱="被處罰者的使用者名稱",
        懲處方式="請輸入懲處方式",
        原因="請輸入處罰原因"
    )
    @is_bot_admin()
    async def add_punishment(
        self,
        interaction: discord.Interaction,
        使用者編號: str,
        使用者名稱: str,
        懲處方式: str,
        原因: str
    ):
        clean_uid = 使用者編號.strip("<@!> ")
        clean_uname = 使用者名稱.strip()
        if not clean_uid.isdigit():
            await interaction.response.send_message(
                f"{CROSS_EMOJI} 使用者 ID 格式不正確，請輸入純數字 Discord ID 或直接標記成員。",
                ephemeral=True
            )
            return

        embed = await self._save_and_broadcast_punishment(
            interaction=interaction,
            target_uid=clean_uid,
            target_name=clean_uname,
            punish_type=懲處方式,
            reason=原因
        )
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="查看處罰記錄", description="輸入使用者 ID 或使用者名稱查詢該成員的所有處罰記錄")
    @app_commands.describe(查詢對象="請輸入使用者 ID、使用者名稱或標記成員")
    async def view_punishments(self, interaction: discord.Interaction, 查詢對象: str):
        raw_query = 查詢對象.strip()
        clean_uid = raw_query.strip("<@!> ")

        with get_conn() as conn:
            cursor = conn.cursor()
            if clean_uid.isdigit():
                cursor.execute("""
                    SELECT record_code, user_id, user_name, punish_type, reason, punished_at, operator_id, operator_name
                    FROM punishments
                    WHERE guild_id = ? AND user_id = ?
                    ORDER BY id ASC
                """, (interaction.guild.id, clean_uid))
            else:
                cursor.execute("""
                    SELECT record_code, user_id, user_name, punish_type, reason, punished_at, operator_id, operator_name
                    FROM punishments
                    WHERE guild_id = ? AND LOWER(user_name) LIKE LOWER(?)
                    ORDER BY id ASC
                """, (interaction.guild.id, f"%{raw_query}%"))
            rows = cursor.fetchall()

        if not rows:
            await interaction.response.send_message(f"{LETTER_EMOJI} 查無與 `{raw_query}` 相關的處罰記錄。", ephemeral=True)
            return

        first_uid, first_uname = rows[0][1], rows[0][2]
        member = interaction.guild.get_member(int(first_uid)) if first_uid.isdigit() else None
        tag_text = member.mention if member else f"<@{first_uid}>（{first_uname}）"

        lines = [f"以下是 {tag_text} 的處罰記錄：\n"]
        for idx, (code, uid, uname, p_type, reason, p_time, op_id, op_name) in enumerate(rows, start=1):
            op_display = f"<@{op_id}>（{op_name}）" if op_id else op_name
            lines.append(
                f"**{idx}.**\n"
                f"記錄編號：`{code}`\n"
                f"處罰原因：{reason}\n"
                f"處罰方式：**{p_type}**\n"
                f"處罰時間：{p_time}\n"
                f"處罰人員：{op_display}\n"
            )

        full_desc = "\n".join(lines)
        if len(full_desc) > 4000:
            full_desc = full_desc[:3980] + "\n…（記錄過多，僅顯示部分內容）"

        embed = discord.Embed(
            title="📑 處罰記錄查詢結果",
            description=full_desc,
            color=discord.Color.from_str(DEFAULT_EMBED_COLOR)
        )
        embed.set_footer(text=f"共 {len(rows)} 筆處罰記錄")
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="刪除處罰紀錄", description="刪除指定成員的處罰記錄（團內管理員／管理員專用）")
    @app_commands.describe(
        人員編號="該記錄的人員 Discord ID（或直接標記成員）",
        記錄編號="處罰記錄編號（例如 #000001 或 000001）",
        刪除原因="請輸入刪除此處罰記錄的原因"
    )
    @is_bot_admin()
    async def delete_punishment(
        self,
        interaction: discord.Interaction,
        人員編號: str,
        記錄編號: str,
        刪除原因: str
    ):
        clean_uid = 人員編號.strip("<@!> ")
        raw_code = 記錄編號.strip().lstrip("#")
        norm_code = f"#{int(raw_code):06d}" if raw_code.isdigit() else f"#{raw_code}"

        with get_conn() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT id, user_name, punish_type, reason, punished_at
                FROM punishments
                WHERE guild_id = ? AND user_id = ? AND record_code = ?
            """, (interaction.guild.id, clean_uid, norm_code))
            row = cursor.fetchone()

            if not row:
                await interaction.response.send_message(
                    f"{CROSS_EMOJI} 找不到人員 ID `{clean_uid}` 對應編號 `{norm_code}` 的處罰記錄，請核對後重試。",
                    ephemeral=True
                )
                return

            rec_id, uname, orig_type, orig_reason, _ = row
            cursor.execute("DELETE FROM punishments WHERE id = ?", (rec_id,))
            conn.commit()

        now_hk = now_hk_str()
        embed = discord.Embed(
            title=f"{BIN_EMOJI} 處罰記錄已刪除 | {norm_code}",
            color=discord.Color.from_str(DEFAULT_EMBED_COLOR)
        )
        embed.add_field(name="記錄編號", value=f"`{norm_code}`", inline=True)
        embed.add_field(name="原處罰方式", value=orig_type, inline=True)
        embed.add_field(name="人員資訊", value=f"<@{clean_uid}>（{uname} / `{clean_uid}`）", inline=False)
        embed.add_field(name="原處罰原因", value=orig_reason, inline=False)
        embed.add_field(name="刪除原因", value=刪除原因, inline=False)
        embed.add_field(name="操作人員", value=f"{interaction.user.mention} ({interaction.user.display_name})", inline=True)
        embed.add_field(name="刪除時間", value=f"{now_hk} (UTC+8)", inline=True)

        await self._send_to_info_channel(interaction.guild, interaction.channel.id, embed)
        await interaction.response.send_message(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(PunishmentCog(bot))


import discord
from discord import app_commands
from discord.ext import commands
from database import DEFAULT_EMBED_COLOR, get_conn, is_bot_admin, now_hk_str


def is_immune_member(guild: discord.Guild, member: discord.Member) -> bool:
    """伺服器管理員或「團內管理員」名單／身份組免於誤觸防炸"""
    if member.guild_permissions.administrator:
        return True

    role_ids = [r.id for r in member.roles]
    with get_conn() as conn:
        cursor = conn.cursor()
        if cursor.execute(
            "SELECT 1 FROM bot_admins WHERE guild_id = ? AND target_type = 'user' AND target_id = ?",
            (guild.id, member.id)
        ).fetchone():
            return True

        if role_ids:
            placeholders = ",".join("?" for _ in role_ids)
            if cursor.execute(
                f"SELECT 1 FROM bot_admins WHERE guild_id = ? AND target_type = 'role' AND target_id IN ({placeholders})",
                [guild.id, *role_ids]
            ).fetchone():
                return True

    return False


class AntiRaidCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or not message.guild or not isinstance(message.author, discord.Member):
            return

        with get_conn() as conn:
            row = conn.execute(
                "SELECT trap_channel_id, log_channel_id FROM antiraid_settings WHERE guild_id = ?",
                (message.guild.id,)
            ).fetchone()

        if not row or row[0] != message.channel.id:
            return

        # 避免管理員或幹部在頻道內操作或測試時被誤封
        if is_immune_member(message.guild, message.author):
            return

        log_channel_id = row[1]
        triggered_content = message.content.strip() or "（無文字內容，可能為圖片或附件）"
        triggered_time = now_hk_str("%Y/%m/%d %H:%M")

        # 1. 立即刪除觸發訊息
        try:
            await message.delete()
        except (discord.NotFound, discord.Forbidden):
            pass

        # 2. 立即停權（Ban）並清除過去 24 小時內在全伺服器的所有訊息（86400 秒）
        ban_status = "<a:rivory_tick:1574809294598053929> 已成功停權並清除 24 小時內訊息"
        try:
            await message.guild.ban(
                message.author,
                reason=f"觸發防炸自動停權頻道 (#{message.channel.name})",
                delete_message_seconds=86400
            )
        except discord.Forbidden:
            ban_status = "<a:rivory_cross:1574809561204916264> 停權失敗（機器人權限不足或該成員身份組高於機器人）"
        except discord.HTTPException as e:
            ban_status = f"<a:rivory_cross:1574809561204916264> 停權發生錯誤：{e}"

        # 3. 發送管理員通知到指定日誌頻道與「處罰信息頻道」
        target_channels = []
        if log_channel_id:
            ch = message.guild.get_channel(log_channel_id)
            if ch:
                target_channels.append(ch)

        with get_conn() as conn:
            p_row = conn.execute(
                "SELECT channel_id FROM punishment_settings WHERE guild_id = ?",
                (message.guild.id,)
            ).fetchone()
        if p_row and p_row[0]:
            p_ch = message.guild.get_channel(p_row[0])
            if p_ch and p_ch not in target_channels:
                target_channels.append(p_ch)

        if target_channels:
            notify_embed = discord.Embed(
                title="🚨 防炸系統觸發警報（自動停權）",
                color=discord.Color.from_str(DEFAULT_EMBED_COLOR)
            )
            notify_embed.add_field(
                name="觸發帳號",
                value=f"{message.author.mention} (`{message.author.name}` / `{message.author.id}`)",
                inline=False
            )
            notify_embed.add_field(name="觸發頻道", value=message.channel.mention, inline=True)
            notify_embed.add_field(name="觸發時間", value=f"{triggered_time} (UTC+8)", inline=True)
            notify_embed.add_field(name="執行結果", value=ban_status, inline=False)
            notify_embed.add_field(name="攔截訊息內容", value=triggered_content[:1000], inline=False)
            for ch in target_channels:
                try:
                    await ch.send(embed=notify_embed)
                except discord.Forbidden:
                    pass

    @app_commands.command(name="設定防炸頻道", description="啟用或關閉防炸自動停權誘餌頻道（管理員專用）")
    @app_commands.describe(
        防炸頻道="設定為誘餌的頻道（例如 #safe・防炸，留空則關閉防炸系統）",
        通知頻道="接收防炸觸發警報的管理員頻道（例如 #log）"
    )
    @is_bot_admin()
    async def setup_antiraid(
        self,
        interaction: discord.Interaction,
        防炸頻道: discord.TextChannel = None,
        通知頻道: discord.TextChannel = None
    ):
        if 防炸頻道 is None:
            with get_conn() as conn:
                conn.execute("DELETE FROM antiraid_settings WHERE guild_id = ?", (interaction.guild.id,))
                conn.commit()
            await interaction.response.send_message(
                "<a:rivory_tick:1574809294598053929> 已關閉本伺服器的防炸自動停權系統。",
                ephemeral=True
            )
            return

        log_ch_id = 通知頻道.id if 通知頻道 else None
        with get_conn() as conn:
            conn.execute("""
                INSERT OR REPLACE INTO antiraid_settings (guild_id, trap_channel_id, log_channel_id)
                VALUES (?, ?, ?)
            """, (interaction.guild.id, 防炸頻道.id, log_ch_id))
            conn.commit()

        now_str = now_hk_str("%Y/%m/%d %H:%M")
        warning_embed = discord.Embed(
            title="⚠️ 自動停權保護機制已啟用",
            description=(
                "本頻道已被設定為「安全防護與自動停權頻道」。\n"
                "**任何成員在此頻道發送訊息，系統將立即觸發停權機制！**\n\n"
                "🛡️ **用途說明**\n"
                "- **防範帳號遭盜用：** 本系統主要用於防止成員帳號不幸遭盜用（Token 被竊／被誘騙）後，於伺服器內濫發詐騙、釣魚或廣告訊息。\n"
                "- **及時止損保護：** 若看到此訊息，代表該頻道已全面啟動自動化防禦機制，保障社群安全。\n\n"
                "📋 **運作機制與規則**\n"
                "- **即時觸發處置：** 發送任何訊息均會立即觸發系統自動停權。\n"
                "- **訊息自動清理：** 違規訊息將被系統瞬間刪除，且 24 小時內發送之歷史訊息亦會一併清除。\n"
                "- **管理通報機制：** 觸發事件將即時通知管理員。"
            ),
            color=discord.Color.from_str(DEFAULT_EMBED_COLOR),
        )
        warning_embed.set_footer(text=f"{now_str} (UTC+8)")
        if interaction.user.display_avatar:
            warning_embed.set_footer(
                text=f"設定者: {interaction.user.name} • {now_str}",
                icon_url=interaction.user.display_avatar.url
            )
        else:
            warning_embed.set_footer(text=f"設定者: {interaction.user.name} • {now_str}")

        await 防炸頻道.send(embed=warning_embed)

        log_text = 通知頻道.mention if 通知頻道 else "未設定"
        await interaction.response.send_message(
            f"<a:rivory_tick:1574809294598053929> 已在 {防炸頻道.mention} 啟用防炸自動停權系統（通知頻道：{log_text}）！",
            ephemeral=True
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(AntiRaidCog(bot))
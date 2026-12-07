import json
import discord
from discord import app_commands
from discord.ext import commands
from database import DEFAULT_EMBED_COLOR, get_conn, is_bot_admin, now_hk_str


def get_role_keep_config(guild_id: int):
    with get_conn() as conn:
        row = conn.execute(
            "SELECT enabled, log_channel_id FROM role_keep_settings WHERE guild_id = ?",
            (guild_id,)
        ).fetchone()
    return (bool(row[0]), row[1]) if row else (False, None)


class RoleKeepCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member):
        if member.bot or not member.guild:
            return

        enabled, log_ch_id = get_role_keep_config(member.guild.id)
        if not enabled:
            return

        savable_roles = [
            r for r in member.roles
            if not r.is_default() and not r.is_premium_subscriber() and not r.managed
        ]
        if not savable_roles:
            return

        role_ids = [r.id for r in savable_roles]
        left_time = now_hk_str()

        with get_conn() as conn:
            conn.execute("""
                INSERT OR REPLACE INTO saved_member_roles (guild_id, user_id, user_name, role_ids, left_at)
                VALUES (?, ?, ?, ?, ?)
            """, (
                member.guild.id,
                member.id,
                member.name,
                json.dumps(role_ids),
                left_time
            ))
            conn.commit()

        if log_ch_id:
            log_channel = member.guild.get_channel(log_ch_id)
            if isinstance(log_channel, discord.TextChannel):
                roles_text = " ".join(r.mention for r in savable_roles)
                embed = discord.Embed(
                    title="📦 成員離團身份已保存",
                    color=discord.Color.from_str(DEFAULT_EMBED_COLOR)
                )
                embed.add_field(
                    name="離團成員",
                    value=f"{member.mention}（{member.name} / `{member.id}`）",
                    inline=False
                )
                embed.add_field(name="保存身份組", value=roles_text[:1024], inline=False)
                embed.add_field(name="離團時間", value=f"{left_time} (UTC+8)", inline=True)
                try:
                    await log_channel.send(embed=embed)
                except discord.Forbidden:
                    pass

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        if member.bot or not member.guild:
            return

        enabled, log_ch_id = get_role_keep_config(member.guild.id)
        if not enabled:
            return

        with get_conn() as conn:
            row = conn.execute(
                "SELECT role_ids, left_at FROM saved_member_roles WHERE guild_id = ? AND user_id = ?",
                (member.guild.id, member.id)
            ).fetchone()

        if not row:
            return

        saved_ids = json.loads(row[0]) if row[0] else []
        left_at = row[1]
        if not saved_ids:
            return

        me = member.guild.me
        if not me or not me.guild_permissions.manage_roles:
            return

        bot_top_role = me.top_role
        roles_to_add = []
        skipped_roles = []

        for rid in saved_ids:
            role = member.guild.get_role(rid)
            if not role:
                continue
            if role.managed or role.is_default() or role.is_premium_subscriber():
                continue
            if role >= bot_top_role:
                skipped_roles.append(role.name)
                continue
            roles_to_add.append(role)

        if not roles_to_add and not skipped_roles:
            return

        restored_text = "無"
        try:
            if roles_to_add:
                await member.add_roles(*roles_to_add, reason="成員重新加入伺服器，自動恢復離團前身份組")
                restored_text = " ".join(r.mention for r in roles_to_add)
            with get_conn() as conn:
                conn.execute(
                    "DELETE FROM saved_member_roles WHERE guild_id = ? AND user_id = ?",
                    (member.guild.id, member.id)
                )
                conn.commit()
        except discord.Forbidden:
            restored_text = "<a:rivory_cross:1574809561204916264> 補發失敗（機器人缺少管理身份組權限）"
        except discord.HTTPException as e:
            restored_text = f"<a:rivory_cross:1574809561204916264> 補發發生錯誤：{e}"

        if log_ch_id:
            log_channel = member.guild.get_channel(log_ch_id)
            if isinstance(log_channel, discord.TextChannel):
                embed = discord.Embed(
                    title="🔄 成員回團身份已自動補發",
                    color=discord.Color.from_str(DEFAULT_EMBED_COLOR)
                )
                embed.add_field(
                    name="回團成員",
                    value=f"{member.mention}（{member.name} / `{member.id}`）",
                    inline=False
                )
                embed.add_field(name="已補發身份組", value=restored_text[:1024], inline=False)
                if skipped_roles:
                    embed.add_field(
                        name="⚠️ 略過身份組（位階高於機器人）",
                        value=", ".join(skipped_roles),
                        inline=False
                    )
                embed.add_field(name="原離團時間", value=f"{left_at} (UTC+8)", inline=True)
                embed.add_field(name="補發時間", value=f"{now_hk_str()} (UTC+8)", inline=True)
                try:
                    await log_channel.send(embed=embed)
                except discord.Forbidden:
                    pass

    @app_commands.command(name="身份保留", description="開啟或關閉成員離團自動記錄身份組、回團自動補發功能（管理員專用）")
    @app_commands.describe(
        狀態="選擇開啟、關閉或查看目前設定狀態",
        通知頻道="（可選）成員離團保存或回團補發身份時的記錄頻道"
    )
    @app_commands.choices(狀態=[
        app_commands.Choice(name="✅ 開啟身份保留", value="enable"),
        app_commands.Choice(name="❌ 關閉身份保留", value="disable"),
        app_commands.Choice(name="📋 查看目前狀態", value="status")
    ])
    @is_bot_admin()
    async def role_keep_cmd(
        self,
        interaction: discord.Interaction,
        狀態: app_commands.Choice[str],
        通知頻道: discord.TextChannel = None
    ):
        if not interaction.guild:
            return
        guild_id = interaction.guild.id

        if 狀態.value == "status":
            enabled, log_ch_id = get_role_keep_config(guild_id)
            with get_conn() as conn:
                saved_count = conn.execute(
                    "SELECT COUNT(*) FROM saved_member_roles WHERE guild_id = ?",
                    (guild_id,)
                ).fetchone()[0]

            status_text = "✅ **已開啟**" if enabled else "❌ **已關閉**"
            ch_text = f"<#{log_ch_id}>" if log_ch_id else "未設定（靜默背景運作）"
            embed = discord.Embed(
                title="🛡️ 離團身份保留系統狀態",
                color=discord.Color.from_str(DEFAULT_EMBED_COLOR)
            )
            embed.add_field(name="系統狀態", value=status_text, inline=True)
            embed.add_field(name="已保存離團人數", value=f"`{saved_count}` 人", inline=True)
            embed.add_field(name="通知頻道", value=ch_text, inline=False)
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        enabled_cur, log_ch_cur = get_role_keep_config(guild_id)
        next_log_ch = 通知頻道.id if 通知頻道 is not None else log_ch_cur

        if 狀態.value == "disable":
            with get_conn() as conn:
                conn.execute(
                    """
                    INSERT INTO role_keep_settings (guild_id, enabled, log_channel_id)
                    VALUES (?, 0, ?)
                    ON CONFLICT(guild_id) DO UPDATE SET
                        enabled = 0,
                        log_channel_id = COALESCE(?, log_channel_id)
                    """,
                    (guild_id, next_log_ch, 通知頻道.id if 通知頻道 is not None else None)
                )
                conn.commit()
            await interaction.response.send_message(
                "<a:rivory_tick:1574809294598053929> 已關閉本伺服器的**離團身份保留**功能（已保留原本通知頻道設定）。",
                ephemeral=True
            )
            return

        with get_conn() as conn:
            conn.execute("""
                INSERT INTO role_keep_settings (guild_id, enabled, log_channel_id)
                VALUES (?, 1, ?)
                ON CONFLICT(guild_id) DO UPDATE SET
                    enabled = 1,
                    log_channel_id = excluded.log_channel_id
            """, (guild_id, next_log_ch))
            conn.commit()

        ch_note = f"\n• **記錄通知頻道**：<#{next_log_ch}>" if next_log_ch else "\n• **記錄通知頻道**：未設定（背景自動執行）"
        await interaction.response.send_message(
            f"<a:rivory_tick:1574809294598053929> 已開啟**離團身份保留**系統！\n"
            f"成員離開伺服器時將自動記錄其身份組，再次加入時自動補發。{ch_note}"
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(RoleKeepCog(bot))

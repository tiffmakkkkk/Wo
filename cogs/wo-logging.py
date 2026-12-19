import asyncio
import datetime
import json
import re
import discord


def _ch_perm_label(attr: str) -> str:
    return {'view_channel': '檢視頻道', 'manage_channels': '管理頻道', 'manage_roles': '管理權限／身份組', 'manage_webhooks': '管理 Webhook', 'create_instant_invite': '建立邀請', 'send_messages': '發送訊息', 'send_messages_in_threads': '在討論串中發送訊息', 'create_public_threads': '建立公開討論串', 'create_private_threads': '建立私人討論串', 'embed_links': '嵌入連結', 'attach_files': '附加檔案', 'add_reactions': '新增反應', 'use_external_emojis': '使用外部表情符號', 'use_external_stickers': '使用外部貼圖', 'mention_everyone': '提及 @everyone、@here 與所有身份組', 'manage_messages': '管理訊息', 'manage_threads': '管理討論串', 'read_message_history': '查看訊息歷史', 'send_tts_messages': '發送文字轉語音訊息', 'send_voice_messages': '發送語音訊息', 'use_application_commands': '使用應用程式指令', 'connect': '連線', 'speak': '說話', 'stream': '視訊', 'use_voice_activity': '使用語音動態', 'priority_speaker': '優先發言者', 'mute_members': '將成員靜音', 'deafen_members': '拒聽成員', 'move_members': '移動成員', 'use_soundboard': '使用音效板', 'use_external_sounds': '使用外部音效', 'send_polls': '建立投票', 'view_guild_insights': '檢視伺服器深入分析', 'view_audit_log': '檢視審核日誌', 'moderate_members': '逾時成員', 'use_embedded_activities': '使用活動', 'create_events': '建立活動', 'manage_events': '管理活動', 'create_expressions': '建立表情符號', 'manage_expressions': '管理表情符號', 'use_external_apps': '使用外部應用程式', 'request_to_speak': '請求發言'}.get(attr, attr.replace("_", " "))

def _ch_target_label(target) -> str:
    if hasattr(target, "mention"):
        return f"{target.mention} (`{target.id}`)"
    return f"`{target}`"

def _ch_create_ow_lines(overwrites: dict) -> list[str]:
    lines = []
    for target, ow in (overwrites or {}).items():
        if not hasattr(ow, "pair"):
            continue
        allow, deny = ow.pair()
        a_list = [_ch_perm_label(k) for k, v in allow if v]
        d_list = [_ch_perm_label(k) for k, v in deny if v]
        parts = []
        if a_list:
            parts.append("允許：" + "、".join(a_list))
        if d_list:
            parts.append("拒絕：" + "、".join(d_list))
        if parts:
            lines.append(f"• {_ch_target_label(target)} → {' ｜ '.join(parts)}")
    return lines

def _ch_diff_ow_lines(before_ow: dict, after_ow: dict) -> list[str]:
    b_map = before_ow or {}
    a_map = after_ow or {}
    changes = []
    all_targets = list(dict.fromkeys(list(b_map.keys()) + list(a_map.keys())))
    for target in all_targets:
        b_ow = b_map.get(target)
        a_ow = a_map.get(target)
        label = _ch_target_label(target)

        if b_ow is None and a_ow is not None and hasattr(a_ow, "pair"):
            allow, deny = a_ow.pair()
            a_list = [_ch_perm_label(k) for k, v in allow if v]
            d_list = [_ch_perm_label(k) for k, v in deny if v]
            desc = []
            if a_list:
                desc.append("允許 " + "、".join(a_list))
            if d_list:
                desc.append("拒絕 " + "、".join(d_list))
            changes.append(f"• **新增覆寫** {label}" + (f"（{'；'.join(desc)}）" if desc else "（重設為預設）"))
            continue

        if b_ow is not None and a_ow is None:
            changes.append(f"• **移除覆寫** {label}")
            continue

        if b_ow is not None and a_ow is not None and hasattr(b_ow, "pair") and hasattr(a_ow, "pair"):
            b_allow, b_deny = b_ow.pair()
            a_allow, a_deny = a_ow.pair()
            diffs = []
            for attr, val in a_allow:
                was = bool(getattr(b_allow, attr, False))
                if val and not was:
                    diffs.append(f"`+{_ch_perm_label(attr)}`（允許）")
                elif not val and was:
                    diffs.append(f"`~{_ch_perm_label(attr)}`（取消允許）")
            for attr, val in a_deny:
                was = bool(getattr(b_deny, attr, False))
                if val and not was:
                    diffs.append(f"`-{_ch_perm_label(attr)}`（拒絕）")
                elif not val and was:
                    diffs.append(f"`~{_ch_perm_label(attr)}`（取消拒絕）")
            if diffs:
                changes.append(f"• **權限變更** {label}：\n" + "\n".join(f"  ↳ {d}" for d in diffs))
    return changes

from discord import app_commands
from discord.ext import commands
from database import DEFAULT_EMBED_COLOR, HK_TZ, get_conn, is_bot_admin, now_hk_str


def get_log_config(guild_id: int):
    with get_conn() as conn:
        row = conn.execute("""
            SELECT enabled, default_channel_id, member_channel_id, server_channel_id,
                   voice_channel_id, message_channel_id, join_leave_channel_id, ignored_channels
            FROM server_log_settings
            WHERE guild_id = ?
        """, (guild_id,)).fetchone()
    if not row or not row[0]:
        return None
    return {
        "default": row[1],
        "member": row[2] or row[1],
        "server": row[3] or row[1],
        "voice": row[4] or row[1],
        "message": row[5] or row[1],
        "join_leave": row[6] or row[1],
        "ignored": set(json.loads(row[7])) if row[7] else set(),
    }


def fmt_ts(dt: datetime.datetime) -> str:
    if not dt:
        return "未知"
    return dt.astimezone(HK_TZ).strftime("%Y/%m/%d %H:%M")


async def fetch_audit_moderator(guild: discord.Guild, action: discord.AuditLogAction, target_id: int = None):
    try:
        """嘗試從審核日誌取得執行操作的管理員（需要機器人有檢視審核日誌權限）"""
        if not guild.me.guild_permissions.view_audit_log:
            return None
        try:
            async for entry in guild.audit_logs(limit=5, action=action):
                if target_id is None or (entry.target and entry.target.id == target_id):
                    if (discord.utils.utcnow() - entry.created_at).total_seconds() < 15:
                        return entry.user
        except discord.Forbidden:
            pass
        return None


    except (discord.NotFound, discord.Forbidden, discord.HTTPException):
        return None

class ServerLoggingCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def _send_log(self, guild: discord.Guild, category: str, embed: discord.Embed, source_channel_id: int = None):
        cfg = get_log_config(guild.id)
        if not cfg:
            return
        if source_channel_id and source_channel_id in cfg["ignored"]:
            return
        target_ch_id = cfg.get(category) or cfg.get("default")
        if not target_ch_id or target_ch_id == source_channel_id:
            return
        channel = guild.get_channel(target_ch_id)
        if not channel:
            return
        embed.color = discord.Color.from_str(DEFAULT_EMBED_COLOR)
        embed.set_footer(text=f"時間：{now_hk_str('%Y/%m/%d %H:%M:%S')} (UTC+8)")
        try:
            for _attempt in range(3):
                try:
                    await channel.send(embed=embed)
                    break
                except discord.HTTPException as exc:
                    if getattr(exc, 'status', None) == 429 and _attempt < 2:
                        await asyncio.sleep(1.5 * (_attempt + 1))
                        continue
                    break
        except discord.Forbidden:
            pass

    def _base_embed(self, title: str, author: discord.abc.User = None, guild: discord.Guild = None, thumb_url: str = None) -> discord.Embed:
        embed = discord.Embed(title=title, color=discord.Color.from_str(DEFAULT_EMBED_COLOR))
        if author:
            icon = author.display_avatar.url if author.display_avatar else None
            embed.set_author(name=f"{author.name} ({author.id})", icon_url=icon)
        elif guild:
            icon = guild.icon.url if guild.icon else None
            embed.set_author(name=guild.name, icon_url=icon)
        if thumb_url:
            embed.set_thumbnail(url=thumb_url)
        return embed

    # ==================== 1. Message Events ====================

    @commands.Cog.listener()
    async def on_message_delete(self, message: discord.Message):
        if not message.guild or message.author.bot:
            return
        embed = self._base_embed("🗑️ 訊息已刪除", author=message.author)
        embed.add_field(name="發送者", value=f"{message.author.mention} (`{message.author.id}`)", inline=True)
        embed.add_field(name="所在頻道", value=message.channel.mention, inline=True)
        content = message.content.strip() if message.content else "（無文字內容）"
        embed.add_field(name="訊息內容", value=content[:1024], inline=False)
        if message.attachments:
            att_text = "\n".join(f"[{a.filename}]({a.url})" for a in message.attachments)
            embed.add_field(name="附件檔案", value=att_text[:1024], inline=False)
        await self._send_log(message.guild, "message", embed, message.channel.id)

    @commands.Cog.listener()
    async def on_message_edit(self, before: discord.Message, after: discord.Message):
        if not before.guild or before.author.bot:
            return
        if before.content == after.content:
            return
        embed = self._base_embed("✏️ 訊息已編輯", author=before.author)
        embed.add_field(name="發送者", value=f"{before.author.mention} (`{before.author.id}`)", inline=True)
        embed.add_field(name="所在頻道", value=f"{before.channel.mention}（[跳轉訊息]({after.jump_url})）", inline=True)
        embed.add_field(name="修改前", value=(before.content or "（無文字）")[:1024], inline=False)
        embed.add_field(name="修改後", value=(after.content or "（無文字）")[:1024], inline=False)
        await self._send_log(before.guild, "message", embed, before.channel.id)

    @commands.Cog.listener()
    async def on_bulk_message_delete(self, messages: list[discord.Message]):
        if not messages:
            return
        first = messages[0]
        if not first.guild:
            return
        embed = self._base_embed("🧹 批量刪除訊息 (Purged)", guild=first.guild)
        embed.add_field(name="所在頻道", value=first.channel.mention, inline=True)
        embed.add_field(name="刪除數量", value=f"**{len(messages)}** 則訊息", inline=True)
        await self._send_log(first.guild, "message", embed, first.channel.id)

    # ==================== 2. Members Joining & Leaving ====================

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        if member.bot:
            return
        embed = self._base_embed(
            "📥 成員加入伺服器",
            author=member,
            thumb_url=member.display_avatar.url if member.display_avatar else None
        )
        embed.add_field(name="成員", value=f"{member.mention} (`{member.id}`)", inline=True)
        embed.add_field(name="目前總人數", value=f"`{member.guild.member_count}` 人", inline=True)
        embed.add_field(name="帳號建立時間", value=f"{fmt_ts(member.created_at)} (UTC+8)", inline=False)
        await self._send_log(member.guild, "join_leave", embed)

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member):
        if member.bot:
            return
        kick_mod = None
        kick_reason = None
        try:
            now_utc = discord.utils.utcnow()
            async for entry in member.guild.audit_logs(limit=5, action=discord.AuditLogAction.kick):
                if getattr(entry.target, "id", None) == member.id and (now_utc - entry.created_at).total_seconds() <= 10:
                    kick_mod = entry.user
                    kick_reason = entry.reason
                    break
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            pass

        if kick_mod:
            kick_embed = self._base_embed("👢 成員已被踢出 (Kick)", author=member)
            kick_embed.add_field(name="被踢出成員", value=f"{member.mention} (`{member}` / `{member.id}`)", inline=False)
            kick_embed.add_field(name="執行管理員", value=f"{kick_mod.mention} (`{kick_mod.id}`)", inline=True)
            if kick_reason:
                kick_embed.add_field(name="原因", value=kick_reason[:1024], inline=False)
            await self._send_log(member.guild, "member", kick_embed)
            return
        roles = [r.mention for r in member.roles if not r.is_default()]
        roles_str = " ".join(roles) if roles else "無"
        embed = self._base_embed(
            "📤 成員離開伺服器",
            author=member,
            thumb_url=member.display_avatar.url if member.display_avatar else None
        )
        embed.add_field(name="成員", value=f"{member.mention} (`{member.id}`)", inline=True)
        embed.add_field(name="加入伺服器時間", value=f"{fmt_ts(member.joined_at)} (UTC+8)", inline=True)
        embed.add_field(name=f"離開前身份組 ({len(roles)})", value=roles_str[:1024], inline=False)
        await self._send_log(member.guild, "join_leave", embed)

    # ==================== 3. Server Events ====================

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel):
        mod = await fetch_audit_moderator(channel.guild, discord.AuditLogAction.channel_delete, channel.id)
        embed = self._base_embed("➖ 頻道已刪除", guild=channel.guild)
        embed.add_field(name="頻道名稱", value=f"`#{channel.name}` (`{channel.id}`)", inline=False)
        if mod:
            embed.add_field(name="操作人員", value=f"{mod.mention} (`{mod.id}`)", inline=True)
        await self._send_log(channel.guild, "server", embed)

    @commands.Cog.listener()
    async def on_thread_create(self, thread: discord.Thread):
        embed = self._base_embed("🧵 討論串已建立", guild=thread.guild)
        embed.add_field(name="討論串", value=f"{thread.mention} (`{thread.name}`)", inline=True)
        if thread.parent:
            embed.add_field(name="所屬頻道", value=thread.parent.mention, inline=True)
        await self._send_log(thread.guild, "server", embed)

    @commands.Cog.listener()
    async def on_thread_update(self, before: discord.Thread, after: discord.Thread):
        changes = []
        if before.name != after.name:
            changes.append(f"名稱：`{before.name}` ➔ `{after.name}`")
        if before.archived != after.archived:
            changes.append(f"封存狀態：`{'已封存' if after.archived else '已解除封存'}`")
        if before.locked != after.locked:
            changes.append(f"鎖定狀態：`{'已鎖定' if after.locked else '已解鎖'}`")
        if not changes:
            return
        embed = self._base_embed("🧵 討論串已更新", guild=after.guild)
        embed.add_field(name="討論串", value=f"{after.mention} (`{after.id}`)", inline=False)
        embed.add_field(name="變更內容", value="\n".join(changes)[:1024], inline=False)
        await self._send_log(after.guild, "server", embed)

    @commands.Cog.listener()
    async def on_thread_delete(self, thread: discord.Thread):
        embed = self._base_embed("🗑️ 討論串已刪除", guild=thread.guild)
        embed.add_field(name="討論串名稱", value=f"`{thread.name}` (`{thread.id}`)", inline=False)
        await self._send_log(thread.guild, "server", embed)

    @commands.Cog.listener()
    async def on_guild_role_create(self, role: discord.Role):
        mod = await fetch_audit_moderator(role.guild, discord.AuditLogAction.role_create, role.id)
        embed = self._base_embed("🏷️ 身份組已建立", guild=role.guild)
        embed.add_field(name="身份組", value=f"{role.mention} (`{role.name}` / `{role.id}`)", inline=False)
        if mod:
            embed.add_field(name="操作人員", value=f"{mod.mention} (`{mod.id}`)", inline=True)
        await self._send_log(role.guild, "server", embed)

    @commands.Cog.listener()
    async def on_guild_role_delete(self, role: discord.Role):
        mod = await fetch_audit_moderator(role.guild, discord.AuditLogAction.role_delete, role.id)
        embed = self._base_embed("🗑️ 身份組已刪除", guild=role.guild)
        embed.add_field(name="身份組名稱", value=f"`{role.name}` (`{role.id}`)", inline=True)
        embed.add_field(name="原色碼", value=f"`{role.color}`", inline=True)
        if mod:
            embed.add_field(name="操作人員", value=f"{mod.mention} (`{mod.id}`)", inline=False)
        await self._send_log(role.guild, "server", embed)

    @commands.Cog.listener()
    async def on_guild_role_update(self, before: discord.Role, after: discord.Role):
        changes = []
        if before.name != after.name:
            changes.append(f"名稱：`{before.name}` ➔ `{after.name}`")
        if before.color != after.color:
            changes.append(f"顏色：`{before.color}` ➔ `{after.color}`")
        if before.permissions != after.permissions:
            changes.append("權限設定已變更")
        if not changes:
            return
        mod = await fetch_audit_moderator(after.guild, discord.AuditLogAction.role_update, after.id)
        embed = self._base_embed("🔧 身份組已更新", guild=after.guild)
        embed.add_field(name="目標身份組", value=f"{after.mention} (`{after.id}`)", inline=False)
        embed.add_field(name="變更內容", value="\n".join(changes)[:1024], inline=False)
        if mod:
            embed.add_field(name="操作人員", value=f"{mod.mention} (`{mod.id}`)", inline=True)
        await self._send_log(after.guild, "server", embed)

    @commands.Cog.listener()
    async def on_guild_update(self, before: discord.Guild, after: discord.Guild):
        changes = []
        if before.name != after.name:
            changes.append(f"伺服器名稱：`{before.name}` ➔ `{after.name}`")
        if before.icon != after.icon:
            changes.append("伺服器頭像已更新")
        if not changes:
            return
        mod = await fetch_audit_moderator(after, discord.AuditLogAction.guild_update)
        embed = self._base_embed("🏰 伺服器設定已更新", guild=after)
        embed.add_field(name="變更內容", value="\n".join(changes), inline=False)
        if mod:
            embed.add_field(name="操作人員", value=f"{mod.mention} (`{mod.id}`)", inline=True)
        await self._send_log(after, "server", embed)

    @commands.Cog.listener()
    async def on_guild_emojis_update(self, guild: discord.Guild, before: tuple[discord.Emoji, ...], after: tuple[discord.Emoji, ...]):
        before_map = {e.id: e for e in before}
        after_map = {e.id: e for e in after}
        added = [e for eid, e in after_map.items() if eid not in before_map]
        removed = [e for eid, e in before_map.items() if eid not in after_map]
        renamed = [(before_map[eid].name, e) for eid, e in after_map.items() if eid in before_map and before_map[eid].name != e.name]

        lines = []
        if added:
            lines.append("新增表情：" + " ".join(f"{e} (`:{e.name}:`)" for e in added))
        if removed:
            lines.append("刪除表情：" + ", ".join(f"`:{e.name}:`" for e in removed))
        if renamed:
            lines.append("改名表情：" + ", ".join(f"`:{old}:` ➔ {e} (`:{e.name}:`)" for old, e in renamed))
        if not lines:
            return

        embed = self._base_embed("😀 伺服器表情符號變動", guild=guild)
        embed.add_field(name="變動詳情", value="\n".join(lines)[:1024], inline=False)
        await self._send_log(guild, "server", embed)

    # ==================== 4. Member Events ====================

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member):
        if before.bot:
            return

        # 4.1 身份組變動 (Role updates)
        if before.roles != after.roles:
            before_set = set(before.roles)
            after_set = set(after.roles)
            added_roles = [r for r in (after_set - before_set) if not r.is_default()]
            removed_roles = [r for r in (before_set - after_set) if not r.is_default()]
            if added_roles or removed_roles:
                mod = await fetch_audit_moderator(after.guild, discord.AuditLogAction.member_role_update, after.id)
                embed = self._base_embed(
                    "🎭 成員身份組變動",
                    author=after,
                    thumb_url=after.display_avatar.url if after.display_avatar else None
                )
                embed.add_field(name="成員", value=f"{after.mention} (`{after.id}`)", inline=False)
                if added_roles:
                    embed.add_field(name="➕ 新增身份組", value=" ".join(r.mention for r in added_roles), inline=False)
                if removed_roles:
                    embed.add_field(name="➖ 移除身份組", value=" ".join(r.mention for r in removed_roles), inline=False)
                if mod:
                    embed.add_field(name="操作人員", value=f"{mod.mention} (`{mod.id}`)", inline=True)
                await self._send_log(after.guild, "member", embed)

        # 4.2 暱稱變更 (Name changes)
        if before.nick != after.nick:
            embed = self._base_embed("📝 成員暱稱變更", author=after)
            embed.add_field(name="成員", value=f"{after.mention} (`{after.id}`)", inline=False)
            embed.add_field(name="變更前", value=before.nick or before.name, inline=True)
            embed.add_field(name="變更後", value=after.nick or after.name, inline=True)
            await self._send_log(after.guild, "member", embed)

        # 4.3 禁言 / 解除禁言 (Member timeout / remove timeout)
        if before.timed_out_until != after.timed_out_until:
            mod = await fetch_audit_moderator(after.guild, discord.AuditLogAction.member_update, after.id)
            if after.timed_out_until is not None:
                embed = self._base_embed("🔇 成員已被禁言 (Timeout)", author=after)
                embed.add_field(name="成員", value=f"{after.mention} (`{after.id}`)", inline=True)
                embed.add_field(name="禁言結束時間", value=f"{fmt_ts(after.timed_out_until)} (UTC+8)", inline=True)
            else:
                embed = self._base_embed("🔊 成員已解除禁言", author=after)
                embed.add_field(name="成員", value=f"{after.mention} (`{after.id}`)", inline=True)
            if mod:
                embed.add_field(name="操作人員", value=f"{mod.mention} (`{mod.id}`)", inline=False)
            await self._send_log(after.guild, "member", embed)

    @commands.Cog.listener()
    async def on_user_update(self, before: discord.User, after: discord.User):
        if before.bot:
            return
        name_changed = before.name != after.name
        avatar_changed = before.avatar != after.avatar
        if not name_changed and not avatar_changed:
            return

        for guild in self.bot.guilds:
            if not guild.get_member(after.id):
                continue
            if name_changed:
                embed = self._base_embed("🪪 用戶名稱變更", author=after)
                embed.add_field(name="用戶", value=f"{after.mention} (`{after.id}`)", inline=False)
                embed.add_field(name="原名稱", value=f"`{before.name}`", inline=True)
                embed.add_field(name="新名稱", value=f"`{after.name}`", inline=True)
                await self._send_log(guild, "member", embed)
            if avatar_changed:
                embed = self._base_embed(
                    "🖼️ 用戶頭像變更",
                    author=after,
                    thumb_url=after.display_avatar.url if after.display_avatar else None
                )
                embed.add_field(name="用戶", value=f"{after.mention} (`{after.id}`)", inline=False)
                await self._send_log(guild, "member", embed)

    @commands.Cog.listener()
    async def on_member_ban(self, guild: discord.Guild, user: discord.User):
        mod = await fetch_audit_moderator(guild, discord.AuditLogAction.ban, user.id)
        embed = self._base_embed("🔨 成員已被停權 (Ban)", author=user)
        embed.add_field(name="停權對象", value=f"{user.mention} (`{user.name}` / `{user.id}`)", inline=False)
        if mod:
            embed.add_field(name="操作人員", value=f"{mod.mention} (`{mod.id}`)", inline=True)
        await self._send_log(guild, "member", embed)

    @commands.Cog.listener()
    async def on_member_unban(self, guild: discord.Guild, user: discord.User):
        mod = await fetch_audit_moderator(guild, discord.AuditLogAction.unban, user.id)
        embed = self._base_embed("🔓 成員已解除停權 (Unban)", author=user)
        embed.add_field(name="解除對象", value=f"{user.mention} (`{user.name}` / `{user.id}`)", inline=False)
        if mod:
            embed.add_field(name="操作人員", value=f"{mod.mention} (`{mod.id}`)", inline=True)
        await self._send_log(guild, "member", embed)

    # ==================== 5. Voice Events ====================

    @commands.Cog.listener()
    async def on_voice_state_update(self, member: discord.Member, before: discord.VoiceState, after: discord.VoiceState):
        if member.bot:
            return
        if before.channel == after.channel:
            # 同一個頻道裡的狀態變化：開關麥、拒聽、伺服器靜音、直播、視訊
            if after.channel is None:
                return
            changes = []
            for attr, on_text, off_text in (
                ("self_mute", "閉麥", "開麥"),
                ("self_deaf", "拒聽", "取消拒聽"),
                ("mute", "被伺服器靜音", "解除伺服器靜音"),
                ("deaf", "被伺服器拒聽", "解除伺服器拒聽"),
                ("self_stream", "開始直播", "結束直播"),
                ("self_video", "開啟視訊", "關閉視訊"),
            ):
                b_val, a_val = getattr(before, attr, False), getattr(after, attr, False)
                if bool(b_val) != bool(a_val):
                    changes.append(on_text if a_val else off_text)
            if not changes:
                return
            embed = self._base_embed("🎚️ 語音狀態變更", author=member)
            embed.add_field(name="成員", value=f"{member.mention} (`{member.id}`)", inline=True)
            embed.add_field(name="語音頻道", value=after.channel.mention, inline=True)
            embed.add_field(name="變更", value="、".join(changes), inline=False)
            await self._send_log(member.guild, "voice", embed, after.channel.id)
            return

        if before.channel is None and after.channel is not None:
            embed = self._base_embed("🎙️ 加入語音頻道", author=member)
            embed.add_field(name="成員", value=f"{member.mention} (`{member.id}`)", inline=True)
            embed.add_field(name="語音頻道", value=after.channel.mention, inline=True)
            await self._send_log(member.guild, "voice", embed, after.channel.id)

        elif before.channel is not None and after.channel is None:
            embed = self._base_embed("🔇 離開語音頻道", author=member)
            embed.add_field(name="成員", value=f"{member.mention} (`{member.id}`)", inline=True)
            embed.add_field(name="原語音頻道", value=before.channel.mention, inline=True)
            await self._send_log(member.guild, "voice", embed, before.channel.id)

        elif before.channel is not None and after.channel is not None:
            embed = self._base_embed("🔀 切換語音頻道", author=member)
            embed.add_field(name="成員", value=f"{member.mention} (`{member.id}`)", inline=False)
            embed.add_field(name="原頻道", value=before.channel.mention, inline=True)
            embed.add_field(name="新頻道", value=after.channel.mention, inline=True)
            await self._send_log(member.guild, "voice", embed, after.channel.id)

    # ==================== 斜線指令區 ====================

    @app_commands.command(name="開啟日誌", description="開啟伺服器後台日誌紀錄（可自訂日誌頻道與忽略頻道）")
    @app_commands.describe(
        日誌頻道="接收後台日誌的文字頻道（不填則為當前頻道）",
        忽略頻道="（可選）要忽略不記錄訊息／部分事件的頻道（可用空白或逗號分隔多個頻道提及或 ID）"
    )
    @is_bot_admin()
    async def enable_server_logging(
        self,
        interaction: discord.Interaction,
        日誌頻道: discord.TextChannel = None,
        忽略頻道: str = None
    ):
        if not interaction.guild:
            return
        target_ch = 日誌頻道 or interaction.channel
        if not isinstance(target_ch, discord.TextChannel):
            await interaction.response.send_message(
                "<a:rivory_cross:1574809561204916264> 請選擇有效的文字頻道。",
                ephemeral=True
            )
            return

        ignored_list = []
        if 忽略頻道:
            tokens = re.findall(r"\d+", 忽略頻道)
            for t in tokens:
                cid = int(t)
                if cid not in ignored_list:
                    ignored_list.append(cid)

        with get_conn() as conn:
            conn.execute("""
                INSERT OR REPLACE INTO server_log_settings (
                    guild_id, enabled, default_channel_id, member_channel_id,
                    server_channel_id, voice_channel_id, message_channel_id,
                    join_leave_channel_id, ignored_channels
                )
                VALUES (?, 1, ?, NULL, NULL, NULL, NULL, NULL, ?)
            """, (interaction.guild.id, target_ch.id, json.dumps(ignored_list)))
            conn.commit()

        ignored_disp = "、".join(f"<#{cid}>" for cid in ignored_list) if ignored_list else "無"
        embed = discord.Embed(
            title="<a:rivory_tick:1574809294598053929> 伺服器後台日誌已開啟",
            description=(
                f"已設定預設日誌頻道：{target_ch.mention}\n"
                f"忽略頻道：{ignored_disp}\n\n"
                "目前支援 **26 項**後台監聽紀錄，並可隨時使用 `/日誌分流` 將不同類別分流至不同頻道！"
            ),
            color=discord.Color.from_str(DEFAULT_EMBED_COLOR)
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="日誌分流", description="（選用）將特定類型的後台日誌分流至不同頻道，或設定忽略頻道")
    @app_commands.describe(
        類別="選擇要單獨指定頻道的日誌類別",
        頻道="目標頻道（不填則恢復發送至預設日誌頻道）"
    )
    @app_commands.choices(類別=[
        app_commands.Choice(name="💬 訊息日誌 (Message Log)", value="message_channel_id"),
        app_commands.Choice(name="👤 成員變動日誌 (Member Log)", value="member_channel_id"),
        app_commands.Choice(name="🚪 成員進出日誌 (Join/Leave Log)", value="join_leave_channel_id"),
        app_commands.Choice(name="🏰 伺服器設定日誌 (Server Log)", value="server_channel_id"),
        app_commands.Choice(name="🎙️ 語音頻道日誌 (Voice Log)", value="voice_channel_id"),
        app_commands.Choice(name="🚫 加入／移除忽略頻道", value="ignore")
    ])
    @is_bot_admin()
    async def route_server_logging(
        self,
        interaction: discord.Interaction,
        類別: app_commands.Choice[str],
        頻道: discord.TextChannel = None
    ):
        with get_conn() as conn:
            row = conn.execute(
                "SELECT default_channel_id, ignored_channels FROM server_log_settings WHERE guild_id = ?",
                (interaction.guild.id,)
            ).fetchone()
            if not row:
                await interaction.response.send_message(
                    "⚠️ 請先使用 `/開啟日誌` 設定預設日誌頻道。",
                    ephemeral=True
                )
                return

            if 類別.value == "ignore":
                if not 頻道:
                    await interaction.response.send_message("⚠️ 請選擇要加入或移除忽略的頻道。", ephemeral=True)
                    return
                ignored = set(json.loads(row[1])) if row[1] else set()
                if 頻道.id in ignored:
                    ignored.remove(頻道.id)
                    msg = f"<a:rivory_tick:1574809294598053929> 已將 {頻道.mention} **移出**日誌忽略名單。"
                else:
                    ignored.add(頻道.id)
                    msg = f"<a:rivory_tick:1574809294598053929> 已將 {頻道.mention} **加入**日誌忽略名單。"
                conn.execute(
                    "UPDATE server_log_settings SET ignored_channels = ? WHERE guild_id = ?",
                    (json.dumps(list(ignored)), interaction.guild.id)
                )
                conn.commit()
                await interaction.response.send_message(msg, ephemeral=True)
                return

            col_name = 類別.value
            ch_id = 頻道.id if 頻道 else None
            conn.execute(
                f"UPDATE server_log_settings SET {col_name} = ? WHERE guild_id = ?",
                (ch_id, interaction.guild.id)
            )
            conn.commit()

        target_desc = 頻道.mention if 頻道 else "預設日誌頻道"
        await interaction.response.send_message(
            f"<a:rivory_tick:1574809294598053929> 已將 **{類別.name}** 指向 {target_desc}。",
            ephemeral=True
        )

    @app_commands.command(name="關閉日誌", description="關閉本伺服器的後台日誌監聽系統（管理員專用）")
    @is_bot_admin()
    async def disable_server_logging(self, interaction: discord.Interaction):
        with get_conn() as conn:
            conn.execute("UPDATE server_log_settings SET enabled = 0 WHERE guild_id = ?", (interaction.guild.id,))
            conn.commit()
        await interaction.response.send_message(
            "<a:rivory_tick:1574809294598053929> 已關閉本伺服器的後台日誌系統。",
            ephemeral=True)

    async def _ch_audit_actor(self, guild: discord.Guild, target_id: int, actions: list):
        """從審核日誌找是誰動了這個頻道。
        只查跟這次變更有關的那幾種紀錄（權限變更查 overwrite_*、其他查 channel_update），
        15 秒內、對象是這個頻道的裡面取時間最新的一筆。
        原本是依固定順序找到第一筆就回傳、時間窗 60 秒：60 秒內有人改過名，權限變更就會記成改名的那個人。"""
        me = guild.me
        if not me or not me.guild_permissions.view_audit_log:
            return None
        now = datetime.datetime.now(datetime.timezone.utc)
        best = None
        for act in dict.fromkeys(a for a in actions if a is not None):
            try:
                async for entry in guild.audit_logs(limit=8, action=act):
                    if (now - entry.created_at).total_seconds() > 15:
                        continue
                    t_id = getattr(entry.target, "id", None)
                    extra_ch_id = getattr(getattr(entry, "extra", None), "channel", None)
                    extra_ch_id = getattr(extra_ch_id, "id", extra_ch_id)
                    if t_id == target_id or extra_ch_id == target_id:
                        if best is None or entry.created_at > best.created_at:
                            best = entry
            except (discord.Forbidden, discord.HTTPException):
                continue
        return best.user if best else None

    @commands.Cog.listener()
    async def on_guild_channel_create(self, channel: discord.abc.GuildChannel):
        guild = getattr(channel, "guild", None)
        if not guild:
            return
        actor = await self._ch_audit_actor(guild, channel.id, [discord.AuditLogAction.channel_create])
        tz_hk = datetime.timezone(datetime.timedelta(hours=8))
        now_hk = datetime.datetime.now(tz_hk).strftime("%Y-%m-%d %H:%M:%S")
        cat_name = channel.category.name if getattr(channel, "category", None) else "無分類"

        embed = discord.Embed(
            title="📁 新增頻道與權限審查",
            color=0xD5EEFF,
            timestamp=datetime.datetime.now(datetime.timezone.utc),
        )
        embed.add_field(name="頻道名稱", value=f"{getattr(channel, 'mention', channel.name)} (`{channel.id}`)", inline=False)
        embed.add_field(name="類型／分類", value=f"`{type(channel).__name__}` ｜ `{cat_name}`", inline=True)
        embed.add_field(name="操作者", value=actor.mention if actor else "未知（未能於審核日誌確認）", inline=True)

        ow_lines = _ch_create_ow_lines(getattr(channel, "overwrites", {}) or {})
        embed.add_field(
            name="初始權限覆寫審查",
            value="\n".join(ow_lines)[:1024] if ow_lines else "沿用伺服器／分類預設權限（無額外覆寫）",
            inline=False,
        )
        embed.set_footer(text=f"UTC+8 • {now_hk}")
        await self._send_log(guild, "server", embed)

    @commands.Cog.listener()
    async def on_guild_channel_update(self, before: discord.abc.GuildChannel, after: discord.abc.GuildChannel):
        guild = getattr(after, "guild", None) or getattr(before, "guild", None)
        if not guild:
            return

        details = []
        if getattr(before, "name", None) != getattr(after, "name", None):
            details.append(f"• **頻道名稱**：`{before.name}` → `{after.name}`")

        b_cat = before.category.name if getattr(before, "category", None) else "無分類"
        a_cat = after.category.name if getattr(after, "category", None) else "無分類"
        if b_cat != a_cat:
            details.append(f"• **所屬分類**：`{b_cat}` → `{a_cat}`")

        b_topic = getattr(before, "topic", None)
        a_topic = getattr(after, "topic", None)
        if b_topic != a_topic:
            details.append(f"• **頻道主題**：`{b_topic or '無'}` → `{a_topic or '無'}`")

        b_slow = getattr(before, "slowmode_delay", None)
        a_slow = getattr(after, "slowmode_delay", None)
        if b_slow != a_slow:
            details.append(f"• **慢速模式**：`{b_slow or 0}s` → `{a_slow or 0}s`")

        b_nsfw = getattr(before, "nsfw", None)
        a_nsfw = getattr(after, "nsfw", None)
        if b_nsfw != a_nsfw:
            details.append(f"• **限制級 (NSFW)**：`{'開啟' if b_nsfw else '關閉'}` → `{'開啟' if a_nsfw else '關閉'}`")

        perm_changes = _ch_diff_ow_lines(
            getattr(before, "overwrites", {}) or {},
            getattr(after, "overwrites", {}) or {},
        )

        if not details and not perm_changes:
            return

        # 3 秒內相同頻道與相同變更內容去重，避免 Discord 連續觸發導致連發兩鋪
        sig_key = (after.id, tuple(details), tuple(perm_changes))
        now_ts = datetime.datetime.now(datetime.timezone.utc).timestamp()
        if not hasattr(self, "_recent_ch_update_sigs"):
            self._recent_ch_update_sigs = {}
        self._recent_ch_update_sigs = {k: t for k, t in self._recent_ch_update_sigs.items() if now_ts - t < 3.0}
        last_ts = self._recent_ch_update_sigs.get(sig_key, 0.0)
        if now_ts - last_ts < 3.0:
            return
        self._recent_ch_update_sigs[sig_key] = now_ts

        A = discord.AuditLogAction
        audit_actions = []
        if perm_changes:
            audit_actions += [getattr(A, "overwrite_create", None), getattr(A, "overwrite_update", None), getattr(A, "overwrite_delete", None)]
        if details:
            audit_actions.append(A.channel_update)
        actor = await self._ch_audit_actor(guild, after.id, audit_actions)
        tz_hk = datetime.timezone(datetime.timedelta(hours=8))
        now_hk = datetime.datetime.now(tz_hk).strftime("%Y-%m-%d %H:%M:%S")

        embed = discord.Embed(
            title="🔧 頻道更新與權限審查",
            color=0xD5EEFF,
            timestamp=datetime.datetime.now(datetime.timezone.utc),
        )
        embed.add_field(name="目標頻道", value=f"{getattr(after, 'mention', after.name)} (`{after.id}`)", inline=False)
        embed.add_field(name="操作者", value=actor.mention if actor else "未知（未能於審核日誌確認）", inline=True)

        if details:
            embed.add_field(name="基本設定變更", value="\n".join(details)[:1024], inline=False)

        embed.add_field(
            name="權限變更明細",
            value="\n".join(perm_changes)[:1024] if perm_changes else "無權限覆寫增減或權限未實質變更",
            inline=False,
        )
        embed.set_footer(text=f"UTC+8 • {now_hk}")
        await self._send_log(guild, "server", embed)

async def setup(bot):
    await bot.add_cog(ServerLoggingCog(bot))
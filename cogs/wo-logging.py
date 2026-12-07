import asyncio
import datetime
import json
import discord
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


async def _emit_full_channel_update(cog, before: discord.abc.GuildChannel, after: discord.abc.GuildChannel):
    changes = []
    if getattr(before, "name", None) != getattr(after, "name", None):
        changes.append(f"名稱：`{before.name}` → `{after.name}`")
    if getattr(before, "topic", None) != getattr(after, "topic", None):
        changes.append("主題／說明已變更")
    if getattr(before, "nsfw", None) != getattr(after, "nsfw", None):
        changes.append(f"年齡限制：`{before.nsfw}` → `{after.nsfw}`")
    if getattr(before, "slowmode_delay", None) != getattr(after, "slowmode_delay", None):
        changes.append(f"慢速模式：`{before.slowmode_delay}s` → `{after.slowmode_delay}s`")
    if getattr(before, "category", None) != getattr(after, "category", None):
        b_cat = before.category.name if before.category else "無"
        a_cat = after.category.name if after.category else "無"
        changes.append(f"分類：`{b_cat}` → `{a_cat}`")

    perm_fields = _format_overwrite_diff(before, after) if "_format_overwrite_diff" in globals() else []
    if not changes and not perm_fields:
        return

    guild = after.guild
    channel = None
    for fn_name in ("get_log_channel", "_get_log_channel"):
        fn = getattr(cog, fn_name, None)
        if callable(fn):
            for key in ("channel", "server", "guild", "member", "config", "general", "log"):
                try:
                    res = fn(guild, key)
                    if hasattr(res, "__await__"):
                        res = await res
                    if res is not None:
                        channel = res
                        break
                except Exception:
                    continue
            if channel is None:
                try:
                    res = fn(guild)
                    if hasattr(res, "__await__"):
                        res = await res
                    channel = res
                except Exception:
                    pass
            if channel is not None:
                break

    if channel is None:
        return

    actor_str = "未知／系統或自動操作"
    if "_get_channel_actor" in globals():
        actor_str = await _get_channel_actor(guild, after.id)

    now_hk = datetime.now(timezone(timedelta(hours=8))).strftime("%Y/%m/%d %H:%M:%S (UTC+8)")
    embed = discord.Embed(title="🔧 頻道已更新", color=0xD5EEFF)
    embed.add_field(name="目標頻道", value=f"{after.mention} (`{after.id}`)", inline=False)
    if changes:
        embed.add_field(name="變更內容", value="\n".join(changes), inline=False)
    for f_name, f_val in perm_fields:
        embed.add_field(name=f_name, value=f_val, inline=False)
    embed.add_field(name="操作人員", value=actor_str, inline=False)
    embed.add_field(name="時間", value=now_hk, inline=False)

    try:
        await channel.send(embed=embed)
    except (discord.Forbidden, discord.HTTPException):
        pass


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
    async def on_guild_channel_create(self, channel: discord.abc.GuildChannel):
        mod = await fetch_audit_moderator(channel.guild, discord.AuditLogAction.channel_create, channel.id)
        embed = self._base_embed("➕ 頻道已建立", guild=channel.guild)
        embed.add_field(name="頻道名稱", value=f"{channel.mention} (`{channel.name}` / `{channel.id}`)", inline=False)
        if mod:
            embed.add_field(name="操作人員", value=f"{mod.mention} (`{mod.id}`)", inline=True)
        await self._send_log(channel.guild, "server", embed)

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel):
        mod = await fetch_audit_moderator(channel.guild, discord.AuditLogAction.channel_delete, channel.id)
        embed = self._base_embed("➖ 頻道已刪除", guild=channel.guild)
        embed.add_field(name="頻道名稱", value=f"`#{channel.name}` (`{channel.id}`)", inline=False)
        if mod:
            embed.add_field(name="操作人員", value=f"{mod.mention} (`{mod.id}`)", inline=True)
        await self._send_log(channel.guild, "server", embed)

    @commands.Cog.listener()
    async def on_guild_channel_update(self, before: discord.abc.GuildChannel, after: discord.abc.GuildChannel):
        await _emit_full_channel_update(self, before, after)

        changes = []
        if before.name != after.name:
            changes.append(f"名稱：`{before.name}` ➔ `{after.name}`")
        if getattr(before, "topic", None) != getattr(after, "topic", None):
            changes.append(f"主題：`{before.topic or '無'}` ➔ `{after.topic or '無'}`")
        if getattr(before, "slowmode_delay", None) != getattr(after, "slowmode_delay", None):
            changes.append(f"慢速模式：`{before.slowmode_delay}秒` ➔ `{after.slowmode_delay}秒`")
        if not changes:
            return
        mod = await fetch_audit_moderator(after.guild, discord.AuditLogAction.channel_update, after.id)
        embed = self._base_embed("🔧 頻道已更新", guild=after.guild)
        embed.add_field(name="目標頻道", value=f"{after.mention} (`{after.id}`)", inline=False)
        embed.add_field(name="變更內容", value="\n".join(changes)[:1024], inline=False)
        if mod:
            embed.add_field(name="操作人員", value=f"{mod.mention} (`{mod.id}`)", inline=True)
        await self._send_log(after.guild, "server", embed)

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
        if member.bot or before.channel == after.channel:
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
            ephemeral=True
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(ServerLoggingCog(bot))
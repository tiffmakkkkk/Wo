import datetime
import random
import time
import discord
from discord import app_commands
from discord.ext import commands, tasks
from database import DEFAULT_EMBED_COLOR, HK_TZ, get_conn, has_bot_admin_permission, is_bot_admin

TICK_EMOJI = "<a:rivory_tick:1580161845518536824>"
CROSS_EMOJI = "<a:rivory_cross:1580161520191672433>"
WARN_EMOJI = "<a:warn:1580161540601151538>"
LETTER_EMOJI = "<:letter:1583351241398820885>"
ARROE_EMOJI = "<a:Double_headed_arrow:1580161597698084934>"
BIN_EMOJI = "<:Bin:1583354336715612181>"
CAKE_EMOJI = "<:Birthday_cake:1583361216204636262>"
POPPER_EMOJI = "<a:party_popper:1583363944679215125>"
MELODY_EMOJI = "<:Melody:1583370088243798139>"

DEFAULT_XP_MIN = 15
DEFAULT_XP_MAX = 25
DEFAULT_COOLDOWN = 60
DEFAULT_LEVELUP_MSG = "{POPPER_EMOJI} 恭喜 {mention} 升至 **Lv.{level}**！"


def _xp_for_next_level(level: int) -> int:
    return 5 * (level ** 2) + 50 * level + 100


def _total_xp_for_level(target_level: int) -> int:
    """回傳達到指定等級所需的累計總經驗值（Lv.0 為 0）"""
    lvl = max(0, int(target_level))
    total = 0
    for l in range(lvl):
        total += _xp_for_next_level(l)
    return total


def _calc_level_from_total_xp(total_xp: int) -> tuple[int, int, int]:
    """回傳 (目前等級, 當前等級已累積經驗, 升下一級所需經驗)"""
    level = 0
    remaining = max(0, int(total_xp))
    while True:
        needed = _xp_for_next_level(level)
        if remaining < needed:
            return level, remaining, needed
        remaining -= needed
        level += 1


def _ensure_level_card_table(conn) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS level_card_settings (
            guild_id INTEGER PRIMARY KEY,
            title_template TEXT DEFAULT '',
            color_hex TEXT DEFAULT '',
            thumbnail_url TEXT DEFAULT '',
            bar_chars TEXT DEFAULT ''
        )
        """
    )


def _get_level_card_config(conn, guild_id: int) -> dict:
    _ensure_level_card_table(conn)
    row = conn.execute(
        """
        SELECT title_template, color_hex, thumbnail_url, bar_chars
        FROM level_card_settings WHERE guild_id = ?
        """,
        (guild_id,),
    ).fetchone()
    if not row:
        return {
            "title_template": "",
            "color_hex": "",
            "thumbnail_url": "",
            "bar_chars": "",
        }
    return {
        "title_template": row[0] or "",
        "color_hex": row[1] or "",
        "thumbnail_url": row[2] or "",
        "bar_chars": row[3] or "",
    }


def _make_progress_bar(current: int, needed: int, length: int = 12) -> str:
    ratio = min(1.0, max(0.0, current / max(1, needed)))
    filled = int(round(ratio * length))
    return "▰" * filled + "▱" * (length - filled)


def _render_custom_bar(current: int, needed: int, bar_chars: str, length: int = 12) -> str:
    ratio = min(1.0, max(0.0, current / max(1, needed)))
    filled = int(round(ratio * length))
    if bar_chars and len(bar_chars) >= 2:
        fill_ch, empty_ch = bar_chars[0], bar_chars[1]
        return fill_ch * filled + empty_ch * (length - filled)
    return _make_progress_bar(current, needed, length=length)


class LevelingCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._init_tables()

    async def cog_load(self):
        if not self.voice_xp_task.is_running():
            self.voice_xp_task.start()

    async def cog_unload(self):
        if self.voice_xp_task.is_running():
            self.voice_xp_task.cancel()

    def _init_tables(self):
        with get_conn() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS user_levels (
                    guild_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    xp INTEGER DEFAULT 0,
                    level INTEGER DEFAULT 0,
                    message_count INTEGER DEFAULT 0,
                    last_xp_ts REAL DEFAULT 0,
                    PRIMARY KEY (guild_id, user_id)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS level_settings (
                    guild_id INTEGER PRIMARY KEY,
                    enabled INTEGER DEFAULT 0,
                    announce_mode TEXT DEFAULT 'current',
                    announce_channel_id INTEGER,
                    xp_min INTEGER DEFAULT 15,
                    xp_max INTEGER DEFAULT 25,
                    cooldown_sec INTEGER DEFAULT 60,
                    levelup_msg TEXT
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS level_rewards (
                    guild_id INTEGER NOT NULL,
                    level INTEGER NOT NULL,
                    role_id INTEGER NOT NULL,
                    PRIMARY KEY (guild_id, level)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS level_ignored_channels (
                    guild_id INTEGER NOT NULL,
                    channel_id INTEGER NOT NULL,
                    PRIMARY KEY (guild_id, channel_id)
                )
                """
            )
            self._repair_voice_written_rows(conn)
            conn.commit()

    @staticmethod
    def _repair_voice_written_rows(conn) -> int:
        rows = conn.execute("SELECT guild_id, user_id, xp, level FROM user_levels").fetchall()
        fixed = 0
        for guild_id, user_id, xp, level in rows:
            xp = max(0, int(xp or 0))
            level = max(0, int(level or 0))
            calc_level, _, _ = _calc_level_from_total_xp(xp)
            if calc_level < level:
                conn.execute(
                    "UPDATE user_levels SET xp = ? WHERE guild_id = ? AND user_id = ?",
                    (_total_xp_for_level(level) + xp, guild_id, user_id),
                )
                fixed += 1
        if fixed:
            print(f"[等級] 已修補 {fixed} 筆語音經驗寫壞的經驗值")
        return fixed

    def _get_settings(self, guild_id: int) -> dict:
        with get_conn() as conn:
            row = conn.execute(
                """
                SELECT enabled, announce_mode, announce_channel_id, xp_min, xp_max, cooldown_sec, levelup_msg
                FROM level_settings
                WHERE guild_id = ?
                """,
                (guild_id,),
            ).fetchone()
        if not row:
            return {
                "enabled": 1,
                "announce_mode": "current",
                "announce_channel_id": None,
                "xp_min": DEFAULT_XP_MIN,
                "xp_max": DEFAULT_XP_MAX,
                "cooldown_sec": DEFAULT_COOLDOWN,
                "levelup_msg": DEFAULT_LEVELUP_MSG,
            }
        return {
            "enabled": row[0],
            "announce_mode": row[1] or "current",
            "announce_channel_id": row[2],
            "xp_min": row[3] if row[3] is not None else DEFAULT_XP_MIN,
            "xp_max": row[4] if row[4] is not None else DEFAULT_XP_MAX,
            "cooldown_sec": row[5] if row[5] is not None else DEFAULT_COOLDOWN,
            "levelup_msg": row[6] or DEFAULT_LEVELUP_MSG,
        }

    def _is_channel_ignored(self, guild_id: int, channel_id: int) -> bool:
        with get_conn() as conn:
            ignored = conn.execute(
                "SELECT 1 FROM level_ignored_channels WHERE guild_id = ? AND channel_id = ?",
                (guild_id, channel_id),
            ).fetchone()
            if ignored:
                return True

            for table in ("number_chain_game", "counting_game", "word_chain_game"):
                try:
                    row = conn.execute(
                        f"SELECT channel_id FROM {table} WHERE guild_id = ?",
                        (guild_id,),
                    ).fetchone()
                    if row and row[0] == channel_id:
                        return True
                except Exception:
                    pass
        return False

    async def _sync_level_roles(self, member: discord.Member, current_level: int) -> list[discord.Role]:
        with get_conn() as conn:
            rows = conn.execute(
                "SELECT level, role_id FROM level_rewards WHERE guild_id = ? AND level <= ? ORDER BY level ASC",
                (member.guild.id, current_level),
            ).fetchall()

        added_roles: list[discord.Role] = []
        me = member.guild.me
        if not me or not me.guild_permissions.manage_roles:
            return added_roles

        for _, role_id in rows:
            role = member.guild.get_role(role_id)
            if role and role < me.top_role and role not in member.roles:
                try:
                    await member.add_roles(role, reason=f"達到等級 Lv.{current_level} 自動發放獎勵身分組")
                    added_roles.append(role)
                except (discord.Forbidden, discord.HTTPException):
                    pass
        return added_roles

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or not message.guild or not isinstance(message.author, discord.Member):
            return
        if not message.content or not message.content.strip():
            return

        guild_id = message.guild.id
        cfg = self._get_settings(guild_id)
        if not cfg.get("enabled"):
            return

        if self._is_channel_ignored(guild_id, message.channel.id):
            return

        now_ts = time.time()
        user_id = message.author.id

        with get_conn() as conn:
            row = conn.execute(
                "SELECT xp, level, message_count, last_xp_ts FROM user_levels WHERE guild_id = ? AND user_id = ?",
                (guild_id, user_id),
            ).fetchone()

            cur_xp = row[0] if row else 0
            old_level = row[1] if row else 0
            msg_count = (row[2] if row else 0) + 1
            last_ts = row[3] if row else 0.0

            cooldown = max(0, int(cfg.get("cooldown_sec") or 0))
            if now_ts - last_ts < cooldown:
                conn.execute(
                    """
                    INSERT INTO user_levels (guild_id, user_id, xp, level, message_count, last_xp_ts)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(guild_id, user_id) DO UPDATE SET
                        message_count = excluded.message_count
                    """,
                    (guild_id, user_id, cur_xp, old_level, msg_count, last_ts),
                )
                conn.commit()
                return

            xp_min = max(1, int(cfg.get("xp_min") or DEFAULT_XP_MIN))
            xp_max = max(xp_min, int(cfg.get("xp_max") or DEFAULT_XP_MAX))
            gained = random.randint(xp_min, xp_max)
            new_xp = cur_xp + gained
            new_level, _, _ = _calc_level_from_total_xp(new_xp)

            conn.execute(
                """
                INSERT INTO user_levels (guild_id, user_id, xp, level, message_count, last_xp_ts)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(guild_id, user_id) DO UPDATE SET
                    xp = excluded.xp,
                    level = excluded.level,
                    message_count = excluded.message_count,
                    last_xp_ts = excluded.last_xp_ts
                """,
                (guild_id, user_id, new_xp, new_level, msg_count, now_ts),
            )
            conn.commit()

        if new_level > old_level:
            granted_roles = await self._sync_level_roles(message.author, new_level)
            current_ch = message.channel if isinstance(message.channel, discord.TextChannel) else None
            await self._announce_level_up(message.author, new_level, granted_roles, cfg, current_ch)

    async def _announce_level_up(
        self,
        member: discord.Member,
        new_level: int,
        granted_roles: list[discord.Role],
        cfg: dict,
        current_ch,
    ) -> None:
        if not cfg.get("enabled"):
            return

        mode = cfg.get("announce_mode") or "current"
        if mode == "off":
            return

        target_ch = None
        if mode == "channel" and cfg.get("announce_channel_id"):
            ch = member.guild.get_channel(cfg["announce_channel_id"])
            if isinstance(ch, discord.TextChannel):
                target_ch = ch
        if target_ch is None:
            target_ch = current_ch
        if target_ch is None:
            return

        tpl = cfg.get("levelup_msg") or DEFAULT_LEVELUP_MSG
        msg_text = (
            tpl.replace("{mention}", member.mention)
            .replace("{user}", member.display_name)
            .replace("{level}", str(new_level))
        )
        if granted_roles:
            roles_str = "、".join(r.mention for r in granted_roles)
            msg_text += f"\n{POPPER_EMOJI} 已自動解鎖獎勵身分組：{roles_str}"
        try:
            await target_ch.send(msg_text)
        except (discord.Forbidden, discord.HTTPException):
            pass

    @app_commands.command(name="等級", description="查詢自己或指定成員的目前等級、經驗值與排行榜名次")
    @app_commands.describe(成員="（可選）要查詢的伺服器成員（不填則查詢自己）")
    async def check_level(self, interaction: discord.Interaction, 成員: discord.Member = None):
        if not interaction.guild:
            return
        target = 成員 or interaction.user
        with get_conn() as conn:
            row = conn.execute(
                "SELECT xp, level, message_count FROM user_levels WHERE guild_id = ? AND user_id = ?",
                (interaction.guild.id, target.id),
            ).fetchone()
            total_xp = row[0] if row else 0
            msg_count = row[2] if row else 0

            higher_count = conn.execute(
                "SELECT COUNT(*) FROM user_levels WHERE guild_id = ? AND xp > ?",
                (interaction.guild.id, total_xp),
            ).fetchone()[0]

        rank_num = higher_count + 1
        level, cur_lvl_xp, next_lvl_xp = _calc_level_from_total_xp(total_xp)
        with get_conn() as conn:
            card_cfg = _get_level_card_config(conn, interaction.guild.id)

        bar = _render_custom_bar(cur_lvl_xp, next_lvl_xp, card_cfg["bar_chars"], length=12)
        pct = int((cur_lvl_xp / max(1, next_lvl_xp)) * 100)
        now_str = datetime.datetime.now(HK_TZ).strftime("%Y/%m/%d %H:%M")

        raw_title = card_cfg["title_template"].strip()
        if raw_title:
            card_title = (
                raw_title.replace("{user}", target.mention)
                .replace("{name}", target.display_name)
                .replace("{level}", str(level))
                .replace("{rank}", str(rank_num))
            )
        else:
            card_title = f"{MELODY_EMOJI} {target.display_name} 的等級檔案"

        color_str = card_cfg["color_hex"].strip() or DEFAULT_EMBED_COLOR
        try:
            embed_color = discord.Color.from_str(color_str)
        except ValueError:
            embed_color = discord.Color.from_str(DEFAULT_EMBED_COLOR)

        embed = discord.Embed(
            title=card_title,
            color=embed_color,
        )
        thumb_cfg = card_cfg["thumbnail_url"].strip()
        if thumb_cfg.lower() in ("none", "off", "清除", "關閉"):
            pass
        elif thumb_cfg.startswith(("http://", "https://")):
            embed.set_thumbnail(url=thumb_cfg)
        elif target.display_avatar:
            embed.set_thumbnail(url=target.display_avatar.url)
        embed.add_field(name="目前等級", value=f"**`Lv.{level}`**", inline=True)
        embed.add_field(name="伺服器排名", value=f"**`#{rank_num}`**", inline=True)
        embed.add_field(name="累計發言數", value=f"**`{msg_count}`** 則", inline=True)
        embed.add_field(
            name=f"升級進度（{cur_lvl_xp} / {next_lvl_xp} EXP · {pct}%）",
            value=f"`{bar}`\n總經驗值：**`{total_xp}`** EXP",
            inline=False,
        )
        embed.set_footer(text=f"查詢時間：{now_str} (UTC+8)")
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="等級排行", description="查看本伺服器經驗值與等級排行榜前 15 名")
    async def level_leaderboard(self, interaction: discord.Interaction):
        if not interaction.guild:
            return
        with get_conn() as conn:
            rows = conn.execute(
                """
                SELECT user_id, xp, message_count
                FROM user_levels
                WHERE guild_id = ? AND xp > 0
                ORDER BY xp DESC
                LIMIT 15
                """,
                (interaction.guild.id,),
            ).fetchall()

        if not rows:
            await interaction.response.send_message(
                f"{CROSS_EMOJI} 目前尚無任何成員的經驗值記錄，在頻道聊天即可開始累積經驗！",
                ephemeral=True,
            )
            return

        medals = {1: "🥇", 2: "🥈", 3: "🥉"}
        lines = []
        for idx, (uid, xp, msg_cnt) in enumerate(rows, start=1):
            lvl, _, _ = _calc_level_from_total_xp(xp)
            prefix = medals.get(idx, f"`#{idx:02d}`")
            member = interaction.guild.get_member(uid)
            name_disp = member.mention if member else f"<@{uid}>"
            lines.append(f"{prefix} {name_disp} — **Lv.{lvl}**（`{xp}` EXP · `{msg_cnt}` 則訊息）")

        now_str = datetime.datetime.now(HK_TZ).strftime("%Y/%m/%d %H:%M")
        embed = discord.Embed(
            title=f"🏆 {interaction.guild.name} · 等級排行榜",
            description="\n".join(lines),
            color=discord.Color.from_str(DEFAULT_EMBED_COLOR),
        )
        embed.set_footer(text=f"統計時間：{now_str} (UTC+8)")
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="設定等級系統", description="設定等級系統開關、升級通知方式、經驗值區間與冷卻時間（管理員專用）")
    @app_commands.describe(
        啟用="是否啟用發言與語音獲得經驗值",
        通知方式="升級通知發送位置（當前發言頻道 / 指定頻道 / 關閉通知）",
        通知頻道="當通知方式選「指定頻道」時，指定發送升級通知的文字頻道",
        每次最少經驗="每次發言獲得的最少 EXP（預設 15）",
        每次最多經驗="每次發言獲得的最多 EXP（預設 25）",
        冷卻秒數="獲得經驗值的冷卻秒數（預設 60 秒）",
        升級賀詞="自訂升級通知文字（支援 {mention} {user} {level}）",
    )
    @app_commands.choices(
        通知方式=[
            app_commands.Choice(name="在當前發言頻道通知", value="current"),
            app_commands.Choice(name="統一發送到指定頻道", value="channel"),
            app_commands.Choice(name="靜默升級（不發通知）", value="off"),
        ]
    )
    async def configure_leveling(
        self,
        interaction: discord.Interaction,
        啟用: bool = True,
        通知方式: app_commands.Choice[str] = None,
        通知頻道: discord.TextChannel = None,
        每次最少經驗: app_commands.Range[int, 1, 500] = None,
        每次最多經驗: app_commands.Range[int, 1, 1000] = None,
        冷卻秒數: app_commands.Range[int, 0, 3600] = None,
        升級賀詞: str = None,
    ):
        if not has_bot_admin_permission(interaction):
            await interaction.response.send_message(
                f"{CROSS_EMOJI} 權限不足！只有伺服器管理員或「團內管理員」可使用此指令。",
                ephemeral=True,
            )
            return

        cfg = self._get_settings(interaction.guild.id)
        mode_val = 通知方式.value if 通知方式 else cfg["announce_mode"]
        ch_val = 通知頻道.id if 通知頻道 else cfg["announce_channel_id"]
        min_val = 每次最少經驗 if 每次最少經驗 is not None else cfg["xp_min"]
        max_val = 每次最多經驗 if 每次最多經驗 is not None else cfg["xp_max"]
        if max_val < min_val:
            max_val = min_val
        cd_val = 冷卻秒數 if 冷卻秒數 is not None else cfg["cooldown_sec"]
        msg_val = 升級賀詞.strip() if 升級賀詞 is not None else cfg["levelup_msg"]

        with get_conn() as conn:
            conn.execute(
                """
                INSERT INTO level_settings (
                    guild_id, enabled, announce_mode, announce_channel_id, xp_min, xp_max, cooldown_sec, levelup_msg
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(guild_id) DO UPDATE SET
                    enabled = excluded.enabled,
                    announce_mode = excluded.announce_mode,
                    announce_channel_id = excluded.announce_channel_id,
                    xp_min = excluded.xp_min,
                    xp_max = excluded.xp_max,
                    cooldown_sec = excluded.cooldown_sec,
                    levelup_msg = excluded.levelup_msg
                """,
                (
                    interaction.guild.id,
                    1 if 啟用 else 0,
                    mode_val,
                    ch_val,
                    min_val,
                    max_val,
                    cd_val,
                    msg_val,
                ),
            )
            conn.commit()

        mode_labels = {
            "current": "在當前發言頻道通知",
            "channel": f"指定頻道（<#{ch_val}>）" if ch_val else "指定頻道（尚未指定，暫用當前頻道）",
            "off": "靜默升級（不發通知）",
        }
        embed = discord.Embed(
            title=f"{TICK_EMOJI} 等級系統設定已更新",
            color=discord.Color.from_str(DEFAULT_EMBED_COLOR),
        )
        embed.add_field(name="系統狀態", value="已啟用" if 啟用 else "已停用（文字與語音均暫停計算）", inline=True)
        embed.add_field(name="經驗值區間", value=f"`{min_val} ~ {max_val}` EXP", inline=True)
        embed.add_field(name="冷卻時間", value=f"`{cd_val}` 秒", inline=True)
        embed.add_field(name="升級通知方式", value=mode_labels.get(mode_val, mode_val), inline=False)
        embed.add_field(name="升級賀詞模板", value=msg_val, inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="等級免算頻道", description="將指定頻道加入或移出「不計算經驗值名單」（管理員專用）")
    @app_commands.describe(頻道="要切換免算狀態的文字頻道（系統已自動排除數數與詞語接龍頻道）")
    async def toggle_ignored_channel(self, interaction: discord.Interaction, 頻道: discord.TextChannel):
        if not has_bot_admin_permission(interaction):
            await interaction.response.send_message(
                f"{WARN_EMOJI} 權限不足！只有伺服器管理員或「團內管理員」可使用此指令。",
                ephemeral=True,
            )
            return

        with get_conn() as conn:
            exists = conn.execute(
                "SELECT 1 FROM level_ignored_channels WHERE guild_id = ? AND channel_id = ?",
                (interaction.guild.id, 頻道.id),
            ).fetchone()
            if exists:
                conn.execute(
                    "DELETE FROM level_ignored_channels WHERE guild_id = ? AND channel_id = ?",
                    (interaction.guild.id, 頻道.id),
                )
                action_text = f"已將 {頻道.mention} **移出**免算名單，現在於該頻道發言可正常獲得經驗值。"
            else:
                conn.execute(
                    "INSERT INTO level_ignored_channels (guild_id, channel_id) VALUES (?, ?)",
                    (interaction.guild.id, 頻道.id),
                )
                action_text = f"已將 {頻道.mention} **加入**免算名單，在該頻道發言將不再計算經驗值。"
            conn.commit()

        await interaction.response.send_message(f"{TICK_EMOJI} {action_text}", ephemeral=True)

    @app_commands.command(name="等級身分組", description="設定達到指定等級自動發放的獎勵身分組（不填身分組則移除該等級獎勵）")
    @app_commands.describe(
        等級="目標等級（1 至 500）",
        身分組="（可選）達到該等級時自動發放的身分組；留空則移除該等級綁定",
    )
    async def set_level_reward(
        self,
        interaction: discord.Interaction,
        等級: app_commands.Range[int, 1, 500],
        身分組: discord.Role = None,
    ):
        if not has_bot_admin_permission(interaction):
            await interaction.response.send_message(
                f"{WARN_EMOJI} 權限不足！只有伺服器管理員或「團內管理員」可使用此指令。",
                ephemeral=True,
            )
            return

        with get_conn() as conn:
            if 身分組 is None:
                conn.execute(
                    "DELETE FROM level_rewards WHERE guild_id = ? AND level = ?",
                    (interaction.guild.id, 等級),
                )
                msg = f"{TICK_EMOJI} 已移除 **`Lv.{等級}`** 的身分組獎勵綁定。"
            else:
                conn.execute(
                    """
                    INSERT INTO level_rewards (guild_id, level, role_id)
                    VALUES (?, ?, ?)
                    ON CONFLICT(guild_id, level) DO UPDATE SET role_id = excluded.role_id
                    """,
                    (interaction.guild.id, 等級, 身分組.id),
                )
                msg = f"{TICK_EMOJI} 已設定達到 **`Lv.{等級}`** 時自動發放身分組 {身分組.mention}。"

            all_rewards = conn.execute(
                "SELECT level, role_id FROM level_rewards WHERE guild_id = ? ORDER BY level ASC",
                (interaction.guild.id,),
            ).fetchall()
            conn.commit()

        if all_rewards:
            reward_lines = [f"• **`Lv.{lvl}`** ➔ <@&{rid}>" for lvl, rid in all_rewards]
            embed = discord.Embed(
                title="🎁 目前等級獎勵身分組一覽",
                description="\n".join(reward_lines),
                color=discord.Color.from_str(DEFAULT_EMBED_COLOR),
            )
            await interaction.response.send_message(content=msg, embed=embed, ephemeral=True)
        else:
            await interaction.response.send_message(msg, ephemeral=True)

    @app_commands.command(name="調整經驗值", description="直接設定成員等級、重設等級，或加減／設定指定經驗值（管理員專用）")
    @app_commands.describe(
        成員="要調整等級或經驗值的成員",
        操作方式="選擇直接指定等級、重設歸零，或是增減／設定經驗值",
        數值="輸入目標等級（如 0 或 10）或經驗值數量（如 0 或 500）"
    )
    @app_commands.choices(操作方式=[
        app_commands.Choice(name="直接設定至指定等級", value="set_level"),
        app_commands.Choice(name="重設等級與經驗值（歸零）", value="reset_level"),
        app_commands.Choice(name="增加指定經驗值", value="add_xp"),
        app_commands.Choice(name="扣除指定經驗值", value="remove_xp"),
        app_commands.Choice(name="直接設定當前經驗值", value="set_xp")
    ])
    @is_bot_admin()
    async def adjust_member_xp(
        self,
        interaction: discord.Interaction,
        成員: discord.Member,
        操作方式: app_commands.Choice[str],
        數值: int
    ):
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return
        if 成員.bot:
            await interaction.response.send_message(
                f"{CROSS_EMOJI} 不能對機器人調整等級或經驗值。",
                ephemeral=True
            )
            return
        mode = 操作方式.value
        if 數值 < 0:
            await interaction.response.send_message(
                f"{CROSS_EMOJI} 數值不能小於 `0`。",
                ephemeral=True
            )
            return

        guild_id = interaction.guild.id
        user_id = 成員.id

        with get_conn() as conn:
            cols = [r[1] for r in conn.execute("PRAGMA table_info(user_levels)").fetchall()]
            msg_col = "total_messages" if "total_messages" in cols else ("message_count" if "message_count" in cols else None)
            if msg_col:
                row = conn.execute(
                    f"SELECT xp, level, {msg_col} FROM user_levels WHERE guild_id = ? AND user_id = ?",
                    (guild_id, user_id)
                ).fetchone()
                old_xp, old_level, total_msgs = row if row else (0, 0, 0)
            else:
                row = conn.execute(
                    "SELECT xp, level FROM user_levels WHERE guild_id = ? AND user_id = ?",
                    (guild_id, user_id)
                ).fetchone()
                old_xp, old_level, total_msgs = (row[0], row[1], 0) if row else (0, 0, 0)

            old_total_xp = max(0, int(old_xp or 0))
            old_calc_lvl, _, _ = _calc_level_from_total_xp(old_total_xp)
            old_level = max(int(old_level or 0), old_calc_lvl)

            new_total_xp = old_total_xp
            new_msgs = total_msgs

            if mode == "reset_level" or (mode == "set_level" and 數值 == 0):
                new_total_xp = 0
                if mode == "reset_level":
                    new_msgs = 0
            elif mode == "set_level":
                new_total_xp = _total_xp_for_level(max(0, 數值))
            elif mode == "add_xp":
                new_total_xp = old_total_xp + max(0, 數值)
            elif mode == "remove_xp":
                new_total_xp = max(0, old_total_xp - max(0, 數值))
            elif mode == "set_xp":
                new_total_xp = max(0, 數值)

            new_level, _, _ = _calc_level_from_total_xp(new_total_xp)
            new_xp = new_total_xp

            if msg_col:
                conn.execute(
                    f"""
                    INSERT INTO user_levels (guild_id, user_id, xp, level, {msg_col}, last_xp_ts)
                    VALUES (?, ?, ?, ?, ?, 0)
                    ON CONFLICT(guild_id, user_id) DO UPDATE SET
                        xp = excluded.xp,
                        level = excluded.level,
                        {msg_col} = excluded.{msg_col}
                    """,
                    (guild_id, user_id, new_xp, new_level, new_msgs)
                )
            else:
                conn.execute(
                    """
                    INSERT INTO user_levels (guild_id, user_id, xp, level, last_xp_ts)
                    VALUES (?, ?, ?, ?, 0)
                    ON CONFLICT(guild_id, user_id) DO UPDATE SET
                        xp = excluded.xp,
                        level = excluded.level
                    """,
                    (guild_id, user_id, new_xp, new_level)
                )

            reward_rows = conn.execute(
                "SELECT level, role_id FROM level_rewards WHERE guild_id = ? ORDER BY level ASC",
                (guild_id,)
            ).fetchall()
            conn.commit()

        granted_roles = []
        bot_top = interaction.guild.me.top_role if interaction.guild.me else None
        if bot_top:
            for req_lvl, role_id in reward_rows:
                if new_level >= req_lvl:
                    role = interaction.guild.get_role(role_id)
                    if role and role < bot_top and role not in 成員.roles:
                        try:
                            await 成員.add_roles(role, reason=f"管理員調整等級至 Lv.{new_level}，自動補發等級獎勵")
                            granted_roles.append(role.mention)
                        except (discord.Forbidden, discord.HTTPException):
                            pass

        embed = discord.Embed(
            title="{MELODY_EMOJI}等級與經驗值已調整",
            color=discord.Color.from_str(DEFAULT_EMBED_COLOR)
        )
        embed.add_field(name="目標成員", value=f"{成員.mention} (`{成員.id}`)", inline=False)
        embed.add_field(name="操作類型", value=f"{操作方式.name}（數值：`{數值}`）", inline=False)
        embed.add_field(name="調整前", value=f"Lv.**{old_level}**（`{old_xp}` XP）", inline=True)
        embed.add_field(name="調整後", value=f"Lv.**{new_level}**（`{new_xp}` 總 XP）", inline=True)
        if granted_roles:
            embed.add_field(name="自動補發獎勵身份組", value=" ".join(granted_roles), inline=False)
        embed.set_footer(text=f"操作管理員：{interaction.user.display_name}")

        await interaction.response.send_message(embed=embed)

    def _ensure_voice_xp_table(self, conn):
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS voice_xp_settings (
                guild_id INTEGER PRIMARY KEY,
                enabled INTEGER DEFAULT 0,
                xp_per_tick INTEGER DEFAULT 10,
                interval_seconds INTEGER DEFAULT 60,
                ignore_self_mute INTEGER DEFAULT 1,
                ignore_self_deaf INTEGER DEFAULT 1
            )
            """
        )

    def _get_voice_xp_config(self, conn, guild_id: int):
        self._ensure_voice_xp_table(conn)
        row = conn.execute(
            """
            SELECT enabled, xp_per_tick, interval_seconds, ignore_self_mute, ignore_self_deaf
            FROM voice_xp_settings WHERE guild_id = ?
            """,
            (guild_id,),
        ).fetchone()
        if not row:
            return (1, 10, 60, 1, 1)
        return row

    async def _grant_voice_xp_to_member(self, guild: discord.Guild, member: discord.Member, xp_gain: int):
        if member.bot or xp_gain <= 0:
            return
        guild_id = guild.id
        cfg = self._get_settings(guild_id)
        if not cfg.get("enabled"):
            return

        user_id = member.id

        with get_conn() as conn:
            cols = [r[1] for r in conn.execute("PRAGMA table_info(user_levels)").fetchall()]
            msg_col = "total_messages" if "total_messages" in cols else ("message_count" if "message_count" in cols else None)
            if msg_col:
                row = conn.execute(
                    f"SELECT xp, level, {msg_col} FROM user_levels WHERE guild_id = ? AND user_id = ?",
                    (guild_id, user_id),
                ).fetchone()
                xp, old_lvl, msgs = row if row else (0, 0, 0)
            else:
                row = conn.execute(
                    "SELECT xp, level FROM user_levels WHERE guild_id = ? AND user_id = ?",
                    (guild_id, user_id),
                ).fetchone()
                xp, old_lvl, msgs = (row[0], row[1], 0) if row else (0, 0, 0)

            xp = max(0, int(xp or 0)) + xp_gain
            lvl, _, _ = _calc_level_from_total_xp(xp)
            leveled_up = lvl > int(old_lvl or 0)

            if msg_col:
                conn.execute(
                    f"""
                    INSERT INTO user_levels (guild_id, user_id, xp, level, {msg_col}, last_xp_ts)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(guild_id, user_id) DO UPDATE SET
                        xp = excluded.xp,
                        level = excluded.level
                    """,
                    (guild_id, user_id, xp, lvl, msgs, int(datetime.datetime.now(HK_TZ).timestamp())),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO user_levels (guild_id, user_id, xp, level, last_xp_ts)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(guild_id, user_id) DO UPDATE SET
                        xp = excluded.xp,
                        level = excluded.level
                    """,
                    (guild_id, user_id, xp, lvl, int(datetime.datetime.now(HK_TZ).timestamp())),
                )

            reward_rows = conn.execute(
                "SELECT level, role_id FROM level_rewards WHERE guild_id = ? ORDER BY level ASC",
                (guild_id,),
            ).fetchall()
            conn.commit()

        granted_roles: list[discord.Role] = []
        bot_top = guild.me.top_role if guild.me else None
        if bot_top:
            for req_lvl, role_id in reward_rows:
                if lvl >= req_lvl:
                    role = guild.get_role(role_id)
                    if role and role < bot_top and role not in member.roles:
                        try:
                            await member.add_roles(role, reason=f"語音經驗值升級至 Lv.{lvl}，自動補發等級獎勵")
                            granted_roles.append(role)
                        except (discord.Forbidden, discord.HTTPException):
                            pass

        if leveled_up:
            voice_ch = member.voice.channel if member.voice else None
            await self._announce_level_up(member, lvl, granted_roles, cfg, voice_ch)
        return leveled_up, lvl

    @tasks.loop(minutes=1)
    async def voice_xp_task(self):
        for guild in self.bot.guilds:
            try:
                if not self._get_settings(guild.id).get("enabled"):
                    continue
                with get_conn() as conn:
                    enabled, xp_per_tick, _, ign_mute, ign_deaf = self._get_voice_xp_config(conn, guild.id)
                if not enabled or xp_per_tick <= 0:
                    continue
                afk_id = guild.afk_channel.id if guild.afk_channel else None
                for vc in guild.voice_channels:
                    if afk_id and vc.id == afk_id:
                        continue
                    for member in vc.members:
                        if member.bot:
                            continue
                        voice_state = member.voice
                        if not voice_state:
                            continue
                        if ign_mute and voice_state.self_mute:
                            continue
                        if ign_deaf and voice_state.self_deaf:
                            continue
                        await self._grant_voice_xp_to_member(guild, member, xp_per_tick)
            except Exception:
                pass

    @voice_xp_task.before_loop
    async def before_voice_xp_task(self):
        await self.bot.wait_until_ready()

    @app_commands.command(name="語音經驗設定", description="設定或開關語音頻道掛機／在線獲得經驗值（管理員專用）")
    @app_commands.describe(
        啟用="是否啟用語音獲得經驗值",
        每次經驗="每次結算獲得的經驗值（預設 10）"
    )
    @is_bot_admin()
    async def voice_xp_setting_cmd(
        self,
        interaction: discord.Interaction,
        啟用: bool = True,
        每次經驗: app_commands.Range[int, 1, 500] = 10,
        排除自閉麥: bool = True,
    ):
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return
        ign_val = 1 if 排除自閉麥 else 0
        with get_conn() as conn:
            self._ensure_voice_xp_table(conn)
            conn.execute(
                """
                INSERT INTO voice_xp_settings (guild_id, enabled, xp_per_tick, interval_seconds, ignore_self_mute, ignore_self_deaf)
                VALUES (?, ?, ?, 60, ?, ?)
                ON CONFLICT(guild_id) DO UPDATE SET
                    enabled = excluded.enabled,
                    xp_per_tick = excluded.xp_per_tick,
                    ignore_self_mute = excluded.ignore_self_mute,
                    ignore_self_deaf = excluded.ignore_self_deaf
                """,
                (interaction.guild.id, 1 if 啟用 else 0, int(每次經驗), ign_val, ign_val),
            )
            conn.commit()

        hk_now = datetime.datetime.now(HK_TZ).strftime("%Y-%m-%d %H:%M:%S UTC+8")
        embed = discord.Embed(
            title="🎙️ 語音經驗值設定已更新",
            color=discord.Color.from_str(DEFAULT_EMBED_COLOR),
        )
        embed.add_field(name="狀態", value="{TICK_EMOJI}已啟用" if 啟用 else "{CROSS_EMOJI}已停用", inline=True)
        embed.add_field(name="每次獲得經驗", value=f"`{每次經驗}` XP / 分鐘", inline=True)
        embed.add_field(name="排除自閉麥／AFK", value="是" if 排除自閉麥 else "否（仍排除 AFK 頻道）", inline=True)
        embed.set_footer(text=f"更新時間：{hk_now}")
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="自訂等級卡片", description="自訂 /等級 查詢卡片的標題、顏色、縮圖網址與進度條樣式（管理員專用）")
    @app_commands.describe(
        標題格式="自訂標題（可用 {name} {level} {rank}，留空維持預設）",
        顏色="自訂 Embed 色碼（如 #d5eeff，留空維持預設）",
        縮圖網址="自訂右側縮圖圖片網址（輸入 清除 可移除縮圖，留空用成員頭像）",
        進度條字元="輸入 2 個字元作為進度條填滿與空白（如 ▰▱ 或 ■□）",
        重設預設="設為 True 可還原為原本預設樣式"
    )
    @is_bot_admin()
    async def customize_level_card_cmd(
        self,
        interaction: discord.Interaction,
        標題格式: str = None,
        顏色: str = None,
        縮圖網址: str = None,
        進度條字元: str = None,
        重設預設: bool = False,
    ):
        if not interaction.guild:
            return
        with get_conn() as conn:
            cur = _get_level_card_config(conn, interaction.guild.id)
            if 重設預設:
                new_title, new_color, new_thumb, new_bar = "", "", "", ""
            else:
                new_title = cur["title_template"] if 標題格式 is None else 標題格式.strip()
                if 顏色 is None:
                    new_color = cur["color_hex"]
                else:
                    c_val = 顏色.strip()
                    if c_val and not c_val.startswith("#"):
                        c_val = "#" + c_val
                    if c_val:
                        try:
                            discord.Color.from_str(c_val)
                        except ValueError:
                            await interaction.response.send_message(
                                f"{CROSS_EMOJI} 色碼格式無效，請輸入正確的 Hex 色碼（例如 `#d5eeff`）。",
                                ephemeral=True,
                            )
                            return
                    new_color = c_val

                if 縮圖網址 is None:
                    new_thumb = cur["thumbnail_url"]
                else:
                    t_val = 縮圖網址.strip()
                    if t_val.lower() in ("none", "off", "清除", "關閉"):
                        new_thumb = "清除"
                    elif t_val == "" or t_val.startswith(("http://", "https://")):
                        new_thumb = t_val
                    else:
                        await interaction.response.send_message(
                            f"{CROSS_EMOJI} 縮圖網址必須以 `https://` 或 `http://` 開頭，或輸入 `清除`。",
                            ephemeral=True,
                        )
                        return

                if 進度條字元 is None:
                    new_bar = cur["bar_chars"]
                else:
                    b_val = 進度條字元.strip()
                    if b_val and len(b_val) < 2:
                        await interaction.response.send_message(
                            f"{CROSS_EMOJI} 進度條字元至少需要 2 個字元（例如 `▰▱`）。",
                            ephemeral=True,
                        )
                        return
                    new_bar = b_val[:2]

            conn.execute(
                """
                INSERT INTO level_card_settings (guild_id, title_template, color_hex, thumbnail_url, bar_chars)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(guild_id) DO UPDATE SET
                    title_template = excluded.title_template,
                    color_hex = excluded.color_hex,
                    thumbnail_url = excluded.thumbnail_url,
                    bar_chars = excluded.bar_chars
                """,
                (interaction.guild.id, new_title, new_color, new_thumb, new_bar),
            )
            conn.commit()

        now_str = datetime.datetime.now(HK_TZ).strftime("%Y/%m/%d %H:%M")
        embed = discord.Embed(
            title=f"{TICK_EMOJI} 等級查詢卡片樣式已更新",
            color=discord.Color.from_str(new_color or DEFAULT_EMBED_COLOR),
        )
        embed.add_field(name="標題格式", value=f"`{new_title or '預設（ {name} 的等級檔案）'}`", inline=False)
        embed.add_field(name="Embed 顏色", value=f"`{new_color or DEFAULT_EMBED_COLOR}`", inline=True)
        embed.add_field(name="進度條字元", value=f"`{new_bar or '預設'}`", inline=True)
        embed.add_field(name="右側縮圖", value=f"`{new_thumb or '預設（成員頭像）'}`", inline=False)
        embed.set_footer(text=f"更新時間：{now_str} (UTC+8)")
        await interaction.response.send_message(embed=embed, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(LevelingCog(bot))
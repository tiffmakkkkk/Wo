import asyncio
import datetime
import random
import re
from zoneinfo import ZoneInfo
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
WISHES_PER_PAGE = 10

DEFAULT_BIRTHDAY_MSG = "{CAKE_EMOJI} 祝 {user} 生日快樂！{wishes}"
DEFAULT_WISH_LINE = "願新的一歲平安順遂、心想事成！"

TIMEZONE_ALIASES = {
    "UTC+8": "Asia/Hong_Kong",
    "GMT+8": "Asia/Hong_Kong",
    "HKT": "Asia/Hong_Kong",
    "CST": "Asia/Shanghai",
    "SGT": "Asia/Singapore",
    "UTC+9": "Asia/Tokyo",
    "GMT+9": "Asia/Tokyo",
    "JST": "Asia/Tokyo",
    "KST": "Asia/Seoul",
    "UTC+7": "Asia/Bangkok",
    "ICT": "Asia/Bangkok",
    "UTC+0": "UTC",
    "GMT": "UTC",
    "UTC": "UTC",
    "UTC+1": "Europe/Berlin",
    "CET": "Europe/Berlin",
    "UTC-5": "America/New_York",
    "EST": "America/New_York",
    "EDT": "America/New_York",
    "UTC-8": "America/Los_Angeles",
    "PST": "America/Los_Angeles",
    "PDT": "America/Los_Angeles",
}


def resolve_timezone(tz_input: str | None) -> tuple[ZoneInfo, str] | None:
    raw = (tz_input or "UTC+8").strip()
    if not raw:
        return HK_TZ, "UTC+8"

    upper = raw.upper().replace(" ", "")
    if upper in TIMEZONE_ALIASES:
        iana = TIMEZONE_ALIASES[upper]
        return ZoneInfo(iana), upper

    offset_match = re.fullmatch(r"^(?:UTC|GMT)([+-])(\d{1,2})(?::?(\d{2}))?$", upper)
    if offset_match:
        sign, hours_str, mins_str = offset_match.groups()
        hours = int(hours_str)
        mins = int(mins_str or "0")
        if hours > 14 or mins >= 60 or (hours == 14 and mins > 0):
            return None
        posix_sign = "-" if sign == "+" else "+"
        etc_name = f"Etc/GMT{posix_sign}{hours}" if mins == 0 else None
        if etc_name:
            try:
                norm_label = f"UTC{sign}{hours}" if mins == 0 else f"UTC{sign}{hours}:{mins:02d}"
                return ZoneInfo(etc_name), norm_label
            except Exception:
                pass
        delta = datetime.timedelta(hours=hours, minutes=mins)
        if sign == "-":
            delta = -delta
        norm_label = f"UTC{sign}{hours}" if mins == 0 else f"UTC{sign}{hours}:{mins:02d}"
        return datetime.timezone(delta), norm_label  # type: ignore

    try:
        zi = ZoneInfo(raw)
        return zi, raw
    except Exception:
        return None


def get_tz_for_user(tz_str: str | None):
    parsed = resolve_timezone(tz_str)
    if parsed:
        return parsed[0], parsed[1]
    return HK_TZ, "UTC+8"


def normalize_mmdd(date_str: str | None) -> str | None:
    """統一解析 MM.DD / MM-DD / MM/DD 並標準化為 MM.DD"""
    if not date_str:
        return None
    cleaned = date_str.strip().replace("-", ".").replace("/", ".")
    parts = cleaned.split(".")
    if len(parts) != 2:
        return None
    try:
        month = int(parts[0])
        day = int(parts[1])
    except ValueError:
        return None
    if not (1 <= month <= 12 and 1 <= day <= 31):
        return None
    try:
        datetime.date(2024, month, day)
    except ValueError:
        return None
    return f"{month:02d}.{day:02d}"


def days_until_next_birthday(mmdd_str: str, tz_obj) -> int:
    """計算距離下一次生日還有幾天（0 表示今天生日）"""
    norm = normalize_mmdd(mmdd_str)
    if not norm:
        return 9999
    month, day = map(int, norm.split("."))
    now_local = datetime.datetime.now(tz_obj)
    today = now_local.date()

    for year in (today.year, today.year + 1):
        try:
            bday = datetime.date(year, month, day)
        except ValueError:
            bday = datetime.date(year, 2, 28)
        diff = (bday - today).days
        if diff >= 0:
            return diff
    return 9999


def build_birthday_wishes_embed(guild_name: str, rows: list, page: int) -> tuple[discord.Embed, int]:
    total_pages = max(1, (len(rows) + WISHES_PER_PAGE - 1) // WISHES_PER_PAGE)
    safe_page = max(0, min(page, total_pages - 1))
    start = safe_page * WISHES_PER_PAGE
    end = start + WISHES_PER_PAGE
    page_rows = rows[start:end]

    unused_cnt = sum(1 for r in rows if not r[2])
    used_cnt = len(rows) - unused_cnt

    lines = []
    for wid, content, used, _, used_at in page_rows:
        tag = f"{TICK_EMOJI} `[未使用]`" if not used else f"{CROSS_EMOJI} `[已使用 · {used_at or ''}]`"
        lines.append(f"**`#{wid}`** {tag}\n| {content}")

    embed = discord.Embed(
        title=f"{LETTER_EMOJI} {guild_name} - 生日祝福隨機庫",
        description="\n".join(lines),
        color=discord.Color.from_str(DEFAULT_EMBED_COLOR)
    )
    embed.set_footer(
        text=f"第 {safe_page + 1} / {total_pages} 頁 · 共 {len(rows)} 條（未使用：{unused_cnt} 條 / 已使用：{used_cnt} 條）"
    )
    return embed, safe_page


class BirthdayWishesPaginationView(discord.ui.View):
    def __init__(self, author_id: int, guild_name: str, rows: list, page: int = 0):
        super().__init__(timeout=180)
        self.author_id = author_id
        self.guild_name = guild_name
        self.rows = rows
        self.page = page
        self.total_pages = max(1, (len(rows) + WISHES_PER_PAGE - 1) // WISHES_PER_PAGE)
        self._sync_buttons()

    def _sync_buttons(self):
        self.prev_btn.disabled = self.page <= 0
        self.next_btn.disabled = self.page >= self.total_pages - 1

    @discord.ui.button(label="上一頁", style=discord.ButtonStyle.secondary)
    async def prev_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(f"{WARN_EMOJI} 只有開啟此列表的使用者可以翻頁。", ephemeral=True)
            return
        self.page = max(0, self.page - 1)
        self._sync_buttons()
        embed, self.page = build_birthday_wishes_embed(self.guild_name, self.rows, self.page)
        await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="下一頁", style=discord.ButtonStyle.secondary)
    async def next_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(f"{WARN_EMOJI} 只有開啟此列表的使用者可以翻頁。", ephemeral=True)
            return
        self.page = min(self.total_pages - 1, self.page + 1)
        self._sync_buttons()
        embed, self.page = build_birthday_wishes_embed(self.guild_name, self.rows, self.page)
        await interaction.response.edit_message(embed=embed, view=self)


class DeleteBirthdayWishSelect(discord.ui.Select):
    def __init__(self, guild_id: int, rows: list):
        self.guild_id = guild_id
        options = []
        for wish_id, content, used in rows[:25]:
            status = "已使用" if used else "未使用"
            label = f"#{wish_id} [{status}] {content[:80]}"
            options.append(
                discord.SelectOption(
                    label=label[:100],
                    value=str(wish_id),
                    description=content[:100]
                )
            )
        super().__init__(placeholder="選擇要從隨機庫刪除的生日祝福...", min_values=1, max_values=1, options=options)

    async def callback(self, interaction: discord.Interaction):
        wish_id = int(self.values[0])
        with get_conn() as conn:
            row = conn.execute(
                "SELECT content FROM birthday_wishes WHERE id = ? AND guild_id = ?",
                (wish_id, self.guild_id)
            ).fetchone()
            if not row:
                await interaction.response.edit_message(content=f"{QUESTION_EMOJI} 找不到該條生日祝福，可能已被刪除。", view=None)
                return
            conn.execute("DELETE FROM birthday_wishes WHERE id = ? AND guild_id = ?", (wish_id, self.guild_id))
            conn.commit()
        await interaction.response.edit_message(
            content=f"{TICK_EMOJI} 已刪除生日祝福 `#{wish_id}`：\n> {row[0]}",
            view=None
        )


class DeleteBirthdayWishView(discord.ui.View):
    def __init__(self, guild_id: int, rows: list):
        super().__init__(timeout=60)
        self.add_item(DeleteBirthdayWishSelect(guild_id, rows))


class BirthdayCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._broadcast_lock = asyncio.Lock()
        self._ensure_schema()

    def _ensure_schema(self):
        with get_conn() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS birthdays (
                    user_id INTEGER,
                    guild_id INTEGER,
                    birth_date TEXT,
                    timezone TEXT DEFAULT 'UTC+8',
                    PRIMARY KEY (user_id, guild_id)
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS birthday_settings (
                    guild_id INTEGER PRIMARY KEY,
                    channel_id INTEGER,
                    custom_message TEXT
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS birthday_roles (
                    guild_id INTEGER PRIMARY KEY,
                    role_id INTEGER
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS birthday_broadcast_logs (
                    guild_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    sent_date TEXT NOT NULL,
                    PRIMARY KEY (guild_id, user_id, sent_date)
                )
            """)
            # 舊版曾用 year_key 建過這張表，之後的 CREATE IF NOT EXISTS 不會改到它；
            # year_key 是 NOT NULL 又在主鍵裡，INSERT OR IGNORE 只給 sent_date 會被整筆忽略，
            # 結果每次巡檢都搶不到發送資格，自動生日通知完全不發、也不報錯。
            # 偵測到舊結構就重建成上面的樣子（只保留有 sent_date 的紀錄）。
            log_cols = [r[1] for r in conn.execute("PRAGMA table_info(birthday_broadcast_logs)").fetchall()]
            if "year_key" in log_cols or "sent_date" not in log_cols:
                conn.execute("DROP TABLE IF EXISTS birthday_broadcast_logs_old")
                conn.execute("ALTER TABLE birthday_broadcast_logs RENAME TO birthday_broadcast_logs_old")
                conn.execute("""
                    CREATE TABLE birthday_broadcast_logs (
                        guild_id INTEGER NOT NULL,
                        user_id INTEGER NOT NULL,
                        sent_date TEXT NOT NULL,
                        PRIMARY KEY (guild_id, user_id, sent_date)
                    )
                """)
                if "sent_date" in log_cols:
                    conn.execute("""
                        INSERT OR IGNORE INTO birthday_broadcast_logs (guild_id, user_id, sent_date)
                        SELECT guild_id, user_id, sent_date FROM birthday_broadcast_logs_old
                        WHERE sent_date IS NOT NULL AND sent_date != ''
                    """)
                conn.execute("DROP TABLE birthday_broadcast_logs_old")
            cols = [r[1] for r in conn.execute("PRAGMA table_info(birthdays)").fetchall()]
            if "timezone" not in cols:
                conn.execute("ALTER TABLE birthdays ADD COLUMN timezone TEXT DEFAULT 'UTC+8'")
            conn.execute("UPDATE birthdays SET timezone = 'UTC+8' WHERE timezone IS NULL OR TRIM(timezone) = ''")

            all_bdays = conn.execute("SELECT user_id, guild_id, birth_date FROM birthdays").fetchall()
            for uid, gid, raw_bd in all_bdays:
                norm = normalize_mmdd(raw_bd)
                if norm and norm != raw_bd:
                    conn.execute(
                        "UPDATE birthdays SET birth_date = ? WHERE user_id = ? AND guild_id = ?",
                        (norm, uid, gid)
                    )

            conn.execute("""
                CREATE TABLE IF NOT EXISTS birthday_wishes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    guild_id INTEGER NOT NULL,
                    content TEXT NOT NULL,
                    used INTEGER DEFAULT 0,
                    used_by INTEGER,
                    used_at TEXT
                )
            """)
            conn.commit()

    async def cog_load(self):
        if not self.birthday_check_task.is_running():
            self.birthday_check_task.start()

    async def cog_unload(self):
        if self.birthday_check_task.is_running():
            self.birthday_check_task.cancel()

    def _pick_wish(self, guild_id: int, member_id: int, consume: bool = True) -> str:
        with get_conn() as conn:
            unused_rows = conn.execute(
                "SELECT id, content FROM birthday_wishes WHERE guild_id = ? AND COALESCE(used, 0) = 0",
                (guild_id,)
            ).fetchall()
            if unused_rows:
                wish_id, wish_text = random.choice(unused_rows)
                if consume:
                    now_str = datetime.datetime.now(HK_TZ).strftime("%Y-%m-%d %H:%M")
                    conn.execute(
                        "UPDATE birthday_wishes SET used = 1, used_by = ?, used_at = ? WHERE id = ?",
                        (member_id, now_str, wish_id)
                    )
                    conn.commit()
                return wish_text
        return DEFAULT_WISH_LINE

    def _render_birthday_text(self, msg_tpl: str, member: discord.Member, birth_date: str, consume: bool = True) -> str:
        norm_date = normalize_mmdd(birth_date) or birth_date
        picked_wish = self._pick_wish(member.guild.id, member.id, consume=consume)
        resolved_wish = (
            picked_wish.replace("{user}", member.mention)
            .replace("{name}", member.display_name)
            .replace("{date}", norm_date)
        )

        if "{wishes}" in msg_tpl:
            return (
                msg_tpl.replace("{wishes}", resolved_wish)
                .replace("{user}", member.mention)
                .replace("{name}", member.display_name)
                .replace("{date}", norm_date)
            )
        base = (
            msg_tpl.replace("{user}", member.mention)
            .replace("{name}", member.display_name)
            .replace("{date}", norm_date)
        )
        return f"{base}\n{resolved_wish}" if resolved_wish else base

    async def _sync_birthday_roles(self):
        # 生日身分組只看「今天是不是他的生日」（依各自時區），跟通知有沒有發出去分開：
        # 今天生日而沒有身分組 → 發放；有身分組、有生日記錄但今天不是生日 → 撤下。
        # 沒有生日記錄的人不動（避免把管理員手動給的身分組一起撤掉）。
        with get_conn() as conn:
            role_rows = conn.execute(
                "SELECT guild_id, role_id FROM birthday_roles WHERE role_id IS NOT NULL"
            ).fetchall()

        for guild_id, role_id in role_rows:
            guild = self.bot.get_guild(guild_id)
            if not guild or not guild.me or not guild.me.guild_permissions.manage_roles:
                continue
            role = guild.get_role(role_id)
            if not role or role >= guild.me.top_role:
                continue

            with get_conn() as conn:
                rows = conn.execute(
                    "SELECT user_id, birth_date, timezone FROM birthdays WHERE guild_id = ?",
                    (guild_id,)
                ).fetchall()

            recorded_ids = set()
            today_ids = set()
            for user_id, birth_date_raw, user_tz_raw in rows:
                norm_bday = normalize_mmdd(birth_date_raw)
                if not norm_bday:
                    continue
                recorded_ids.add(user_id)
                tz_obj, _ = get_tz_for_user(user_tz_raw)
                if datetime.datetime.now(tz_obj).strftime("%m.%d") == norm_bday:
                    today_ids.add(user_id)

            for user_id in today_ids:
                member = guild.get_member(user_id)
                if member and role not in member.roles:
                    try:
                        await member.add_roles(role, reason="壽星自動發放生日身分組")
                    except (discord.Forbidden, discord.HTTPException):
                        pass

            for member in list(role.members):
                if member.id in recorded_ids and member.id not in today_ids:
                    try:
                        await member.remove_roles(role, reason="生日已過，自動撤下生日身分組")
                    except (discord.Forbidden, discord.HTTPException):
                        pass

    async def _run_birthday_broadcast(self):
        # 單線程互斥鎖：同一時間只允許一個巡檢任務執行，避免多人同天生日或重疊觸發造成並發衝突
        if self._broadcast_lock.locked():
            return

        async with self._broadcast_lock:
            await self._sync_birthday_roles()

            with get_conn() as conn:
                self._ensure_schema()
                settings_rows = conn.execute(
                    "SELECT guild_id, channel_id, custom_message FROM birthday_settings WHERE channel_id IS NOT NULL"
                ).fetchall()

            for guild_id, channel_id, custom_msg in settings_rows:
                guild = self.bot.get_guild(guild_id)
                if not guild:
                    continue
                channel = guild.get_channel(channel_id)
                if not isinstance(channel, discord.TextChannel):
                    continue

                with get_conn() as conn:
                    birthday_rows = conn.execute(
                        "SELECT user_id, birth_date, timezone FROM birthdays WHERE guild_id = ? ORDER BY user_id ASC",
                        (guild_id,)
                    ).fetchall()

                msg_tpl = custom_msg or DEFAULT_BIRTHDAY_MSG

                for user_id, birth_date_raw, user_tz_raw in birthday_rows:
                    norm_bday = normalize_mmdd(birth_date_raw)
                    if not norm_bday:
                        continue

                    tz_obj, _ = get_tz_for_user(user_tz_raw)
                    now_user_tz = datetime.datetime.now(tz_obj)
                    today_mmdd = now_user_tz.strftime("%m.%d")
                    sent_date_key = now_user_tz.strftime("%Y-%m-%d")

                    if norm_bday != today_mmdd:
                        continue

                    # 原子化搶佔今日發送資格：同一天每位壽星獨立判斷，只會成功寫入一次
                    with get_conn() as conn:
                        cur = conn.execute(
                            "INSERT OR IGNORE INTO birthday_broadcast_logs (guild_id, user_id, sent_date) VALUES (?, ?, ?)",
                            (guild_id, user_id, sent_date_key)
                        )
                        conn.commit()
                        claimed = cur.rowcount > 0

                    if not claimed:
                        continue

                    member = guild.get_member(user_id)
                    if not member:
                        try:
                            member = await guild.fetch_member(user_id)
                        except (discord.NotFound, discord.HTTPException):
                            # 找不到成員時回滾今日紀錄，避免誤佔
                            with get_conn() as conn:
                                conn.execute(
                                    "DELETE FROM birthday_broadcast_logs WHERE guild_id = ? AND user_id = ? AND sent_date = ?",
                                    (guild_id, user_id, sent_date_key)
                                )
                                conn.commit()
                            continue

                    text = self._render_birthday_text(msg_tpl, member, norm_bday, consume=True)
                    try:
                        await channel.send(text)
                        # 多人同天生日時逐一發送，間隔 1.5 秒避免觸發 Discord 速率限制
                        await asyncio.sleep(1.5)
                    except (discord.Forbidden, discord.HTTPException):
                        # 若發送失敗則撤銷今日發送紀錄，下次巡檢可重試
                        with get_conn() as conn:
                            conn.execute(
                                "DELETE FROM birthday_broadcast_logs WHERE guild_id = ? AND user_id = ? AND sent_date = ?",
                                (guild_id, user_id, sent_date_key)
                            )
                            conn.commit()

    @tasks.loop(minutes=5)
    async def birthday_check_task(self):
        await self._run_birthday_broadcast()

    @birthday_check_task.before_loop
    async def before_birthday_check_task(self):
        await self.bot.wait_until_ready()

    @app_commands.command(name="記錄生日", description="記錄生日（統一格式 MM.DD，可為該使用者單獨設定專屬時區）")
    @app_commands.describe(
        日期="生日日期（格式 MM.DD，例如 05.20 或 12.04）",
        時區="（可選）僅限此使用者的時區（預設 UTC+8；可填 UTC+9、UTC-5、JST、EST 或 Asia/Tokyo）",
        成員="（可選，管理員專用）指定要代為記錄的成員"
    )
    async def record_birthday(
        self,
        interaction: discord.Interaction,
        日期: str,
        時區: str = None,
        成員: discord.Member = None
    ):
        if not interaction.guild:
            return

        target_member = 成員 or interaction.user
        if 成員 and 成員.id != interaction.user.id:
            if not has_bot_admin_permission(interaction):
                await interaction.response.send_message(
                    f"{CROSS_EMOJI} 只有管理員或團內管理員可以幫其他成員記錄生日。",
                    ephemeral=True
                )
                return

        parsed_date = normalize_mmdd(日期)
        if not parsed_date:
            await interaction.response.send_message(
                f"{WARN_EMOJI} 日期格式不正確，請使用 `MM.DD` 格式（例如 `03.15` 或 `12.04`）。",
                ephemeral=True
            )
            return

        with get_conn() as conn:
            self._ensure_schema()
            existing = conn.execute(
                "SELECT timezone FROM birthdays WHERE user_id = ? AND guild_id = ?",
                (target_member.id, interaction.guild.id)
            ).fetchone()

        if 時區 is not None and 時區.strip():
            resolved = resolve_timezone(時區)
            if not resolved:
                await interaction.response.send_message(
                    f"{CROSS_EMOJI} 無效的時區 `{時區}`。請填寫如 `UTC+8`、`UTC+9`、`UTC-5`、`JST`、`EST` 或 `Asia/Tokyo`。",
                    ephemeral=True
                )
                return
            _, tz_label = resolved
        else:
            _, tz_label = get_tz_for_user(existing[0] if existing else "UTC+8")

        with get_conn() as conn:
            conn.execute("""
                INSERT INTO birthdays (user_id, guild_id, birth_date, timezone)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(user_id, guild_id) DO UPDATE SET
                    birth_date = excluded.birth_date,
                    timezone = excluded.timezone
            """, (target_member.id, interaction.guild.id, parsed_date, tz_label))
            conn.commit()

        tz_obj, _ = get_tz_for_user(tz_label)
        local_time_str = datetime.datetime.now(tz_obj).strftime("%Y/%m/%d %H:%M")

        embed = discord.Embed(
            title=f"{TICK_EMOJI} 生日與專屬時區已記錄",
            color=discord.Color.from_str(DEFAULT_EMBED_COLOR)
        )
        embed.add_field(name="成員", value=target_member.mention, inline=True)
        embed.add_field(name="生日日期", value=f"`{parsed_date}`", inline=True)
        embed.add_field(name="專屬時區（僅此使用者）", value=f"`{tz_label}`（當地時間 `{local_time_str}`）", inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=True)

        # 背景非阻塞補檢，避免拖慢指令回覆或與排程互搶
        self.bot.loop.create_task(self._run_birthday_broadcast())

    @app_commands.command(name="生日查詢", description="查詢指定成員或自己的生日與專屬時區記錄")
    @app_commands.describe(成員="（可選）要查詢的成員（不填則查詢自己）")
    async def query_birthday(self, interaction: discord.Interaction, 成員: discord.Member = None):
        if not interaction.guild:
            return
        target = 成員 or interaction.user
        with get_conn() as conn:
            row = conn.execute(
                "SELECT birth_date, timezone FROM birthdays WHERE user_id = ? AND guild_id = ?",
                (target.id, interaction.guild.id)
            ).fetchone()

        if not row:
            await interaction.response.send_message(
                f"{QUESTION_EMOJI} 尚未找到 {target.mention} 的生日記錄。",
                ephemeral=True
            )
            return

        b_date_raw, tz_raw = row
        b_date = normalize_mmdd(b_date_raw) or b_date_raw
        tz_obj, tz_label = get_tz_for_user(tz_raw)
        now_local = datetime.datetime.now(tz_obj)
        diff_days = days_until_next_birthday(b_date, tz_obj)
        countdown_text = "{POPPER_EMOJI} 今天生日！" if diff_days == 0 else f"還有 `{diff_days}` 天"

        embed = discord.Embed(
            title="{CAKE_EMOJI} 生日記錄查詢",
            color=discord.Color.from_str(DEFAULT_EMBED_COLOR)
        )
        embed.add_field(name="成員", value=target.mention, inline=True)
        embed.add_field(name="生日", value=f"`{b_date}`（{countdown_text}）", inline=True)
        embed.add_field(name="專屬時區", value=f"`{tz_label}`（當地時間 `{now_local.strftime('%H:%M')}`）", inline=True)
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="生日列表", description="依距離今天最近的生日順序，列出本伺服器所有已記錄的生日（MM.DD）")
    async def list_birthdays(self, interaction: discord.Interaction):
        if not interaction.guild:
            return
        with get_conn() as conn:
            self._ensure_schema()
            rows = conn.execute(
                "SELECT user_id, birth_date, timezone FROM birthdays WHERE guild_id = ?",
                (interaction.guild.id,)
            ).fetchall()

        if not rows:
            await interaction.response.send_message(f"{QUESTION_EMOJI} 目前本伺服器尚未記錄任何生日。", ephemeral=True)
            return

        enriched = []
        for uid, b_date_raw, tz_raw in rows:
            norm_bday = normalize_mmdd(b_date_raw) or b_date_raw
            tz_obj, tz_label = get_tz_for_user(tz_raw)
            diff_days = days_until_next_birthday(norm_bday, tz_obj)
            enriched.append((diff_days, norm_bday, uid, tz_label))

        enriched.sort(key=lambda item: (item[0], item[1], item[2]))

        lines = []
        for diff_days, norm_bday, uid, tz_label in enriched[:35]:
            member = interaction.guild.get_member(uid)
            disp = member.mention if member else f"<@{uid}>"
            if diff_days == 0:
                status_tag = "{CAKE_EMOJI} **今天生日！**"
            elif diff_days == 1:
                status_tag = "明天（`1` 天後）"
            else:
                status_tag = f"`{diff_days}` 天後"
            lines.append(f"• `{norm_bday}` — {disp}（{status_tag} · 時區：`{tz_label}`）")

        embed = discord.Embed(
            title=f"{POPPER_EMOJI} {interaction.guild.name} ",
            description="\n".join(lines),
            color=discord.Color.from_str(DEFAULT_EMBED_COLOR)
        )
        embed.set_footer(text=f"共 {len(enriched)} 位成員已記錄生日 ")
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="生日身份", description="設定壽星自動獲得的生日身分組（管理員專用）")
    @app_commands.describe(身分組="（可選）壽星身分組；留空則取消設定")
    @is_bot_admin()
    async def set_birthday_role(self, interaction: discord.Interaction, 身分組: discord.Role = None):
        if not interaction.guild:
            return
        with get_conn() as conn:
            self._ensure_schema()
            if 身分組 is None:
                conn.execute("DELETE FROM birthday_roles WHERE guild_id = ?", (interaction.guild.id,))
                msg = f"{TICK_EMOJI} 已取消生日身分組設定。"
            else:
                conn.execute("""
                    INSERT INTO birthday_roles (guild_id, role_id)
                    VALUES (?, ?)
                    ON CONFLICT(guild_id) DO UPDATE SET role_id = excluded.role_id
                """, (interaction.guild.id, 身分組.id))
                msg = f"{TICK_EMOJI} 已設定生日身分組為 {身分組.mention}。"
            conn.commit()
        await interaction.response.send_message(msg, ephemeral=True)

    @app_commands.command(name="生日通知訊息", description="自訂生日通知文案（支援 {user} {name} {date} {wishes}，管理員專用）")
    @app_commands.describe(訊息內容="生日通知文案（使用 {wishes} 代表抽出的生日祝福，支援 {user} {name} {date}）")
    @is_bot_admin()
    async def set_birthday_message(self, interaction: discord.Interaction, 訊息內容: str):
        if not interaction.guild:
            return
        with get_conn() as conn:
            self._ensure_schema()
            conn.execute("""
                INSERT INTO birthday_settings (guild_id, channel_id, custom_message)
                VALUES (?, NULL, ?)
                ON CONFLICT(guild_id) DO UPDATE SET custom_message = excluded.custom_message
            """, (interaction.guild.id, 訊息內容.strip()))
            conn.commit()
        await interaction.response.send_message(
            f"{TICK_EMOJI} 已更新生日通知文案（可使用 `{{wishes}}` 代入隨機庫祝福、`{{user}}` 提及壽星、`{{name}}` 顯示名稱、`{{date}}` 日期）。",
            ephemeral=True
        )

    @app_commands.command(name="生日通知頻道", description="設定生日祝福廣播頻道（管理員專用）")
    @app_commands.describe(頻道="要發送生日祝福的文字頻道")
    @is_bot_admin()
    async def set_birthday_channel(self, interaction: discord.Interaction, 頻道: discord.TextChannel):
        if not interaction.guild:
            return
        with get_conn() as conn:
            self._ensure_schema()
            conn.execute("""
                INSERT INTO birthday_settings (guild_id, channel_id, custom_message)
                VALUES (?, ?, COALESCE((SELECT custom_message FROM birthday_settings WHERE guild_id = ?), ?))
                ON CONFLICT(guild_id) DO UPDATE SET channel_id = excluded.channel_id
            """, (interaction.guild.id, 頻道.id, interaction.guild.id, DEFAULT_BIRTHDAY_MSG))
            conn.commit()

        await interaction.response.send_message(f"{TICK_EMOJI} 已設定生日通知頻道為 {頻道.mention}。", ephemeral=True)
        self.bot.loop.create_task(self._run_birthday_broadcast())

    @app_commands.command(name="測試生日通知", description="發送一則測試生日通知預覽（不消耗隨機庫祝福次數，管理員專用）")
    @app_commands.describe(
        頻道="（可選）發送測試通知的頻道（不填則發送到已設定的生日通知頻道或當前頻道）",
        成員="（可選）模擬壽星成員（不填則代入自己）"
    )
    @is_bot_admin()
    async def test_birthday_notification(
        self,
        interaction: discord.Interaction,
        頻道: discord.TextChannel = None,
        成員: discord.Member = None
    ):
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return

        target_member = 成員 or interaction.user
        with get_conn() as conn:
            self._ensure_schema()
            setting_row = conn.execute(
                "SELECT channel_id, custom_message FROM birthday_settings WHERE guild_id = ?",
                (interaction.guild.id,)
            ).fetchone()
            bday_row = conn.execute(
                "SELECT birth_date FROM birthdays WHERE user_id = ? AND guild_id = ?",
                (target_member.id, interaction.guild.id)
            ).fetchone()

        target_ch = 頻道
        if target_ch is None and setting_row and setting_row[0]:
            ch = interaction.guild.get_channel(setting_row[0])
            if isinstance(ch, discord.TextChannel):
                target_ch = ch
        if target_ch is None and isinstance(interaction.channel, discord.TextChannel):
            target_ch = interaction.channel

        if target_ch is None:
            await interaction.response.send_message(
                f"{CROSS_EMOJI} 找不到可用的文字頻道發送測試訊息。",
                ephemeral=True
            )
            return

        msg_tpl = (setting_row[1] if setting_row and setting_row[1] else None) or DEFAULT_BIRTHDAY_MSG
        sample_date = normalize_mmdd(bday_row[0]) if bday_row else datetime.datetime.now(HK_TZ).strftime("%m.%d")
        preview_text = self._render_birthday_text(msg_tpl, target_member, sample_date or "12.04", consume=False)

        try:
            await target_ch.send(preview_text)
        except (discord.Forbidden, discord.HTTPException) as e:
            await interaction.response.send_message(
                f"{CROSS_EMOJI} 無法在 {target_ch.mention} 發送測試通知：`{e}`",
                ephemeral=True
            )
            return

        await interaction.response.send_message(
            f"{TICK_EMOJI} 已將測試生日通知發送至 {target_ch.mention}（本次測試未消耗隨機庫祝福次數）。",
            ephemeral=True
        )

    @app_commands.command(name="新增生日祝福", description="新增生日祝福到不重複隨機庫（用過一次就不會再抽到，支援 ||| 一次新增多條）")
    @app_commands.describe(祝福內容="生日祝福文案（可用 {user} {name} {date}；多條可用 ||| 分隔一次匯入）")
    @is_bot_admin()
    async def add_birthday_wish(self, interaction: discord.Interaction, 祝福內容: str):
        if not interaction.guild:
            return
        items = [p.strip() for p in 祝福內容.split("|||") if p.strip()]
        if not items:
            await interaction.response.send_message(f"{CROSS_EMOJI} 祝福內容不能為空。", ephemeral=True)
            return

        with get_conn() as conn:
            self._ensure_schema()
            for item in items:
                conn.execute(
                    "INSERT INTO birthday_wishes (guild_id, content, used) VALUES (?, ?, 0)",
                    (interaction.guild.id, item)
                )
            total_unused = conn.execute(
                "SELECT COUNT(*) FROM birthday_wishes WHERE guild_id = ? AND COALESCE(used, 0) = 0",
                (interaction.guild.id,)
            ).fetchone()[0]
            conn.commit()

        preview = "\n".join(f"• {w}" for w in items[:15])
        embed = discord.Embed(
            title=f"{TICK_EMOJI} 已新增 {len(items)} 條生日祝福至隨機庫",
            description=preview[:2000],
            color=discord.Color.from_str(DEFAULT_EMBED_COLOR)
        )
        embed.set_footer(text=f"目前庫內尚未使用：{total_unused} 條（每條使用過即自動標記停用）")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="查看生日祝福", description="查看生日祝福隨機庫的所有文案與使用狀態（管理員專用）")
    @is_bot_admin()
    async def list_birthday_wishes(self, interaction: discord.Interaction):
        if not interaction.guild:
            return
        with get_conn() as conn:
            rows = conn.execute(
                "SELECT id, content, used, used_by, used_at FROM birthday_wishes WHERE guild_id = ? ORDER BY id ASC",
                (interaction.guild.id,)
            ).fetchall()

        if not rows:
            await interaction.response.send_message(f"{QUESTION_EMOJI} 目前生日祝福隨機庫內尚未錄入任何祝福語。", ephemeral=True)
            return

        embed, page = build_birthday_wishes_embed(interaction.guild.name, rows, page=0)
        view = BirthdayWishesPaginationView(interaction.user.id, interaction.guild.name, rows, page=page)
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)

    async def _delete_wish_autocomplete(
        self,
        interaction: discord.Interaction,
        current: str,
    ) -> list[app_commands.Choice[str]]:
        if not interaction.guild:
            return []
        kw = current.strip()
        with get_conn() as conn:
            if kw:
                rows = conn.execute(
                    """
                    SELECT id, content, used FROM birthday_wishes
                    WHERE guild_id = ? AND (CAST(id AS TEXT) LIKE ? OR content LIKE ?)
                    ORDER BY id ASC
                    LIMIT 25
                    """,
                    (interaction.guild.id, f"%{{kw}}%", f"%{{kw}}%"),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT id, content, used FROM birthday_wishes
                    WHERE guild_id = ?
                    ORDER BY id ASC
                    LIMIT 25
                    """,
                    (interaction.guild.id,),
                ).fetchall()
        choices = []
        for wid, content, used in rows:
            status = "已用" if used else "未用"
            clean_text = str(content).replace(chr(10), " ").replace(chr(13), " ")
            label = f"#{wid} [{status}] {clean_text}"
            if len(label) > 100:
                label = label[:97] + "..."
            choices.append(app_commands.Choice(name=label, value=str(wid)))
        return choices

    @app_commands.command(name="刪除生日祝福", description="搜尋並從生日祝福隨機庫中刪除指定祝福語（管理員專用）")
    @app_commands.describe(祝福="輸入編號或關鍵字搜尋要刪除的生日祝福")
    @app_commands.autocomplete(祝福=_delete_wish_autocomplete)
    @is_bot_admin()
    async def delete_birthday_wish(self, interaction: discord.Interaction, 祝福: str):
        if not interaction.guild:
            return
        with get_conn() as conn:
            row = conn.execute(
                "SELECT id, content FROM birthday_wishes WHERE guild_id = ? AND CAST(id AS TEXT) = ?",
                (interaction.guild.id, 祝福.strip()),
            ).fetchone()
            if not row:
                await interaction.response.send_message(
                    f"{CROSS_EMOJI} 找不到對應的生日祝福，請從搜尋選單中點選要刪除的項目。",
                    ephemeral=True,
                )
                return
            wid, content = row[0], row[1]
            conn.execute(
                "DELETE FROM birthday_wishes WHERE guild_id = ? AND id = ?",
                (interaction.guild.id, wid),
            )
            conn.commit()
        preview = content if len(content) <= 200 else content[:197] + "..."
        nl = chr(10)
        await interaction.response.send_message(
            f"{TICK_EMOJI} 已從隨機庫刪除生日祝福（編號 **`#{wid}`**）：{nl}> {preview}",
            ephemeral=True,
        )

    @app_commands.command(name="重置生日祝福", description="重置已使用的生日祝福狀態，或清空全部隨機庫（管理員專用）")
    @app_commands.describe(操作="選擇將已使用的祝福恢復為未使用，或清空整個隨機庫")
    @app_commands.choices(操作=[
        app_commands.Choice(name="🔄 恢復所有「已使用」祝福為未使用（重新參與抽選）", value="restore_used"),
        app_commands.Choice(name="{BIN_EMOJI} 清空全部生日祝福隨機庫", value="clear_all")
    ])
    @is_bot_admin()
    async def reset_birthday_wishes(self, interaction: discord.Interaction, 操作: app_commands.Choice[str]):
        if not interaction.guild:
            return
        with get_conn() as conn:
            if 操作.value == "restore_used":
                cur = conn.execute(
                    "UPDATE birthday_wishes SET used = 0, used_by = NULL, used_at = NULL WHERE guild_id = ?",
                    (interaction.guild.id,)
                )
                conn.commit()
                msg = f"{TICK_EMOJI} 已將庫內共 **`{cur.rowcount}`** 條生日祝福恢復為「未使用」狀態。"
            else:
                cur = conn.execute(
                    "DELETE FROM birthday_wishes WHERE guild_id = ?",
                    (interaction.guild.id,)
                )
                conn.commit()
                msg = f"{WARN_EMOJI} 已清空生日祝福隨機庫（共移除 **`{cur.rowcount}`** 條）。"
        await interaction.response.send_message(msg, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(BirthdayCog(bot))
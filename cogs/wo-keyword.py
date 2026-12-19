import json
import random
import re
import sqlite3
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

def _ensure_tables(conn: sqlite3.Connection):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS keywords (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER NOT NULL,
            keyword TEXT NOT NULL,
            match_mode TEXT NOT NULL DEFAULT 'contains',
            replies TEXT NOT NULL,
            used_indices TEXT NOT NULL DEFAULT '[]'
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS keyword_allowed_channels (
            guild_id INTEGER NOT NULL,
            channel_id INTEGER NOT NULL,
            PRIMARY KEY (guild_id, channel_id)
        )
    """)
    cols = [r[1] for r in conn.execute("PRAGMA table_info(keywords)").fetchall()]
    if "match_mode" not in cols:
        conn.execute("ALTER TABLE keywords ADD COLUMN match_mode TEXT NOT NULL DEFAULT 'contains'")
    if "used_indices" not in cols:
        conn.execute("ALTER TABLE keywords ADD COLUMN used_indices TEXT NOT NULL DEFAULT '[]'")
    conn.commit()


def can_trigger_keyword_in_channel(guild_id: int, channel_id: int, parent_id: int | None = None) -> bool:
    """
    若本伺服器有設定「可觸發關鍵詞頻道」白名單：僅白名單內的頻道可觸發。
    若尚未設定任何白名單頻道：預設所有頻道皆可觸發。
    討論串（含論壇的貼文）看它所在的頻道：所在頻道在白名單內就可觸發。
    """
    with get_conn() as conn:
        _ensure_tables(conn)
        rows = conn.execute(
            "SELECT channel_id FROM keyword_allowed_channels WHERE guild_id = ?",
            (guild_id,)
        ).fetchall()
    if not rows:
        return True
    allowed_ids = {r[0] for r in rows}
    return channel_id in allowed_ids or (parent_id is not None and parent_id in allowed_ids)


# 12-03 前的關鍵詞存在 keyword_responses（舊版 /關鍵詞回應），新版改存 keywords 時沒有搬過來，
# 舊的那些因此在 /查看關鍵詞 看不到、刪不掉，又被 games.py 的舊回覆在每個頻道觸發。
# 啟動時搬一次（記在 keyword_migrations，之後用 /關鍵詞刪除 刪掉的不會被重啟搬回來）；
# 新版已有同一個關鍵詞的不搬，舊表保留不刪。
def migrate_legacy_keyword_responses(conn: sqlite3.Connection) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS keyword_migrations (name TEXT PRIMARY KEY, applied_at TEXT)")
    key = "20261212_keyword_responses"
    if conn.execute("SELECT 1 FROM keyword_migrations WHERE name = ?", (key,)).fetchone():
        return
    has_old = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'keyword_responses'"
    ).fetchone()
    moved = skipped = 0
    if has_old:
        old_rows = conn.execute(
            "SELECT guild_id, keyword, match_mode, response FROM keyword_responses ORDER BY id ASC"
        ).fetchall()
        for guild_id, kw, mode, response in old_rows:
            kw = (kw or "").strip()
            if guild_id is None or not kw or not (response or "").strip():
                skipped += 1
                continue
            same = conn.execute(
                "SELECT 1 FROM keywords WHERE guild_id = ? AND TRIM(keyword) = ?", (guild_id, kw)
            ).fetchone()
            if same:
                skipped += 1
                continue
            conn.execute(
                "INSERT INTO keywords (guild_id, keyword, match_mode, replies, used_indices) VALUES (?, ?, ?, ?, '[]')",
                (guild_id, kw, mode if mode in ("contains", "exact") else "contains", response)
            )
            moved += 1
    conn.execute("INSERT INTO keyword_migrations (name, applied_at) VALUES (?, ?)", (key, now_hk_str()))
    conn.commit()
    if moved or skipped:
        print(f"[關鍵詞] 舊版關鍵詞搬進新版：搬了 {moved} 個，{skipped} 個新版已有或是空的沒搬（一次性，舊表保留）")


def _parse_replies(raw_replies: str) -> list[str]:
    parts = [p.strip() for p in raw_replies.split("|||") if p.strip()]
    return parts if parts else [raw_replies.strip()]


def _parse_used_indices(raw_json: str | None, total: int) -> list[int]:
    if not raw_json:
        return []
    try:
        arr = json.loads(raw_json)
        if isinstance(arr, list):
            return [int(x) for x in arr if isinstance(x, int) and 0 <= x < total]
    except Exception:
        pass
    return []


def _dump_used_indices(indices: list[int]) -> str:
    return json.dumps(sorted(set(indices)))


def _is_match(content: str, keyword: str, match_mode: str) -> bool:
    text = content.strip()
    kw = keyword.strip()
    if not text or not kw:
        return False

    if match_mode == "exact":
        return text.lower() == kw.lower()

    if re.fullmatch(r"\d+", kw):
        return re.search(rf"(?<!\d){re.escape(kw)}(?!\d)", text) is not None

    return kw.lower() in text.lower()


class SetAllowedKeywordChannelsMultiSelect(discord.ui.ChannelSelect):
    def __init__(self, guild_id: int, replace_existing: bool = False):
        self.guild_id = guild_id
        self.replace_existing = replace_existing
        super().__init__(
            placeholder="點擊勾選多個【可以觸發關鍵詞】的頻道...",
            min_values=1,
            max_values=25,
            channel_types=[
                discord.ChannelType.text,
                discord.ChannelType.news,
                discord.ChannelType.forum,
                discord.ChannelType.public_thread,
                discord.ChannelType.private_thread,
            ]
        )

    async def callback(self, interaction: discord.Interaction):
        if not interaction.guild:
            return
        with get_conn() as conn:
            _ensure_tables(conn)
            if self.replace_existing:
                conn.execute(
                    "DELETE FROM keyword_allowed_channels WHERE guild_id = ?",
                    (self.guild_id,)
                )
            for ch in self.values:
                conn.execute(
                    "INSERT OR IGNORE INTO keyword_allowed_channels (guild_id, channel_id) VALUES (?, ?)",
                    (self.guild_id, ch.id)
                )
            conn.commit()

        mentions = "、".join(ch.mention for ch in self.values)
        mode_hint = "（已重新指定為僅這些頻道）" if self.replace_existing else "（已加入可觸發頻道清單）"
        await interaction.response.edit_message(
            content=f"{TICK_EMOJI} 已設定 {mentions} 為**可以觸發**關鍵詞的頻道{mode_hint}。",
            view=None
        )


class SetAllowedKeywordChannelsView(discord.ui.View):
    def __init__(self, guild_id: int, replace_existing: bool = False):
        super().__init__(timeout=120)
        self.add_item(SetAllowedKeywordChannelsMultiSelect(guild_id, replace_existing=replace_existing))


class EditKeywordModal(discord.ui.Modal, title="編輯關鍵詞"):
    def __init__(self, guild_id: int, kw_id: int, current_kw: str, current_mode: str, current_replies: str):
        super().__init__()
        self.guild_id = guild_id
        self.kw_id = kw_id

        self.kw_input = discord.ui.TextInput(
            label="關鍵詞",
            default=current_kw,
            max_length=100,
            required=True
        )
        self.mode_input = discord.ui.TextInput(
            label="檢索方式（輸入 contains 或 exact）",
            default=current_mode,
            max_length=20,
            required=True
        )
        self.replies_input = discord.ui.TextInput(
            label="回覆內容（多條請用 ||| 分隔）",
            style=discord.TextStyle.paragraph,
            default=current_replies,
            max_length=2000,
            required=True
        )
        self.add_item(self.kw_input)
        self.add_item(self.mode_input)
        self.add_item(self.replies_input)

    async def on_submit(self, interaction: discord.Interaction):
        new_kw = self.kw_input.value.strip()
        mode_raw = self.mode_input.value.strip().lower()
        new_mode = "exact" if mode_raw in ("exact", "僅此訊息", "完全符合") else "contains"
        new_replies = self.replies_input.value.strip()

        if not new_kw or not new_replies:
            await interaction.response.send_message(f"{CROSS_EMOJI} 關鍵詞與回覆內容不能為空。", ephemeral=True)
            return

        with get_conn() as conn:
            _ensure_tables(conn)
            conn.execute(
                """
                UPDATE keywords
                SET keyword = ?, match_mode = ?, replies = ?, used_indices = '[]'
                WHERE id = ? AND guild_id = ?
                """,
                (new_kw, new_mode, new_replies, self.kw_id, self.guild_id)
            )
            conn.commit()

        mode_label = "僅此訊息" if new_mode == "exact" else "包含關鍵詞"
        await interaction.response.send_message(
            f"{TICK_EMOJI} 已更新關鍵詞 `#{self.kw_id}`：**{new_kw}**（檢索方式：`{mode_label}`）",
            ephemeral=True
        )


class EditKeywordSelect(discord.ui.Select):
    def __init__(self, guild_id: int, rows: list):
        self.guild_id = guild_id
        self.rows_map = {r[0]: r for r in rows}
        options = []
        for kw_id, kw, mode, replies, _ in rows[:25]:
            mode_label = "僅此訊息" if mode == "exact" else "包含關鍵詞"
            label = f"#{kw_id} [{mode_label}] {kw}"
            desc = replies.replace("|||", " / ")[:100]
            options.append(discord.SelectOption(label=label[:100], value=str(kw_id), description=desc))
        super().__init__(placeholder="選擇要編輯的關鍵詞...", min_values=1, max_values=1, options=options)

    async def callback(self, interaction: discord.Interaction):
        kw_id = int(self.values[0])
        row = self.rows_map.get(kw_id)
        if not row:
            await interaction.response.send_message(f"{QUESTION_EMOJI} 找不到該關鍵詞。", ephemeral=True)
            return
        _, kw, mode, replies, _ = row
        await interaction.response.send_modal(EditKeywordModal(self.guild_id, kw_id, kw, mode, replies))


class EditKeywordView(discord.ui.View):
    def __init__(self, guild_id: int, rows: list):
        super().__init__(timeout=120)
        self.add_item(EditKeywordSelect(guild_id, rows))


class DeleteKeywordSelect(discord.ui.Select):
    def __init__(self, guild_id: int, rows: list):
        self.guild_id = guild_id
        options = []
        for kw_id, kw, mode, replies, _ in rows[:25]:
            mode_label = "僅此訊息" if mode == "exact" else "包含關鍵詞"
            label = f"#{kw_id} [{mode_label}] {kw}"
            desc = replies.replace("|||", " / ")[:100]
            options.append(discord.SelectOption(label=label[:100], value=str(kw_id), description=desc))
        super().__init__(placeholder="選擇要刪除的關鍵詞...", min_values=1, max_values=1, options=options)

    async def callback(self, interaction: discord.Interaction):
        kw_id = int(self.values[0])
        with get_conn() as conn:
            _ensure_tables(conn)
            row = conn.execute(
                "SELECT keyword FROM keywords WHERE id = ? AND guild_id = ?",
                (kw_id, self.guild_id)
            ).fetchone()
            if not row:
                await interaction.response.edit_message(content=f"{QUESTION_EMOJI} 找不到該關鍵詞，可能已被刪除。", view=None)
                return
            conn.execute("DELETE FROM keywords WHERE id = ? AND guild_id = ?", (kw_id, self.guild_id))
            conn.commit()
        await interaction.response.edit_message(
            content=f"{TICK_EMOJI} 已刪除關鍵詞 `#{kw_id}`：**{row[0]}**",
            view=None
        )


class DeleteKeywordView(discord.ui.View):
    def __init__(self, guild_id: int, rows: list):
        super().__init__(timeout=120)
        self.add_item(DeleteKeywordSelect(guild_id, rows))


class KeywordCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        with get_conn() as conn:
            _ensure_tables(conn)
            migrate_legacy_keyword_responses(conn)

    @app_commands.command(name="查看關鍵詞", description="列出所有已設定的關鍵詞、檢索方式與回覆內容")
    async def view_keywords(self, interaction: discord.Interaction):
        if not interaction.guild:
            return
        with get_conn() as conn:
            _ensure_tables(conn)
            rows = conn.execute(
                "SELECT id, keyword, match_mode, replies, used_indices FROM keywords WHERE guild_id = ? ORDER BY id ASC",
                (interaction.guild.id,)
            ).fetchall()

        if not rows:
            await interaction.response.send_message(f"{QUESTION_EMOJI} 本伺服器目前尚未設定任何關鍵詞。", ephemeral=True)
            return

        lines = []
        for kw_id, kw, mode, replies, used_raw in rows[:25]:
            mode_label = "僅此訊息" if mode == "exact" else "包含關鍵詞"
            reply_list = _parse_replies(replies)
            used_list = _parse_used_indices(used_raw, len(reply_list))
            preview = " | ".join(reply_list)
            if len(preview) > 90:
                preview = preview[:87] + "..."
            lines.append(
                f"**`#{kw_id}`** `{kw}`（`{mode_label}` · 剩餘 `{len(reply_list) - len(used_list)}/{len(reply_list)}` 條）\n> {preview}"
            )

        embed = discord.Embed(
            title=f"🔑 {interaction.guild.name} - 關鍵詞列表",
            description="\n".join(lines),
            color=discord.Color.from_str(DEFAULT_EMBED_COLOR)
        )
        embed.set_footer(text=f"共 {len(rows)} 個關鍵詞")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="關鍵詞回應", description="新增「包含關鍵詞」或「僅此訊息」自動回覆（管理員專用）")
    @app_commands.describe(
        關鍵詞="要觸發的關鍵詞",
        檢索方式="選擇「包含關鍵詞」或「僅此訊息」",
        回覆內容="回覆文案（多條回覆可用 ||| 分隔，抽過不會重複）"
    )
    @app_commands.choices(檢索方式=[
        app_commands.Choice(name="包含關鍵詞", value="contains"),
        app_commands.Choice(name="僅此訊息", value="exact"),
    ])
    @is_bot_admin()
    async def add_keyword_reply(
        self,
        interaction: discord.Interaction,
        關鍵詞: str,
        檢索方式: app_commands.Choice[str],
        回覆內容: str
    ):
        if not interaction.guild:
            return
        kw = 關鍵詞.strip()
        replies = 回覆內容.strip()
        if not kw or not replies:
            await interaction.response.send_message(f"{CROSS_EMOJI} 關鍵詞與回覆內容不能為空。", ephemeral=True)
            return

        with get_conn() as conn:
            _ensure_tables(conn)
            cur = conn.execute(
                """
                INSERT INTO keywords (guild_id, keyword, match_mode, replies, used_indices)
                VALUES (?, ?, ?, ?, '[]')
                """,
                (interaction.guild.id, kw, 檢索方式.value, replies)
            )
            conn.commit()
            new_id = cur.lastrowid

        await interaction.response.send_message(
            f"{TICK_EMOJI} 已新增關鍵詞 `#{new_id}`：**{kw}**（檢索方式：`{檢索方式.name}`）",
            ephemeral=True
        )

    @app_commands.command(name="關鍵詞編輯", description="選擇並編輯指定關鍵詞的觸發條件或回覆（管理員專用）")
    @is_bot_admin()
    async def edit_keyword(self, interaction: discord.Interaction):
        if not interaction.guild:
            return
        with get_conn() as conn:
            _ensure_tables(conn)
            rows = conn.execute(
                "SELECT id, keyword, match_mode, replies, used_indices FROM keywords WHERE guild_id = ? ORDER BY id ASC",
                (interaction.guild.id,)
            ).fetchall()

        if not rows:
            await interaction.response.send_message(f"{WARN_EMOJI} 目前沒有可編輯的關鍵詞。", ephemeral=True)
            return

        await interaction.response.send_message(
            "請選擇要編輯的關鍵詞：",
            view=EditKeywordView(interaction.guild.id, rows),
            ephemeral=True
        )

    @app_commands.command(name="關鍵詞刪除", description="選擇並刪除指定的關鍵詞（管理員專用）")
    @is_bot_admin()
    async def delete_keyword(self, interaction: discord.Interaction):
        if not interaction.guild:
            return
        with get_conn() as conn:
            _ensure_tables(conn)
            rows = conn.execute(
                "SELECT id, keyword, match_mode, replies, used_indices FROM keywords WHERE guild_id = ? ORDER BY id ASC",
                (interaction.guild.id,)
            ).fetchall()

        if not rows:
            await interaction.response.send_message(f"{WARN_EMOJI} 目前沒有可刪除的關鍵詞。", ephemeral=True)
            return

        await interaction.response.send_message(
            "請選擇要刪除的關鍵詞：",
            view=DeleteKeywordView(interaction.guild.id, rows),
            ephemeral=True
        )

    @app_commands.command(name="關鍵詞可触发頻道", description="開啟多選選單，指定哪些頻道可以觸發關鍵詞（管理員專用）")
    @app_commands.describe(
        模式="選擇「新增可觸發頻道」或「重新指定（僅勾選頻道可觸發）」"
    )
    @app_commands.choices(模式=[
        app_commands.Choice(name="➕ 新增可觸發頻道", value="add"),
        app_commands.Choice(name="🔁 重新指定（覆蓋原本名單，僅勾選頻道可觸發）", value="replace"),
    ])
    @is_bot_admin()
    async def set_keyword_trigger_channels(
        self,
        interaction: discord.Interaction,
        模式: app_commands.Choice[str] = None
    ):
        if not interaction.guild:
            return

        replace_existing = (模式.value == "replace") if 模式 else False
        view = SetAllowedKeywordChannelsView(interaction.guild.id, replace_existing=replace_existing)
        tip = "（會先清除舊設定，只保留你勾選的頻道可觸發）" if replace_existing else "（會將勾選的頻道加入可觸發清單）"
        await interaction.response.send_message(
            f"請在下方選單中**勾選可以觸發關鍵詞的頻道**{tip}：",
            view=view,
            ephemeral=True
        )

    @app_commands.command(name="查詢關鍵詞觸發頻道", description="查看哪些頻道可以觸發關鍵詞／處罰、哪些頻道不會觸發")
    @app_commands.describe(頻道="（可選）指定查詢某個頻道是否可觸發關鍵詞")
    async def query_keyword_trigger_channels(
        self,
        interaction: discord.Interaction,
        頻道: discord.abc.GuildChannel = None
    ):
        if not interaction.guild:
            return

        with get_conn() as conn:
            _ensure_tables(conn)
            allowed_rows = conn.execute(
                "SELECT channel_id FROM keyword_allowed_channels WHERE guild_id = ?",
                (interaction.guild.id,)
            ).fetchall()

        has_whitelist = len(allowed_rows) > 0
        allowed_ids = {r[0] for r in allowed_rows}

        if 頻道 is not None:
            can_trig = True if not has_whitelist else (
                頻道.id in allowed_ids or getattr(頻道, "parent_id", None) in allowed_ids
            )
            if not has_whitelist:
                status_text = f"{TICK_EMOJI} **可以觸發**（尚未指定限制頻道，目前全頻道皆可觸發）"
            elif can_trig:
                status_text = f"{TICK_EMOJI} **可以觸發**（已指定為可觸發頻道）"
            else:
                status_text = f"{CROSS_EMOJI} **不會觸發**（不在指定的可觸發頻道內）"

            embed = discord.Embed(
                title="🔍 頻道關鍵詞觸發狀態查詢",
                color=discord.Color.from_str(DEFAULT_EMBED_COLOR)
            )
            embed.add_field(name="目標頻道", value=頻道.mention, inline=True)
            embed.add_field(name="關鍵詞觸發狀態", value=status_text, inline=False)
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        text_channels = [
            ch for ch in interaction.guild.channels
            if isinstance(ch, discord.TextChannel)
        ]

        if not has_whitelist:
            allowed_mentions = [ch.mention for ch in text_channels]
            blocked_mentions = []
            allowed_title = f"{TICK_EMOJI} 可以觸發的頻道（未指定白名單，預設全部 {len(allowed_mentions)} 個）"
            blocked_title = f"{CROSS_EMOJI} 不會觸發的頻道（0）"
            blocked_text = "無（尚未指定特定頻道，目前全頻道皆可觸發）"
        else:
            allowed_mentions = [f"<#{cid}>" for cid in allowed_ids]
            blocked_mentions = [ch.mention for ch in text_channels if ch.id not in allowed_ids]
            allowed_title = f"{TICK_EMOJI} 可以觸發的頻道（已指定 {len(allowed_mentions)} 個）"
            blocked_title = f"{CROSS_EMOJI} 不會觸發的頻道（{len(blocked_mentions)} 個）"
            blocked_text = "、".join(blocked_mentions[:35]) if blocked_mentions else "無"
            if len(blocked_mentions) > 35:
                blocked_text += f" ...等共 {len(blocked_mentions)} 個頻道"

        allowed_text = "、".join(allowed_mentions[:35]) if allowed_mentions else "無"
        if len(allowed_mentions) > 35:
            allowed_text += f" ...等共 {len(allowed_mentions)} 個頻道"

        embed = discord.Embed(
            title=f"📋 {interaction.guild.name} - 關鍵詞觸發頻道一覽",
            color=discord.Color.from_str(DEFAULT_EMBED_COLOR)
        )
        embed.add_field(name=allowed_title, value=allowed_text[:1024], inline=False)
        embed.add_field(name=blocked_title, value=blocked_text[:1024], inline=False)
        embed.set_footer(text="提示：使用 /關鍵詞可触发頻道 可多選指定哪些頻道可以觸發")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or not message.guild:
            return
        if not can_trigger_keyword_in_channel(
            message.guild.id, message.channel.id, getattr(message.channel, "parent_id", None)
        ):
            return

        with get_conn() as conn:
            _ensure_tables(conn)
            rows = conn.execute(
                "SELECT id, keyword, match_mode, replies, used_indices FROM keywords WHERE guild_id = ? ORDER BY id ASC",
                (message.guild.id,)
            ).fetchall()

        for kw_id, kw, mode, replies_raw, used_raw in rows:
            if _is_match(message.content or "", kw, mode):
                reply_list = _parse_replies(replies_raw)
                used_list = _parse_used_indices(used_raw, len(reply_list))
                available_indices = [i for i in range(len(reply_list)) if i not in used_list]
                if not available_indices:
                    used_list = []
                    available_indices = list(range(len(reply_list)))

                chosen_idx = random.choice(available_indices)
                used_list.append(chosen_idx)
                chosen_reply = reply_list[chosen_idx]

                with get_conn() as conn:
                    conn.execute(
                        "UPDATE keywords SET used_indices = ? WHERE id = ? AND guild_id = ?",
                        (_dump_used_indices(used_list), kw_id, message.guild.id)
                    )
                    conn.commit()

                try:
                    await message.channel.send(chosen_reply)
                except (discord.Forbidden, discord.HTTPException):
                    pass
                break


async def setup(bot: commands.Bot):
    await bot.add_cog(KeywordCog(bot))

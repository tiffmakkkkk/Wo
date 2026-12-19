import datetime
import json
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands
from database import DEFAULT_EMBED_COLOR, HK_TZ, get_conn, is_bot_admin, now_hk_str, parse_hex_color

TICK_EMOJI = "<a:rivory_tick:1574809294598053929>"
TARGET_NAMES = {"human": "真人", "bot": "機器人"}

ALIGN_LABELS = {
    "left": "靠左（原樣不加空白）",
    "center": "自動置中",
    "right": "靠右",
}

PANEL_DEFAULTS = {
    "welcome": {
        "title_label": "加入訊息",
        "header_prefix": "歡迎訊息",
        "body_text": (
            "內文"
        ),
        "footer_template": "您是第{count}位來賓",
    },
    "leave": {
        "title_label": "離開訊息",
        "header_prefix": "離開訊息",
        "body_text": (
            "內文"
        ),
        "footer_template": "剩餘 {count} 位賓客",
    },
    "boost": {
        "title_label": "加成訊息",
        "header_prefix": "感謝{mention}為本團加成！",
        "body_text": (
            "內文\n"
            "目前伺服器總加成數：**{count}** 次（等級 **Lv.{level}**）"
        ),
        "footer_template": "總加成 {count} 次",
    },
}


def ensure_join_role_table(conn) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS join_roles (
            guild_id INTEGER NOT NULL,
            target TEXT NOT NULL,
            role_ids_json TEXT NOT NULL,
            updated_by INTEGER,
            updated_at TEXT,
            PRIMARY KEY (guild_id, target)
        )
    """)


def get_join_role_ids(guild_id: int, target: str) -> list[int]:
    """target：human（真人）／bot（機器人）。沒設定就回空的。"""
    with get_conn() as conn:
        ensure_join_role_table(conn)
        row = conn.execute(
            "SELECT role_ids_json FROM join_roles WHERE guild_id = ? AND target = ?", (guild_id, target)
        ).fetchone()
    if not row:
        return []
    try:
        return [int(rid) for rid in json.loads(row[0])]
    except (TypeError, ValueError):
        return []


def set_join_role_ids(guild_id: int, target: str, role_ids: list[int], user_id: int):
    with get_conn() as conn:
        ensure_join_role_table(conn)
        conn.execute("""
            INSERT OR REPLACE INTO join_roles (guild_id, target, role_ids_json, updated_by, updated_at)
            VALUES (?, ?, ?, ?, ?)
        """, (guild_id, target, json.dumps(role_ids), user_id, now_hk_str()))
        conn.commit()


def clear_join_roles(guild_id: int, target: str):
    with get_conn() as conn:
        ensure_join_role_table(conn)
        conn.execute("DELETE FROM join_roles WHERE guild_id = ? AND target = ?", (guild_id, target))
        conn.commit()


def describe_roles(guild: discord.Guild, role_ids: list[int]) -> str:
    if not role_ids:
        return "（未設定）"
    parts = []
    for rid in role_ids:
        role = guild.get_role(rid)
        if not role:
            parts.append(f"`{rid}`（身份組已被刪除）")
        elif not role.is_assignable():
            parts.append(f"{role.mention}（排在機器人上面，目前發不出去）")
        else:
            parts.append(role.mention)
    return "、".join(parts)


def _format_line_align(line: str, align_mode: str = "left", width: int = 34) -> str:
    if align_mode == "left":
        return line
    stripped = line.strip()
    if not stripped:
        return ""
    visible_len = len(stripped.replace("**", ""))
    if align_mode == "center":
        pad_len = max(0, (width - visible_len) // 2)
    elif align_mode == "right":
        pad_len = max(0, width - visible_len)
    else:
        return line
    return ("\u2003" * (pad_len // 2)) + ("\u2005" * (pad_len % 2)) + stripped


def _parse_color(hex_str: str | None) -> discord.Color:
    if not hex_str:
        return discord.Color.from_str(DEFAULT_EMBED_COLOR)
    cleaned = hex_str.strip()
    if not cleaned.startswith("#"):
        cleaned = f"#{cleaned}"
    try:
        return discord.Color.from_str(cleaned)
    except ValueError:
        return discord.Color.from_str(DEFAULT_EMBED_COLOR)


def _init_tables():
    with get_conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS welcome_panel_settings (
                guild_id INTEGER PRIMARY KEY,
                enabled INTEGER DEFAULT 1,
                channel_id INTEGER,
                header_prefix TEXT,
                embed_color TEXT,
                body_text TEXT,
                show_author INTEGER DEFAULT 1,
                author_text TEXT,
                footer_template TEXT,
                count_offset INTEGER DEFAULT 0,
                image_url TEXT,
                thumbnail_url TEXT,
                align_mode TEXT DEFAULT 'left'
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS guild_event_panels (
                guild_id INTEGER NOT NULL,
                panel_type TEXT NOT NULL,
                enabled INTEGER DEFAULT 1,
                channel_id INTEGER,
                header_prefix TEXT,
                embed_color TEXT,
                body_text TEXT,
                show_author INTEGER DEFAULT 1,
                author_text TEXT,
                footer_template TEXT,
                count_offset INTEGER DEFAULT 0,
                image_url TEXT,
                thumbnail_url TEXT,
                align_mode TEXT DEFAULT 'left',
                PRIMARY KEY (guild_id, panel_type)
            )
            """
        )
        cols = [r[1] for r in conn.execute("PRAGMA table_info(welcome_panel_settings)").fetchall()]
        if cols and "align_mode" not in cols:
            conn.execute("ALTER TABLE welcome_panel_settings ADD COLUMN align_mode TEXT DEFAULT 'left'")
        ensure_join_role_table(conn)
        conn.commit()


def _get_panel_config(guild_id: int, panel_type: str) -> dict:
    _init_tables()
    defaults = PANEL_DEFAULTS[panel_type]
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT enabled, channel_id, header_prefix, embed_color, body_text,
                   show_author, author_text, footer_template, count_offset,
                   image_url, thumbnail_url, align_mode
            FROM guild_event_panels
            WHERE guild_id = ? AND panel_type = ?
            """,
            (guild_id, panel_type),
        ).fetchone()

        # 若 welcome 尚未遷移至新表，自動從舊表 welcome_panel_settings 讀取並同步
        if not row and panel_type == "welcome":
            legacy = conn.execute(
                """
                SELECT enabled, channel_id, header_prefix, embed_color, body_text,
                       show_author, author_text, footer_template, count_offset,
                       image_url, thumbnail_url, align_mode
                FROM welcome_panel_settings
                WHERE guild_id = ?
                """,
                (guild_id,),
            ).fetchone()
            if legacy:
                row = legacy

    if not row:
        return {
            "enabled": 1,
            "channel_id": None,
            "header_prefix": defaults["header_prefix"],
            "embed_color": DEFAULT_EMBED_COLOR,
            "body_text": defaults["body_text"],
            "show_author": 1,
            "author_text": "{user}",
            "footer_template": defaults["footer_template"],
            "count_offset": 0,
            "image_url": None,
            "thumbnail_url": None,
            "align_mode": "left",
        }

    return {
        "enabled": row[0],
        "channel_id": row[1],
        "header_prefix": row[2] or defaults["header_prefix"],
        "embed_color": row[3] or DEFAULT_EMBED_COLOR,
        "body_text": row[4] if row[4] is not None else defaults["body_text"],
        "show_author": row[5] if row[5] is not None else 1,
        "author_text": row[6] if row[6] is not None else "{user}",
        "footer_template": row[7] if row[7] is not None else defaults["footer_template"],
        "count_offset": row[8] or 0,
        "image_url": row[9],
        "thumbnail_url": row[10],
        "align_mode": row[11] if row[11] in ALIGN_LABELS else "left",
    }


def _save_panel_config(guild_id: int, panel_type: str, cfg: dict):
    _init_tables()
    align_val = cfg.get("align_mode") if cfg.get("align_mode") in ALIGN_LABELS else "left"
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO guild_event_panels (
                guild_id, panel_type, enabled, channel_id, header_prefix, embed_color,
                body_text, show_author, author_text, footer_template,
                count_offset, image_url, thumbnail_url, align_mode
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(guild_id, panel_type) DO UPDATE SET
                enabled = excluded.enabled,
                channel_id = excluded.channel_id,
                header_prefix = excluded.header_prefix,
                embed_color = excluded.embed_color,
                body_text = excluded.body_text,
                show_author = excluded.show_author,
                author_text = excluded.author_text,
                footer_template = excluded.footer_template,
                count_offset = excluded.count_offset,
                image_url = excluded.image_url,
                thumbnail_url = excluded.thumbnail_url,
                align_mode = excluded.align_mode
            """,
            (
                guild_id,
                panel_type,
                int(bool(cfg["enabled"])),
                cfg["channel_id"],
                cfg["header_prefix"],
                cfg["embed_color"],
                cfg["body_text"],
                int(bool(cfg["show_author"])),
                cfg["author_text"],
                cfg["footer_template"],
                int(cfg["count_offset"] or 0),
                cfg["image_url"],
                cfg["thumbnail_url"],
                align_val,
            ),
        )
        if panel_type == "welcome":
            conn.execute(
                """
                INSERT INTO welcome_panel_settings (
                    guild_id, enabled, channel_id, header_prefix, embed_color,
                    body_text, show_author, author_text, footer_template,
                    count_offset, image_url, thumbnail_url, align_mode
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(guild_id) DO UPDATE SET
                    enabled = excluded.enabled,
                    channel_id = excluded.channel_id,
                    header_prefix = excluded.header_prefix,
                    embed_color = excluded.embed_color,
                    body_text = excluded.body_text,
                    show_author = excluded.show_author,
                    author_text = excluded.author_text,
                    footer_template = excluded.footer_template,
                    count_offset = excluded.count_offset,
                    image_url = excluded.image_url,
                    thumbnail_url = excluded.thumbnail_url,
                    align_mode = excluded.align_mode
                """,
                (
                    guild_id,
                    int(bool(cfg["enabled"])),
                    cfg["channel_id"],
                    cfg["header_prefix"],
                    cfg["embed_color"],
                    cfg["body_text"],
                    int(bool(cfg["show_author"])),
                    cfg["author_text"],
                    cfg["footer_template"],
                    int(cfg["count_offset"] or 0),
                    cfg["image_url"],
                    cfg["thumbnail_url"],
                    align_val,
                ),
            )
        conn.commit()


def _replace_vars(
    text: str,
    guild: discord.Guild,
    member: discord.Member | discord.User,
    count_val: int,
    boost_level: int,
) -> str:
    return (
        text.replace("{user}", member.display_name)
        .replace("{username}", member.name)
        .replace("{mention}", member.mention)
        .replace("{guild}", guild.name)
        .replace("{count}", str(count_val))
        .replace("{level}", str(boost_level))
    )


def _build_event_preview(
    guild: discord.Guild,
    target_member: discord.Member | discord.User,
    panel_type: str,
    cfg: dict,
    is_editor_preview: bool = False,
) -> tuple[str, discord.Embed]:
    now_hk = datetime.datetime.now(HK_TZ)
    defaults = PANEL_DEFAULTS[panel_type]
    offset = int(cfg.get("count_offset") or 0)

    if panel_type == "boost":
        raw_count = guild.premium_subscription_count or 0
    else:
        raw_count = guild.member_count or len(guild.members)

    count_val = max(0 if panel_type == "boost" else 1, raw_count + offset)
    boost_level = guild.premium_tier or 0
    align_mode = cfg.get("align_mode") if cfg.get("align_mode") in ALIGN_LABELS else "left"

    raw_prefix = (cfg.get("header_prefix") or defaults["header_prefix"]).strip()
    rendered_prefix = _replace_vars(raw_prefix, guild, target_member, count_val, boost_level)
    if "{mention}" in raw_prefix or "{user}" in raw_prefix or "{username}" in raw_prefix:
        outside_text = rendered_prefix
    else:
        outside_text = f"{target_member.mention} {rendered_prefix}".strip()

    if is_editor_preview:
        status_tag = "🟢 已啟用" if cfg.get("enabled") else "🔴 已停用"
        ch_tag = f"<#{cfg['channel_id']}>" if cfg.get("channel_id") else "未設定頻道"
        align_tag = ALIGN_LABELS.get(align_mode, "靠左（原樣不加空白）")
        outside_text = (
            f"**【{defaults['title_label']}即時預覽】** 狀態：{status_tag} ｜ 頻道：{ch_tag} ｜ 對齊：{align_tag}\n"
            f"{outside_text}"
        )

    embed = discord.Embed(color=_parse_color(cfg.get("embed_color")))

    if cfg.get("show_author", 1):
        raw_author = (cfg.get("author_text") or "{user}").strip()
        author_name = _replace_vars(raw_author, guild, target_member, count_val, boost_level)
        avatar_url = target_member.display_avatar.url if target_member.display_avatar else None
        embed.set_author(name=author_name, icon_url=avatar_url)

    raw_body = cfg.get("body_text") if cfg.get("body_text") is not None else defaults["body_text"]
    rendered_lines = []
    for line in raw_body.splitlines():
        if not line.strip():
            rendered_lines.append("")
        else:
            replaced = _replace_vars(line, guild, target_member, count_val, boost_level)
            rendered_lines.append(_format_line_align(replaced, align_mode))
    embed.description = "\n".join(rendered_lines)

    img_url = cfg.get("image_url")
    if img_url and img_url.strip().startswith(("http://", "https://")):
        embed.set_image(url=img_url.strip())

    thumb_url = cfg.get("thumbnail_url")
    if thumb_url and thumb_url.strip().startswith(("http://", "https://")):
        embed.set_thumbnail(url=thumb_url.strip())

    footer_tpl = (cfg.get("footer_template") or defaults["footer_template"]).strip()
    footer_main = _replace_vars(footer_tpl, guild, target_member, count_val, boost_level)
    time_hm = now_hk.strftime("%H:%M")
    embed.set_footer(text=f"{footer_main} • Today at {time_hm} (UTC+8)")
    return outside_text, embed


class EventBasicInfoModal(discord.ui.Modal, title="編輯基本資訊（顏色 / 外部文字 / 內文）"):
    def __init__(self, view: "EventEditorView", cfg: dict):
        super().__init__()
        self.editor_view = view
        defaults = PANEL_DEFAULTS[view.panel_type]
        self.color_input = discord.ui.TextInput(
            label="Embed 邊框色碼（16 進制，預設 #d5eeff）",
            default=cfg.get("embed_color") or DEFAULT_EMBED_COLOR,
            max_length=10,
            required=True,
        )
        self.prefix_input = discord.ui.TextInput(
            label="外部文字（支援 {mention} {user} {count} {level}）",
            default=cfg.get("header_prefix") or defaults["header_prefix"],
            max_length=150,
            required=True,
        )
        self.body_input = discord.ui.TextInput(
            label="內文（依所選對齊顯示，支援 {user} {count} {level}）",
            style=discord.TextStyle.paragraph,
            default=cfg.get("body_text") if cfg.get("body_text") is not None else defaults["body_text"],
            max_length=1500,
            required=True,
        )
        self.add_item(self.color_input)
        self.add_item(self.prefix_input)
        self.add_item(self.body_input)

    async def on_submit(self, interaction: discord.Interaction):
        cfg = _get_panel_config(interaction.guild.id, self.editor_view.panel_type)
        raw_c = self.color_input.value.strip()
        if not raw_c.startswith("#"):
            raw_c = f"#{raw_c}"
        try:
            discord.Color.from_str(raw_c)
            cfg["embed_color"] = raw_c
        except ValueError:
            await interaction.response.send_message(
                "❌ 色碼格式不正確，請輸入例如 `#d5eeff`。",
                ephemeral=True,
            )
            return

        cfg["header_prefix"] = self.prefix_input.value.strip()
        cfg["body_text"] = self.body_input.value
        _save_panel_config(interaction.guild.id, self.editor_view.panel_type, cfg)
        await self.editor_view.refresh_message(interaction)


class EventAuthorModal(discord.ui.Modal, title="編輯頂部資訊（Author）"):
    def __init__(self, view: "EventEditorView", cfg: dict):
        super().__init__()
        self.editor_view = view
        self.show_input = discord.ui.TextInput(
            label="是否顯示頂部成員頭像與名稱（填 是 或 否）",
            default="是" if cfg.get("show_author", 1) else "否",
            max_length=5,
            required=True,
        )
        self.author_input = discord.ui.TextInput(
            label="頂部顯示名稱（可用 {user} 代表成員名稱）",
            default=cfg.get("author_text") or "{user}",
            max_length=100,
            required=True,
        )
        self.add_item(self.show_input)
        self.add_item(self.author_input)

    async def on_submit(self, interaction: discord.Interaction):
        cfg = _get_panel_config(interaction.guild.id, self.editor_view.panel_type)
        val = self.show_input.value.strip().lower()
        cfg["show_author"] = 0 if val in ("否", "no", "false", "0", "關", "關閉") else 1
        cfg["author_text"] = self.author_input.value.strip() or "{user}"
        _save_panel_config(interaction.guild.id, self.editor_view.panel_type, cfg)
        await self.editor_view.refresh_message(interaction)


class EventFooterModal(discord.ui.Modal, title="編輯底部資訊（Footer）"):
    def __init__(self, view: "EventEditorView", cfg: dict):
        super().__init__()
        self.editor_view = view
        defaults = PANEL_DEFAULTS[view.panel_type]
        self.footer_input = discord.ui.TextInput(
            label="底部文案（支援 {count} {level} {user}）",
            default=cfg.get("footer_template") or defaults["footer_template"],
            max_length=120,
            required=True,
        )
        self.offset_input = discord.ui.TextInput(
            label="計數偏移調整（整數，預設 0）",
            default=str(cfg.get("count_offset") or 0),
            max_length=10,
            required=True,
        )
        self.add_item(self.footer_input)
        self.add_item(self.offset_input)

    async def on_submit(self, interaction: discord.Interaction):
        cfg = _get_panel_config(interaction.guild.id, self.editor_view.panel_type)
        try:
            offset_val = int(self.offset_input.value.strip())
        except ValueError:
            await interaction.response.send_message(
                "❌ 計數偏移必須是整數（例如 `0` 或 `5`）。",
                ephemeral=True,
            )
            return

        defaults = PANEL_DEFAULTS[self.editor_view.panel_type]
        cfg["footer_template"] = self.footer_input.value.strip() or defaults["footer_template"]
        cfg["count_offset"] = offset_val
        _save_panel_config(interaction.guild.id, self.editor_view.panel_type, cfg)
        await self.editor_view.refresh_message(interaction)


class EventImagesModal(discord.ui.Modal, title="編輯圖片（大圖 / 縮圖）"):
    def __init__(self, view: "EventEditorView", cfg: dict):
        super().__init__()
        self.editor_view = view
        self.image_input = discord.ui.TextInput(
            label="下方橫幅大圖網址（https:// 開頭，留空則移除）",
            default=cfg.get("image_url") or "",
            max_length=500,
            required=False,
        )
        self.thumb_input = discord.ui.TextInput(
            label="右上角小縮圖網址（https:// 開頭，留空則移除）",
            default=cfg.get("thumbnail_url") or "",
            max_length=500,
            required=False,
        )
        self.add_item(self.image_input)
        self.add_item(self.thumb_input)

    async def on_submit(self, interaction: discord.Interaction):
        cfg = _get_panel_config(interaction.guild.id, self.editor_view.panel_type)
        img = self.image_input.value.strip()
        thumb = self.thumb_input.value.strip()
        if img and not img.startswith(("http://", "https://")):
            await interaction.response.send_message(
                "❌ 橫幅大圖網址必須以 `http://` 或 `https://` 開頭。",
                ephemeral=True,
            )
            return
        if thumb and not thumb.startswith(("http://", "https://")):
            await interaction.response.send_message(
                "❌ 右上角縮圖網址必須以 `http://` 或 `https://` 開頭。",
                ephemeral=True,
            )
            return

        cfg["image_url"] = img or None
        cfg["thumbnail_url"] = thumb or None
        _save_panel_config(interaction.guild.id, self.editor_view.panel_type, cfg)
        await self.editor_view.refresh_message(interaction)


class EventChannelSelect(discord.ui.ChannelSelect):
    def __init__(self, label_text: str):
        super().__init__(
            placeholder=f"選擇要發送{label_text}的文字頻道...",
            channel_types=[discord.ChannelType.text],
            min_values=1,
            max_values=1,
            row=2,
        )

    async def callback(self, interaction: discord.Interaction):
        view: EventEditorView = self.view
        if interaction.user.id != view.owner_id:
            await interaction.response.send_message("❌ 只有開啟此面板的管理員可以操作。", ephemeral=True)
            return
        cfg = _get_panel_config(interaction.guild.id, view.panel_type)
        cfg["channel_id"] = self.values[0].id
        _save_panel_config(interaction.guild.id, view.panel_type, cfg)
        await view.refresh_message(interaction)


class EventEditorView(discord.ui.View):
    def __init__(self, owner_id: int, panel_type: str):
        super().__init__(timeout=600)
        self.owner_id = owner_id
        self.panel_type = panel_type
        self.add_item(EventChannelSelect(PANEL_DEFAULTS[panel_type]["title_label"]))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "❌ 只有開啟此編輯面板的管理員可以調整設定。",
                ephemeral=True,
            )
            return False
        return True

    async def refresh_message(self, interaction: discord.Interaction):
        cfg = _get_panel_config(interaction.guild.id, self.panel_type)
        content, embed = _build_event_preview(
            interaction.guild,
            interaction.user,
            self.panel_type,
            cfg,
            is_editor_preview=True,
        )
        await interaction.response.edit_message(content=content, embed=embed, view=self)

    @discord.ui.button(label="編輯基本資訊（顏色 / 外部文字 / 內文）", style=discord.ButtonStyle.secondary, row=0)
    async def edit_basic_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        cfg = _get_panel_config(interaction.guild.id, self.panel_type)
        await interaction.response.send_modal(EventBasicInfoModal(self, cfg))

    @discord.ui.button(label="編輯頂部資訊", style=discord.ButtonStyle.secondary, row=0)
    async def edit_author_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        cfg = _get_panel_config(interaction.guild.id, self.panel_type)
        await interaction.response.send_modal(EventAuthorModal(self, cfg))

    @discord.ui.button(label="編輯底部資訊", style=discord.ButtonStyle.secondary, row=1)
    async def edit_footer_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        cfg = _get_panel_config(interaction.guild.id, self.panel_type)
        await interaction.response.send_modal(EventFooterModal(self, cfg))

    @discord.ui.button(label="編輯圖片", style=discord.ButtonStyle.secondary, row=1)
    async def edit_images_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        cfg = _get_panel_config(interaction.guild.id, self.panel_type)
        await interaction.response.send_modal(EventImagesModal(self, cfg))

    @discord.ui.button(label="切換對齊（左 / 中 / 右）", style=discord.ButtonStyle.secondary, row=1)
    async def cycle_align_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        cfg = _get_panel_config(interaction.guild.id, self.panel_type)
        order = ["left", "center", "right"]
        cur = cfg.get("align_mode") if cfg.get("align_mode") in order else "left"
        cfg["align_mode"] = order[(order.index(cur) + 1) % len(order)]
        _save_panel_config(interaction.guild.id, self.panel_type, cfg)
        await self.refresh_message(interaction)

    @discord.ui.button(label="切換啟用／停用", style=discord.ButtonStyle.primary, row=1)
    async def toggle_enable_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        cfg = _get_panel_config(interaction.guild.id, self.panel_type)
        cfg["enabled"] = 0 if cfg.get("enabled") else 1
        _save_panel_config(interaction.guild.id, self.panel_type, cfg)
        await self.refresh_message(interaction)


BOOST_MESSAGE_TYPES = (
    discord.MessageType.premium_guild_subscription,
    discord.MessageType.premium_guild_tier_1,
    discord.MessageType.premium_guild_tier_2,
    discord.MessageType.premium_guild_tier_3,
)


def _boost_notice_enabled(guild: discord.Guild) -> bool:
    """伺服器有沒有開「加成時在系統頻道發訊息」。"""
    return guild.system_channel is not None and guild.system_channel_flags.premium_subscriptions


class WelcomeBoostCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        _init_tables()

    async def give_join_roles(self, member: discord.Member):
        target = "bot" if member.bot else "human"
        role_ids = get_join_role_ids(member.guild.id, target)
        if not role_ids:
            return
        roles = [
            role for role in (member.guild.get_role(rid) for rid in role_ids)
            if role and role.is_assignable() and role not in member.roles
        ]
        if not roles:
            return
        try:
            await member.add_roles(*roles, reason=f"進團身份（{TARGET_NAMES[target]}）")
        except discord.HTTPException as e:
            print(f"[進團身份] 給 {member}（{member.id}）身份組失敗：{e}")

    async def _dispatch_event(self, guild: discord.Guild, member: discord.Member | discord.User, panel_type: str):
        cfg = _get_panel_config(guild.id, panel_type)
        if not cfg.get("enabled") or not cfg.get("channel_id"):
            return
        channel = guild.get_channel(cfg["channel_id"])
        if not isinstance(channel, discord.TextChannel):
            return
        content, embed = _build_event_preview(guild, member, panel_type, cfg, is_editor_preview=False)
        try:
            await channel.send(content=content, embed=embed)
        except (discord.Forbidden, discord.HTTPException):
            pass

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        if not member.guild:
            return
        # 伺服器有開「成員審核／規則確認」時，真人要等他按完同意再給，不然等於替他跳過審核
        if member.bot or not member.pending:
            await self.give_join_roles(member)
        if not member.bot:
            await self._dispatch_event(member.guild, member, "welcome")

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member):
        if member.bot or not member.guild:
            return
        await self._dispatch_event(member.guild, member, "leave")

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        # 每一次加成 Discord 都會發一則系統訊息（「XXX 剛剛加成了伺服器！」），
        # 已經加成過的人再加成也會有，所以以它為準
        if message.type not in BOOST_MESSAGE_TYPES or not message.guild:
            return
        member = message.author
        if not isinstance(member, discord.Member) or member.bot:
            return
        await self._dispatch_event(message.guild, member, "boost")

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member):
        if not after.guild:
            return
        if before.pending and not after.pending and not after.bot:
            await self.give_join_roles(after)
        if after.bot:
            return
        # 伺服器有開「加成系統訊息」時交給 on_message，避免第一次加成發兩則；
        # 這裡只在系統訊息被關掉時補位（這種情況只抓得到第一次加成）
        if _boost_notice_enabled(after.guild):
            return
        if before.premium_since is None and after.premium_since is not None:
            await self._dispatch_event(after.guild, after, "boost")

    @app_commands.command(name="進團身份", description="設定新成員進伺服器時自動給的身份組，真人與機器人分開設（團內管理員／管理員專用）")
    @app_commands.describe(
        對象="這組身份組給真人還是機器人（不選＝查看目前的設定）",
        身份組="進伺服器就自動給的身份組（一次最多帶 10 個，再下一次會加進去）",
        身份組2="（選填）",
        身份組3="（選填）",
        身份組4="（選填）",
        身份組5="（選填）",
        身份組6="（選填）",
        身份組7="（選填）",
        身份組8="（選填）",
        身份組9="（選填）",
        身份組10="（選填）",
        動作="加入（預設）、從這一組移除，或整組清空",
    )
    @app_commands.choices(
        對象=[
            app_commands.Choice(name="真人", value="human"),
            app_commands.Choice(name="機器人", value="bot"),
        ],
        動作=[
            app_commands.Choice(name="加入", value="add"),
            app_commands.Choice(name="移除", value="remove"),
            app_commands.Choice(name="清空", value="clear"),
        ],
    )
    @is_bot_admin()
    async def join_role(
        self,
        interaction: discord.Interaction,
        對象: Optional[app_commands.Choice[str]] = None,
        身份組: Optional[discord.Role] = None,
        身份組2: Optional[discord.Role] = None,
        身份組3: Optional[discord.Role] = None,
        身份組4: Optional[discord.Role] = None,
        身份組5: Optional[discord.Role] = None,
        身份組6: Optional[discord.Role] = None,
        身份組7: Optional[discord.Role] = None,
        身份組8: Optional[discord.Role] = None,
        身份組9: Optional[discord.Role] = None,
        身份組10: Optional[discord.Role] = None,
        動作: Optional[app_commands.Choice[str]] = None,
    ):
        guild = interaction.guild
        if not guild:
            await interaction.response.send_message("⚠️ 這個指令要在伺服器裡用。", ephemeral=True)
            return

        roles: list[discord.Role] = []
        for role in (身份組, 身份組2, 身份組3, 身份組4, 身份組5, 身份組6, 身份組7, 身份組8, 身份組9, 身份組10):
            if role and role not in roles:
                roles.append(role)

        if 對象 is None:
            if roles or 動作:
                await interaction.response.send_message("⚠️ 請先選「對象」：真人或機器人。", ephemeral=True)
                return
            embed = discord.Embed(
                title="進團身份",
                description="新成員進伺服器時自動給的身份組。只對設定之後進來的成員有效，已經在伺服器裡的不會補發。",
                color=parse_hex_color(DEFAULT_EMBED_COLOR),
            )
            embed.add_field(name="真人", value=describe_roles(guild, get_join_role_ids(guild.id, "human")), inline=False)
            embed.add_field(name="機器人", value=describe_roles(guild, get_join_role_ids(guild.id, "bot")), inline=False)
            embed.set_footer(text="伺服器有開規則確認的話，真人會在按完同意之後才拿到")
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        target = 對象.value
        name = TARGET_NAMES[target]
        action = 動作.value if 動作 else "add"
        current = get_join_role_ids(guild.id, target)

        if action == "clear":
            clear_join_roles(guild.id, target)
            await interaction.response.send_message(
                f"{TICK_EMOJI} 已清空{name}的進團身份（原本 {len(current)} 個）。", ephemeral=True
            )
            return

        if not roles:
            await interaction.response.send_message(
                f"⚠️ 請至少選一個身份組；要把{name}那一組整個拿掉的話「動作」選清空。", ephemeral=True
            )
            return

        if action == "remove":
            remove_ids = {role.id for role in roles}
            left = [rid for rid in current if rid not in remove_ids]
            if left:
                set_join_role_ids(guild.id, target, left, interaction.user.id)
            else:
                clear_join_roles(guild.id, target)
            await interaction.response.send_message(
                f"{TICK_EMOJI} 已從{name}的進團身份拿掉：{'、'.join(role.mention for role in roles)}。"
                f"\n現在{name}進來會拿到：{describe_roles(guild, left)}",
                ephemeral=True,
            )
            return

        unusable = [role for role in roles if role.is_default() or role.managed]
        if unusable:
            await interaction.response.send_message(
                f"⚠️ 這幾個身份組不能拿來當進團身份：{'、'.join(role.mention for role in unusable)}"
                "（@everyone、機器人或整合服務自帶的身份組沒辦法手動發）。",
                ephemeral=True,
            )
            return

        merged = current + [role.id for role in roles if role.id not in current]
        set_join_role_ids(guild.id, target, merged, interaction.user.id)
        text = (
            f"{TICK_EMOJI} 設定成功！之後進伺服器的{name}會自動拿到（共 {len(merged)} 個）：{describe_roles(guild, merged)}。"
            "\n要再加就再下一次指令；要拿掉某幾個，「動作」選移除。已經在伺服器裡的成員不會補發。"
        )
        too_high = [role for role in roles if not role.is_assignable()]
        if too_high:
            text += (
                f"\n⚠️ {'、'.join(role.mention for role in too_high)} 排在機器人的身份組上面，現在還發不出去；"
                "到「伺服器設定 → 身份組」把機器人的身份組拖到它們上面就好。"
            )
        await interaction.response.send_message(text, ephemeral=True)

    async def _open_editor(self, interaction: discord.Interaction, panel_type: str):
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return
        cfg = _get_panel_config(interaction.guild.id, panel_type)
        if not cfg.get("channel_id"):
            cfg["channel_id"] = interaction.channel_id
            _save_panel_config(interaction.guild.id, panel_type, cfg)

        content, embed = _build_event_preview(
            interaction.guild,
            interaction.user,
            panel_type,
            cfg,
            is_editor_preview=True,
        )
        view = EventEditorView(owner_id=interaction.user.id, panel_type=panel_type)
        await interaction.response.send_message(content=content, embed=embed, view=view)

    async def _send_test(self, interaction: discord.Interaction, panel_type: str, target_channel: discord.TextChannel | None):
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return
        target_ch = target_channel or interaction.channel
        if not isinstance(target_ch, discord.TextChannel):
            await interaction.response.send_message("❌ 只能在一般文字頻道使用此指令。", ephemeral=True)
            return

        label = PANEL_DEFAULTS[panel_type]["title_label"]
        cfg = _get_panel_config(interaction.guild.id, panel_type)
        content, embed = _build_event_preview(
            interaction.guild,
            interaction.user,
            panel_type,
            cfg,
            is_editor_preview=False,
        )
        try:
            await target_ch.send(content=content, embed=embed)
            await interaction.response.send_message(
                f"✅ 已在 {target_ch.mention} 發送測試{label}。",
                ephemeral=True,
            )
        except (discord.Forbidden, discord.HTTPException) as e:
            await interaction.response.send_message(
                f"❌ 發送測試{label}失敗：`{e}`",
                ephemeral=True,
            )

    # --- 加入訊息指令 ---
    @app_commands.command(name="編輯加入訊息", description="開啟加入訊息互動表單編輯器，即時調整樣式並查看預覽（管理員專用）")
    @is_bot_admin()
    async def edit_welcome_panel(self, interaction: discord.Interaction):
        await self._open_editor(interaction, "welcome")

    @app_commands.command(name="測試加入訊息", description="發送一則測試加入訊息預覽（可選指定頻道，管理員專用）")
    @app_commands.describe(頻道="（可選）發送測試加入訊息的頻道（不填則為當前頻道）")
    @is_bot_admin()
    async def test_welcome_msg(self, interaction: discord.Interaction, 頻道: discord.TextChannel = None):
        await self._send_test(interaction, "welcome", 頻道)

    # --- 離開訊息指令 ---
    @app_commands.command(name="編輯離開訊息", description="開啟離開訊息互動表單編輯器，即時調整樣式並查看預覽（管理員專用）")
    @is_bot_admin()
    async def edit_leave_panel(self, interaction: discord.Interaction):
        await self._open_editor(interaction, "leave")

    @app_commands.command(name="測試離開訊息", description="發送一則測試離開訊息預覽（可選指定頻道，管理員專用）")
    @app_commands.describe(頻道="（可選）發送測試離開訊息的頻道（不填則為當前頻道）")
    @is_bot_admin()
    async def test_leave_msg(self, interaction: discord.Interaction, 頻道: discord.TextChannel = None):
        await self._send_test(interaction, "leave", 頻道)

    # --- 加成訊息指令 ---
    @app_commands.command(name="編輯加成訊息", description="開啟伺服器加成（Boost）互動表單編輯器，即時調整樣式並查看預覽（管理員專用）")
    @is_bot_admin()
    async def edit_boost_panel(self, interaction: discord.Interaction):
        await self._open_editor(interaction, "boost")

    @app_commands.command(name="測試加成訊息", description="發送一則測試加成訊息預覽（可選指定頻道，管理員專用）")
    @app_commands.describe(頻道="（可選）發送測試加成訊息的頻道（不填則為當前頻道）")
    @is_bot_admin()
    async def test_boost_msg(self, interaction: discord.Interaction, 頻道: discord.TextChannel = None):
        await self._send_test(interaction, "boost", 頻道)


async def setup(bot: commands.Bot):
    await bot.add_cog(WelcomeBoostCog(bot))

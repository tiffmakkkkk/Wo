import datetime
import io
import json
import re
import sqlite3
from contextlib import contextmanager
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands
from database import DEFAULT_EMBED_COLOR, HK_TZ, get_conn, has_bot_admin_permission, is_bot_admin, parse_hex_color

TICK_EMOJI = "<a:rivory_tick:1574809294598053929>"
CROSS_EMOJI = "<a:rivory_cross:1574809561204916264>"
WARN_EMOJI = "<a:b_warn:1577897441074610176>"

DEFAULT_PANEL_NAME = "客服"
DEFAULT_PLACEHOLDER = "請選擇符合你的需求的選項"
DEFAULT_CHANNEL_NAME = "﹒♯ᶻz﹕{option}{name}"
DEFAULT_TICKET_TEXT = "{user} 請直接說明你的需求，會盡快回覆。"
MAX_OPTIONS = 25  # Discord 下拉選單的上限
MAX_PENDING = 10  # 同一個人、同一個選項，已關閉但客服還沒刪除的單最多幾張，避免一直開單把頻道塞滿

# 客服單的狀態：creating 建立中 → open 進行中 → closing 存檔中 → closed 已關閉（頻道還在）→ deleting 刪除中 → deleted


class UserError(Exception):
    """可以直接顯示給操作的人看的錯誤。"""


# ── 資料庫 ────────────────────────────────────────────────

@contextmanager
def db(write: bool = False):
    conn = get_conn()
    conn.row_factory = sqlite3.Row
    try:
        if write:
            conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def ensure_ticket_tables(conn) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS ticket_panels (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            content TEXT,
            embed_json TEXT,
            placeholder TEXT,
            log_channel_id INTEGER,
            UNIQUE (guild_id, name)
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS ticket_options (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            panel_id INTEGER NOT NULL,
            position INTEGER NOT NULL,
            label TEXT NOT NULL,
            description TEXT,
            emoji TEXT,
            role_ids_json TEXT NOT NULL DEFAULT '[]',
            category_id INTEGER,
            channel_name TEXT,
            content TEXT,
            embed_json TEXT
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS ticket_panel_messages (
            message_id INTEGER PRIMARY KEY,
            channel_id INTEGER NOT NULL,
            panel_id INTEGER NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS tickets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER NOT NULL,
            number INTEGER NOT NULL,
            panel_id INTEGER NOT NULL,
            option_id INTEGER NOT NULL,
            option_label TEXT NOT NULL,
            role_ids_json TEXT NOT NULL,
            log_channel_id INTEGER,
            opener_id INTEGER NOT NULL,
            opened_ts INTEGER NOT NULL,
            channel_id INTEGER,
            control_message_id INTEGER,
            status TEXT NOT NULL,
            closed_by INTEGER,
            closed_ts INTEGER,
            handled_by INTEGER,
            note TEXT,
            log_message_id INTEGER,
            file_message_id INTEGER,
            saved_files_json TEXT NOT NULL DEFAULT '[]'
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_tickets_channel ON tickets (channel_id)")


def recover_unfinished(conn) -> None:
    """上次在存檔或刪除途中關機的，退回前一個狀態，讓人可以再按一次。"""
    conn.execute("DELETE FROM tickets WHERE status = 'creating'")
    conn.execute("UPDATE tickets SET status = 'open', closed_by = NULL, closed_ts = NULL WHERE status = 'closing'")
    conn.execute("UPDATE tickets SET status = 'closed' WHERE status = 'deleting'")


def get_panel(panel_id: int) -> Optional[sqlite3.Row]:
    with db() as conn:
        return conn.execute("SELECT * FROM ticket_panels WHERE id = ?", (panel_id,)).fetchone()


def get_or_create_panel(guild_id: int, name: str) -> int:
    with db(write=True) as conn:
        row = conn.execute("SELECT id FROM ticket_panels WHERE guild_id = ? AND name = ?", (guild_id, name)).fetchone()
        if row:
            return row["id"]
        return conn.execute(
            "INSERT INTO ticket_panels (guild_id, name, placeholder) VALUES (?, ?, ?)",
            (guild_id, name, DEFAULT_PLACEHOLDER)
        ).lastrowid


def get_options(panel_id: int) -> list[sqlite3.Row]:
    with db() as conn:
        return conn.execute(
            "SELECT * FROM ticket_options WHERE panel_id = ? ORDER BY position, id", (panel_id,)
        ).fetchall()


def get_option(option_id: int) -> Optional[sqlite3.Row]:
    with db() as conn:
        return conn.execute("SELECT * FROM ticket_options WHERE id = ?", (option_id,)).fetchone()


def add_option(panel_id: int, label: str, description: Optional[str] = None, emoji: Optional[str] = None) -> int:
    with db(write=True) as conn:
        count, last = conn.execute(
            "SELECT COUNT(*), COALESCE(MAX(position), 0) FROM ticket_options WHERE panel_id = ?", (panel_id,)
        ).fetchone()
        if count >= MAX_OPTIONS:
            raise UserError(f"Discord 選單最多只能有 {MAX_OPTIONS} 個選項。")
        return conn.execute(
            "INSERT INTO ticket_options (panel_id, position, label, description, emoji) VALUES (?, ?, ?, ?, ?)",
            (panel_id, last + 1, label, description, emoji)
        ).lastrowid


def move_option(panel_id: int, option_id: int, place: int) -> None:
    """把選項排到第 place 個，其他的順著往後。"""
    with db(write=True) as conn:
        ids = [r["id"] for r in conn.execute(
            "SELECT id FROM ticket_options WHERE panel_id = ? ORDER BY position, id", (panel_id,))]
        if option_id not in ids:
            return
        ids.remove(option_id)
        ids.insert(max(0, min(place - 1, len(ids))), option_id)
        conn.executemany("UPDATE ticket_options SET position = ? WHERE id = ?",
                         [(i, oid) for i, oid in enumerate(ids, 1)])


def update_row(table: str, row_id: int, **values) -> None:
    columns = ", ".join(f"{key} = ?" for key in values)
    with db(write=True) as conn:
        conn.execute(f"UPDATE {table} SET {columns} WHERE id = ?", (*values.values(), row_id))


def change_status(ticket_id: int, old: str, new: str, **values) -> bool:
    """只有狀態還是 old 才改成 new；兩個人同時按，只會有一個人拿到 True。"""
    values["status"] = new
    columns = ", ".join(f"{key} = ?" for key in values)
    with db(write=True) as conn:
        cur = conn.execute(
            f"UPDATE tickets SET {columns} WHERE id = ? AND status = ?", (*values.values(), ticket_id, old))
        return cur.rowcount == 1


def get_ticket(ticket_id: int) -> Optional[sqlite3.Row]:
    with db() as conn:
        return conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()


def get_ticket_by_channel(channel_id: int) -> Optional[sqlite3.Row]:
    with db() as conn:
        return conn.execute(
            "SELECT * FROM tickets WHERE channel_id = ? ORDER BY id DESC LIMIT 1", (channel_id,)).fetchone()


def get_remaining_tickets(guild_id: int, opener_id: int, option_id: int) -> list[sqlite3.Row]:
    """這個人在這個選項底下，頻道還沒刪掉的單。"""
    with db() as conn:
        return conn.execute(
            "SELECT * FROM tickets WHERE guild_id = ? AND opener_id = ? AND option_id = ? AND status != 'deleted'",
            (guild_id, opener_id, option_id)
        ).fetchall()


def create_ticket(guild_id: int, panel: sqlite3.Row, option: sqlite3.Row, opener_id: int) -> sqlite3.Row:
    with db(write=True) as conn:
        number = conn.execute(
            "SELECT COALESCE(MAX(number), 0) + 1 FROM tickets WHERE guild_id = ?", (guild_id,)).fetchone()[0]
        ticket_id = conn.execute(
            """INSERT INTO tickets (guild_id, number, panel_id, option_id, option_label, role_ids_json,
                                    log_channel_id, opener_id, opened_ts, status)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'creating')""",
            (guild_id, number, panel["id"], option["id"], option["label"], option["role_ids_json"],
             panel["log_channel_id"], opener_id, int(discord.utils.utcnow().timestamp()))
        ).lastrowid
        return conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()


def delete_panel(panel_id: int) -> None:
    with db(write=True) as conn:
        conn.execute("DELETE FROM ticket_options WHERE panel_id = ?", (panel_id,))
        conn.execute("DELETE FROM ticket_panel_messages WHERE panel_id = ?", (panel_id,))
        conn.execute("DELETE FROM ticket_panels WHERE id = ?", (panel_id,))


# ── 文字、嵌入、表情 ──────────────────────────────────────

def load_json(text: Optional[str], default):
    try:
        return json.loads(text) if text else default
    except ValueError:
        return default


def clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit - 1] + "…"


def build_embed(embed_json: Optional[str], fill=lambda text: text) -> Optional[discord.Embed]:
    data = load_json(embed_json, {})
    if not any(data.get(key) for key in ("title", "desc", "image")):
        return None
    embed = discord.Embed(
        title=clip(fill(data.get("title") or ""), 256) or None,
        description=clip(fill(data.get("desc") or ""), 4096) or None,
        color=parse_hex_color(data.get("color") or DEFAULT_EMBED_COLOR)
    )
    if data.get("image"):
        embed.set_image(url=data["image"])
    return embed


def split_text(text: str, limit: int = 2000) -> list[str]:
    """超過 Discord 單則上限就切開，盡量切在換行。"""
    parts = []
    while len(text) > limit:
        cut = text.rfind("\n", 1, limit)
        cut = cut if cut > 0 else limit
        parts.append(text[:cut])
        text = text[cut:].lstrip("\n")
    if text:
        parts.append(text)
    return parts


def parse_emoji(client: discord.Client, guild: discord.Guild, text: str) -> Optional[str]:
    """認得 <:名稱:ID>、:名稱:（本伺服器的表情）與一般表情符號。機器人用不了的要在這裡擋下來，
    不然整則面板會被 Discord 退回。"""
    text = text.strip()
    if not text:
        return None
    match = re.fullmatch(r"<a?:\w+:(\d+)>", text)
    if match:
        emoji = client.get_emoji(int(match.group(1)))
    elif re.fullmatch(r":?[A-Za-z0-9_~]{2,}:?", text):
        emoji = discord.utils.get(guild.emojis, name=text.strip(":"))
    else:
        plain = "⃣" in text or not any(ch.isalnum() or ch.isspace() for ch in text)
        if plain and len(text) <= 12:
            return text
        raise UserError(f"看不懂這個表情符號：`{text}`")
    if not emoji or not emoji.is_usable():
        raise UserError(f"機器人用不了這個表情符號：`{text}`（要是機器人所在伺服器的表情）")
    return str(emoji)


def role_mentions(guild: discord.Guild, role_ids: list[int]) -> str:
    return " ".join(role.mention for role in (guild.get_role(rid) for rid in role_ids) if role)


def format_time(when: datetime.datetime) -> str:
    return when.astimezone(HK_TZ).strftime("%Y-%m-%d %H:%M:%S")


async def say(interaction: discord.Interaction, text: str, **kwargs) -> None:
    """只有操作的人看得到的回覆；已經回應過就接在後面。"""
    if interaction.response.is_done():
        await interaction.followup.send(text, ephemeral=True, **kwargs)
    else:
        await interaction.response.send_message(text, ephemeral=True, **kwargs)


async def report_error(interaction: discord.Interaction, error: Exception) -> None:
    if isinstance(error, UserError):
        text = f"{CROSS_EMOJI} {error}"
    elif isinstance(error, discord.Forbidden):
        text = f"{CROSS_EMOJI} 機器人的權限不夠，請確認它有「管理頻道」「管理身份組」，而且看得到那個頻道。"
    else:
        text = f"{CROSS_EMOJI} 發生錯誤：{error}"
    if not isinstance(error, UserError):
        print(f"[客服單] {type(error).__name__}：{error}")
    try:
        await say(interaction, clip(text, 2000))
    except discord.HTTPException as e:
        print(f"[客服單] 錯誤訊息送不出去：{e}")


async def redraw(interaction: discord.Interaction, **kwargs) -> None:
    """更新編輯器那則訊息。要先去問 Discord 才能更新的（發面板、讀訊息），會先 defer 再走後面這條。"""
    if interaction.response.is_done():
        await interaction.edit_original_response(**kwargs)
    else:
        await interaction.response.edit_message(**kwargs)


class BaseView(discord.ui.View):
    async def on_error(self, interaction, error, item):
        await report_error(interaction, error)


class FormModal(discord.ui.Modal):
    """通用表單：fields 是 (代號, TextInput 的設定)，送出後把 {代號: 文字} 交給 handler。"""

    def __init__(self, title: str, fields: list[tuple[str, dict]], handler):
        super().__init__(title=title)
        self.handler = handler
        self.inputs = {}
        for key, options in fields:
            self.inputs[key] = discord.ui.TextInput(**options)
            self.add_item(self.inputs[key])

    async def on_submit(self, interaction: discord.Interaction):
        await self.handler(interaction, {key: (item.value or "").strip() for key, item in self.inputs.items()})

    async def on_error(self, interaction, error):
        await report_error(interaction, error)


def embed_fields(embed_json: Optional[str]) -> list[tuple[str, dict]]:
    data = load_json(embed_json, {})
    return [
        ("title", dict(label="標題", required=False, max_length=256, default=data.get("title") or None)),
        ("desc", dict(label="內文（標題、內文、圖片都清空＝不用嵌入）", required=False, max_length=4000,
                      style=discord.TextStyle.paragraph, default=data.get("desc") or None)),
        ("color", dict(label="顏色（16 進制色碼）", required=False, max_length=7,
                       default=data.get("color") or DEFAULT_EMBED_COLOR)),
        ("image", dict(label="圖片網址", required=False, max_length=1000, default=data.get("image") or None)),
    ]


def embed_from_form(values: dict) -> str:
    if values["color"] and not re.fullmatch(r"#?[0-9a-fA-F]{6}", values["color"]):
        raise UserError("色碼格式錯誤，請輸入 6 位 16 進制色碼（例如 `#d5eeff`）。")
    if values["image"] and not re.match(r"https?://", values["image"]):
        raise UserError("圖片網址要以 http:// 或 https:// 開頭。")
    return json.dumps(values, ensure_ascii=False)


# ── 開單 ────────────────────────────────────────────────

def make_select_options(options: list[sqlite3.Row], with_emoji: bool = True) -> list[discord.SelectOption]:
    return [
        discord.SelectOption(label=o["label"], value=str(o["id"]), description=o["description"] or None,
                             emoji=(o["emoji"] or None) if with_emoji else None)
        for o in options
    ]


class TicketSelect(discord.ui.Select):
    def __init__(self, panel_id: int, placeholder: Optional[str], options: list[discord.SelectOption], disabled=False):
        super().__init__(placeholder=placeholder or DEFAULT_PLACEHOLDER, options=options, disabled=disabled,
                         custom_id=f"ticket_select:{panel_id}")
        self.panel_id = panel_id

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            await open_ticket(interaction, self.panel_id, int(self.values[0]))
        finally:
            await self.reset(interaction)

    async def reset(self, interaction: discord.Interaction):
        """選完會停在那個選項上，同一個選項就沒辦法再選第二次；原樣重送一次選單讓它回到提示文字。"""
        for row in interaction.message.components:
            for item in getattr(row, "children", []):
                if getattr(item, "custom_id", None) == self.custom_id:
                    try:
                        await interaction.message.edit(
                            view=TicketPanelView(self.panel_id, item.placeholder, list(item.options)))
                    except discord.HTTPException as e:
                        print(f"[客服單] 面板選單重設失敗：{e}")
                    return


class TicketPanelView(BaseView):
    def __init__(self, panel_id: int, placeholder: Optional[str], options: list[discord.SelectOption], disabled=False):
        super().__init__(timeout=None)
        self.add_item(TicketSelect(panel_id, placeholder, options, disabled))


_opening: set[tuple[int, int, int]] = set()


async def open_ticket(interaction: discord.Interaction, panel_id: int, option_id: int) -> None:
    guild, member = interaction.guild, interaction.user
    panel, option = get_panel(panel_id), get_option(option_id)
    if not panel or not option or option["panel_id"] != panel_id:
        raise UserError("這個選項已經拿掉了，請選其他選項，或通知管理員更新面板。")

    key = (guild.id, member.id, option_id)
    if key in _opening:
        raise UserError("客服單正在建立，請稍等一下。")
    _opening.add(key)
    try:
        pending = 0
        for old in get_remaining_tickets(guild.id, member.id, option_id):
            channel = guild.get_channel(old["channel_id"] or 0)
            if not channel:
                update_row("tickets", old["id"], status="deleted")  # 頻道被手動刪掉的，不要擋著他再開
            elif old["status"] in ("open", "closing"):
                raise UserError(f"你已經有一張「{option['label']}」的客服單了：{channel.mention}")
            else:
                pending += 1
        if pending >= MAX_PENDING:
            raise UserError(f"你有 {pending} 張「{option['label']}」的客服單還在等客服處理完畢，請稍後再開。")

        ticket = create_ticket(guild.id, panel, option, member.id)
        try:
            channel = await create_ticket_channel(guild, member, option, ticket)
        except BaseException:
            with db(write=True) as conn:
                conn.execute("DELETE FROM tickets WHERE id = ?", (ticket["id"],))
            raise
        update_row("tickets", ticket["id"], status="open", channel_id=channel.id)
    finally:
        _opening.discard(key)

    await send_opening_message(channel, member, option, ticket)
    await say(interaction, f"{TICK_EMOJI} 已經幫你開好客服單：{channel.mention}")


def ticket_channel_name(template: Optional[str], member: discord.Member, label: str, number: int) -> str:
    name = template or DEFAULT_CHANNEL_NAME
    for key, value in (("{option}", label), ("{name}", member.name), ("{user}", member.name), ("{id}", str(number))):
        name = name.replace(key, value)
    return name[:100]


TALK = dict(view_channel=True, send_messages=True, read_message_history=True, attach_files=True, embed_links=True)
# 討論串裡的對話不會出現在頻道訊息裡，存不到檔，所以客服單裡不開放
NO_THREADS = dict(create_public_threads=False, create_private_threads=False)


def channel_permissions(guild: discord.Guild, **wanted) -> discord.PermissionOverwrite:
    """Discord 不准機器人設定它自己沒有的權限，帶了就整個失敗；沒有的先拿掉。"""
    own = guild.me.guild_permissions
    return discord.PermissionOverwrite(**{k: v for k, v in wanted.items() if getattr(own, k, False)})


async def create_ticket_channel(guild: discord.Guild, member: discord.Member, option: sqlite3.Row,
                                ticket: sqlite3.Row) -> discord.TextChannel:
    overwrites = {
        guild.default_role: channel_permissions(guild, view_channel=False, **NO_THREADS),
        guild.me: channel_permissions(guild, **TALK, manage_channels=True, manage_messages=True, pin_messages=True,
                                      mention_everyone=True),  # 身份組沒開放提及時，要有這個才通知得到
        member: channel_permissions(guild, **TALK),
    }
    for rid in load_json(option["role_ids_json"], []):
        role = guild.get_role(rid)
        if role:
            overwrites[role] = channel_permissions(guild, **TALK)

    category = guild.get_channel(option["category_id"] or 0)
    if not isinstance(category, discord.CategoryChannel) or len(category.channels) >= 50:
        category = None  # 分類被刪掉或滿 50 個頻道了：照樣開，只是不放進分類
    return await guild.create_text_channel(
        ticket_channel_name(option["channel_name"], member, option["label"], ticket["number"]),
        category=category, overwrites=overwrites, reason=f"客服單 #{ticket['number']}（{member}）"
    )


def opening_message(guild: discord.Guild, member: discord.Member, option: sqlite3.Row, number: int):
    """回傳（要發的文字，切好段）與嵌入。設定的文字沒有提到開單的人，就在最前面補上，才會通知到。"""
    roles = role_mentions(guild, load_json(option["role_ids_json"], []))

    def fill(text: str) -> str:
        for key, value in (("{user}", member.mention), ("{name}", member.display_name), ("{roles}", roles or "客服人員"),
                           ("{option}", option["label"]), ("{id}", str(number))):
            text = text.replace(key, value)
        return text

    embed = build_embed(option["embed_json"], fill)
    template = option["content"] or ("" if embed else DEFAULT_TICKET_TEXT)
    missing = [value for key, value in (("{user}", member.mention),) if value and key not in template]
    text = "\n".join(part for part in (" ".join(missing), fill(template)) if part)
    return split_text(text), embed


async def send_opening_message(channel: discord.TextChannel, member: discord.Member, option: sqlite3.Row,
                               ticket: sqlite3.Row) -> None:
    parts, embed = opening_message(channel.guild, member, option, ticket["number"])
    mentions = discord.AllowedMentions(everyone=False, users=[member], roles=False)
    for part in parts[:-1]:
        await channel.send(part, allowed_mentions=mentions)
    try:
        message = await channel.send(parts[-1], embed=embed, view=TicketOpenView(), allowed_mentions=mentions)
    except discord.HTTPException as e:
        # 嵌入有問題（例如圖片網址壞掉）也不能讓單子少了關閉按鈕
        print(f"[客服單] 開單訊息送不出去，改成不帶嵌入：選項={option['label']} 錯誤={e}")
        message = await channel.send(parts[-1], view=TicketOpenView(), allowed_mentions=mentions)
    update_row("tickets", ticket["id"], control_message_id=message.id)
    try:
        await message.pin()  # 對話一長就找不到關閉按鈕，釘起來
    except discord.HTTPException:
        pass  # 沒有釘選權限不影響使用


# ── 關閉與存檔 ──────────────────────────────────────────

def is_ticket_staff(interaction: discord.Interaction, ticket: sqlite3.Row) -> bool:
    role_ids = set(load_json(ticket["role_ids_json"], []))
    return has_bot_admin_permission(interaction) or any(r.id in role_ids for r in interaction.user.roles)


def current_ticket(interaction: discord.Interaction) -> sqlite3.Row:
    ticket = get_ticket_by_channel(interaction.channel_id)
    if not ticket:
        raise UserError("這裡不是客服單頻道。")
    return ticket


async def ask_to_close(interaction: discord.Interaction, ticket: sqlite3.Row) -> None:
    if ticket["status"] != "open":
        raise UserError("這張客服單已經關閉了。")
    if interaction.user.id != ticket["opener_id"] and not is_ticket_staff(interaction, ticket):
        raise UserError("只有開單的人和客服人員可以關閉。")
    await say(interaction, "確定要關閉這張客服單嗎？關閉後會存檔，開單的人就不能再發言了。",
              view=ConfirmCloseView(ticket["id"]))


class TicketOpenView(BaseView):
    """開單訊息上的關閉按鈕。重啟後一樣能按。"""

    def __init__(self, disabled: bool = False):
        super().__init__(timeout=None)
        self.close_button.disabled = disabled

    @discord.ui.button(label="關閉客服單", style=discord.ButtonStyle.danger, custom_id="ticket_close")
    async def close_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await ask_to_close(interaction, current_ticket(interaction))


class ConfirmCloseView(BaseView):
    def __init__(self, ticket_id: int):
        super().__init__(timeout=120)
        self.ticket_id = ticket_id

    @discord.ui.button(label="確定關閉", style=discord.ButtonStyle.danger)
    async def confirm_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(content="存檔中…", view=None)
        try:
            await close_ticket(interaction.channel, self.ticket_id, interaction.user)
        except UserError as error:  # 別人先關了、找不到紀錄頻道：原因本身就說得清楚
            await interaction.edit_original_response(content=f"{CROSS_EMOJI} {error}")
            return
        except Exception:
            await interaction.edit_original_response(content="沒有關閉，這張單維持原樣。")
            raise
        await interaction.edit_original_response(content=f"{TICK_EMOJI} 已關閉並存檔。")

    @discord.ui.button(label="取消", style=discord.ButtonStyle.secondary)
    async def cancel_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(content="已取消。", view=None)


class TicketClosedView(BaseView):
    """關閉之後的刪除按鈕：要先填處理事項。重啟後一樣能按。"""

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="填寫處理事項並刪除頻道", style=discord.ButtonStyle.danger, custom_id="ticket_delete")
    async def delete_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        ticket = current_ticket(interaction)
        if not is_ticket_staff(interaction, ticket):
            raise UserError("只有客服人員可以刪除。")
        if ticket["status"] != "closed":
            raise UserError("這張客服單正在處理中，請稍等一下。")

        async def submit(inner: discord.Interaction, values: dict):
            await inner.response.defer(ephemeral=True, thinking=True)
            if not values["note"]:
                raise UserError("請填寫處理事項。")
            await delete_ticket(inner.channel, ticket["id"], inner.user, values["note"])

        await interaction.response.send_modal(FormModal("結束客服單", [
            ("note", dict(label="客服處理事項", style=discord.TextStyle.paragraph, max_length=1000,
                          placeholder="這張單處理了什麼、結果如何", default=ticket["note"] or None)),
        ], submit))


async def close_ticket(channel: discord.TextChannel, ticket_id: int, closer: discord.Member) -> None:
    if not change_status(ticket_id, "open", "closing", closed_by=closer.id,
                         closed_ts=int(discord.utils.utcnow().timestamp())):
        raise UserError("這張客服單已經關閉了。")
    try:
        _, lost = await save_record(channel, get_ticket(ticket_id))
    except BaseException:
        # 沒存到檔就不算關閉
        change_status(ticket_id, "closing", "open", closed_by=None, closed_ts=None)
        raise
    change_status(ticket_id, "closing", "closed")

    ticket = get_ticket(ticket_id)
    locked = await lock_members(channel)
    if ticket["control_message_id"]:
        try:
            await channel.get_partial_message(ticket["control_message_id"]).edit(view=TicketOpenView(disabled=True))
        except discord.HTTPException:
            pass
    text = f"這張客服單已由 {closer.mention} 關閉並存檔。\n客服確認處理完畢後，按下面的按鈕填寫處理事項，頻道就會刪除。"
    if not locked:
        text += f"\n{WARN_EMOJI} 機器人的權限不夠，沒能關掉開單者的發言。"
    if lost:
        text += f"\n{WARN_EMOJI} 這 {len(lost)} 個附件太大或讀不到，沒有存進紀錄，需要的話刪除頻道前請先自行下載：\n" + "、".join(lost)
    try:
        await channel.send(clip(text, 2000), view=TicketClosedView(), allowed_mentions=discord.AllowedMentions.none())
    except discord.HTTPException as e:
        # 單子已經關好也存好了，只是按鈕送不出去：用 /關閉客服單 可以再叫出來
        print(f"[客服單] 關閉後的訊息送不出去：{channel}：{e}")


async def lock_members(channel: discord.TextChannel) -> bool:
    """關閉之後，開單的人和個別加進來的人只能看、不能再發言；身份組不動。"""
    ok = True
    for target, overwrite in list(channel.overwrites.items()):
        if not isinstance(target, discord.Member) or target.id == channel.guild.me.id:
            continue
        overwrite.send_messages = False
        try:
            await channel.set_permissions(target, overwrite=overwrite, reason="客服單已關閉")
        except discord.HTTPException as e:
            print(f"[客服單] 關不掉 {target} 在 {channel} 的發言：{e}")
            ok = False
    return ok


async def delete_ticket(channel: discord.TextChannel, ticket_id: int, handler: discord.Member, note: str) -> None:
    if not change_status(ticket_id, "closed", "deleting", note=note, handled_by=handler.id):
        raise UserError("這張客服單正在處理中，請稍等一下。")
    try:
        # 關閉之後客服可能還有講話，所以刪除前整份重存一次；存不到就不刪。
        # 附件多的時候要存一陣子，這期間又有新訊息就再存一輪
        for _ in range(5):
            last_id, _lost = await save_record(channel, get_ticket(ticket_id))
            newest = [m.id async for m in channel.history(limit=1)]
            if not newest or newest[0] == last_id:
                break
        try:
            await channel.delete(reason=f"客服單處理完畢（{handler}）")
        except discord.NotFound:
            pass  # 已經被別人刪掉了
    except BaseException:
        change_status(ticket_id, "deleting", "closed")
        raise
    change_status(ticket_id, "deleting", "deleted")


async def save_record(channel: discord.TextChannel, ticket: sqlite3.Row) -> tuple[Optional[int], list[str]]:
    """把整張單存到紀錄頻道：面板、文字檔，附件放在面板的討論串。
    關閉時發一次；刪除時補上處理事項，改的是同一則。送不出去會丟例外，呼叫的人要當成沒存到。
    回傳（存到哪一則訊息為止，沒存到的附件檔名）。"""
    guild = channel.guild
    panel = get_panel(ticket["panel_id"])
    log_channel = guild.get_channel((panel["log_channel_id"] if panel else None) or ticket["log_channel_id"] or 0)
    if not log_channel:
        raise UserError("找不到紀錄頻道，請管理員用 `/客服面板` 重新選一個再試。")

    everything = [m async for m in channel.history(limit=None, oldest_first=True)]
    messages = [m for m in everything if not m.is_system()]
    log_message = await send_or_edit(log_channel, ticket["log_message_id"],
                                     embed=record_embed(channel, ticket, messages))
    update_row("tickets", ticket["id"], log_message_id=log_message.id)

    saved = await save_attachments(log_channel, log_message, channel, ticket, messages)
    text = record_text(channel, ticket, messages, saved)
    file = discord.File(io.BytesIO(text.encode("utf-8-sig")), filename=f"ticket-{ticket['number']:04d}.txt")
    file_message = await send_or_edit(log_channel, ticket["file_message_id"], file=file)
    update_row("tickets", ticket["id"], file_message_id=file_message.id)
    lost = [a.filename for m in messages for a in m.attachments if a.id not in saved]
    return (everything[-1].id if everything else None), lost


async def send_or_edit(channel: discord.TextChannel, message_id: Optional[int], embed: Optional[discord.Embed] = None,
                       file: Optional[discord.File] = None) -> discord.Message:
    """改既有的那則；那則被刪掉了（或換了紀錄頻道）就重發一則。"""
    none = discord.AllowedMentions.none()
    if message_id:
        message = channel.get_partial_message(message_id)
        try:
            if embed:
                return await message.edit(embed=embed, allowed_mentions=none)
            return await message.edit(attachments=[file])
        except discord.NotFound:
            if file:
                file.reset()
    if embed:
        return await channel.send(embed=embed, allowed_mentions=none)
    return await channel.send(file=file)


def count_messages(messages: list[discord.Message]) -> tuple[list[tuple[discord.abc.User, int]], int]:
    """每個真人各發了幾則（多的在前），以及機器人的則數。"""
    people, bots = {}, 0
    for message in messages:
        if message.author.bot:
            bots += 1
            continue
        user, count = people.get(message.author.id, (message.author, 0))
        people[message.author.id] = (user, count + 1)
    return sorted(people.values(), key=lambda item: -item[1]), bots


def record_embed(channel: discord.TextChannel, ticket: sqlite3.Row, messages: list[discord.Message]) -> discord.Embed:
    people, _ = count_messages(messages)
    width = len(str(people[0][1])) if people else 1
    value = f"共 {sum(count for _, count in people)} 則"
    for i, (user, count) in enumerate(people):
        line = f"\n`[ {count:>{width}} ]` - {user.mention}"
        if len(value) + len(line) > 980:
            value += f"\n還有 {len(people) - i} 人，完整名單在文字檔"
            break
        value += line

    embed = discord.Embed(title="客服單已關閉", color=parse_hex_color(DEFAULT_EMBED_COLOR))
    embed.add_field(name="客服單名稱", value=channel.name, inline=True)
    embed.add_field(name="開啟者", value=f"<@{ticket['opener_id']}>", inline=True)
    embed.add_field(name="關閉者", value=f"<@{ticket['closed_by']}>", inline=True)
    embed.add_field(name="開啟日期", value=f"<t:{ticket['opened_ts']}:f>", inline=True)
    embed.add_field(name="關閉日期", value=f"<t:{ticket['closed_ts']}:f>", inline=True)
    embed.add_field(name="​", value="​", inline=True)
    embed.add_field(name="客服處理事項", value=ticket["note"] or "（尚未填寫）", inline=False)
    embed.add_field(name="訊息數量", value=value, inline=False)
    embed.set_footer(text=f"客服單 #{ticket['number']}・{ticket['option_label']}")
    return embed


def message_lines(message: discord.Message, saved: set[int]) -> list[str]:
    lines = [message.clean_content] if message.clean_content else []
    for snapshot in getattr(message, "message_snapshots", []):
        lines.append(f"（轉發）{snapshot.content}")
    for attachment in message.attachments:
        lines.append(f"（附件{'' if attachment.id in saved else '，沒存到'}）{attachment.filename}")
    for sticker in message.stickers:
        lines.append(f"（貼圖）{sticker.name}")
    for embed in message.embeds:
        content = "\n".join(x for x in (embed.title, embed.description,
                                         *(f"{f.name}：{f.value}" for f in embed.fields)) if x)
        if content:
            lines.append(f"（嵌入）{content}")
    return lines or ["（沒有文字內容）"]


def record_text(channel: discord.TextChannel, ticket: sqlite3.Row, messages: list[discord.Message],
                saved: set[int]) -> str:
    authors = {m.author.id: m.author for m in messages}

    def who(user_id: int) -> str:
        user = channel.guild.get_member(user_id) or authors.get(user_id)
        return f"{user.display_name}（{user.name}／{user_id}）" if user else f"（{user_id}）"

    def when(ts: int) -> str:
        return format_time(datetime.datetime.fromtimestamp(ts, datetime.timezone.utc))

    people, bots = count_messages(messages)
    out = [
        f"客服單名稱：{channel.name}",
        f"編號：#{ticket['number']}（{ticket['option_label']}）",
        f"開啟者：{who(ticket['opener_id'])}",
        f"關閉者：{who(ticket['closed_by'])}",
        f"開啟日期：{when(ticket['opened_ts'])}",
        f"關閉日期：{when(ticket['closed_ts'])}",
        f"客服處理事項：{ticket['note'] or '（尚未填寫）'}",
    ]
    if ticket["handled_by"]:
        out.append(f"處理人：{who(ticket['handled_by'])}")
    out.append(f"訊息數量：共 {sum(count for _, count in people)} 則（另有機器人 {bots} 則）")
    out += [f"  {count} 則　{user.display_name}（{user.name}）" for user, count in people]
    out += ["", "時間皆為 UTC+8", "─" * 30, ""]

    for message in messages:
        edited = "（編輯過）" if message.edited_at else ""
        out.append(f"[{format_time(message.created_at)}] {message.author.display_name}（{message.author.name}）{edited}")
        reply = message.reference.resolved if message.reference else None
        if isinstance(reply, discord.Message):
            quoted = " ".join(reply.clean_content.split()) or "（沒有文字內容）"
            out.append(f"    ↪ 回覆 {reply.author.display_name}：{clip(quoted, 60)}")
        for line in message_lines(message, saved):
            out += [f"    {row}" for row in line.split("\n")]
        out.append("")
    return "\n".join(out).replace("\n", "\r\n")


async def save_attachments(log_channel: discord.TextChannel, log_message: discord.Message, channel: discord.TextChannel,
                           ticket: sqlite3.Row, messages: list[discord.Message]) -> set[int]:
    """頻道一刪，裡面的圖片跟檔案就會失效，所以重新上傳一份到紀錄面板的討論串。回傳已經存好的附件 ID。
    單一附件存不到（太大、下載失敗）不擋關閉，文字檔會註明。"""
    saved = set(load_json(ticket["saved_files_json"], []))
    limit = log_channel.guild.filesize_limit
    target = None
    for message in messages:
        batches, size = [[]], 0
        for attachment in message.attachments:
            if attachment.id in saved or attachment.size > limit:
                continue
            if size + attachment.size > limit or len(batches[-1]) >= 10:
                batches.append([])
                size = 0
            batches[-1].append(attachment)
            size += attachment.size
        for batch in filter(None, batches):
            try:
                files = [await a.to_file(spoiler=a.is_spoiler()) for a in batch]
                if target is None:
                    target = await attachment_thread(log_channel, log_message, channel.name)
                await target.send(f"{message.author.mention}・{format_time(message.created_at)}", files=files,
                                  allowed_mentions=discord.AllowedMentions.none())
            except Exception as e:
                print(f"[客服單] 附件沒存到：{channel}（訊息 {message.id}）{type(e).__name__}：{e}")
                continue
            saved.update(a.id for a in batch)
            update_row("tickets", ticket["id"], saved_files_json=json.dumps(sorted(saved)))
    return saved


async def attachment_thread(log_channel: discord.TextChannel, log_message: discord.Message, name: str):
    """附件放在紀錄面板的討論串；開不了討論串就直接發在紀錄頻道。"""
    try:
        return await log_message.create_thread(name=clip(f"附件｜{name}", 100), auto_archive_duration=1440)
    except discord.HTTPException:
        try:
            # 刪除前再存一次時，這則已經有討論串了：討論串的 ID 跟訊息相同
            return await log_channel.guild.fetch_channel(log_message.id)
        except discord.HTTPException:
            return log_channel


# ── 面板編輯器（/客服面板）────────────────────────────────

def panel_problems(guild: discord.Guild, panel: sqlite3.Row, options: list[sqlite3.Row]) -> list[str]:
    """還不能發送的原因；空的就是可以發。"""
    problems = []
    if not panel["content"] and not build_embed(panel["embed_json"]):
        problems.append("還沒寫面板文字或嵌入")
    if not options:
        problems.append("還沒有任何選項")
    log_channel = guild.get_channel(panel["log_channel_id"] or 0)
    if not log_channel:
        problems.append("還沒選紀錄頻道")
    else:
        allowed = log_channel.permissions_for(guild.me)
        if not (allowed.view_channel and allowed.send_messages and allowed.embed_links and allowed.attach_files):
            problems.append(f"機器人在 {log_channel.mention} 沒有發言、嵌入或附檔的權限")
    return problems


def panel_message(panel: sqlite3.Row, options: list[sqlite3.Row], disabled: bool = False) -> dict:
    return dict(content=panel["content"] or None, embed=build_embed(panel["embed_json"]),
                view=TicketPanelView(panel["id"], panel["placeholder"], make_select_options(options), disabled))


def published_count(panel_id: int) -> int:
    with db() as conn:
        return conn.execute("SELECT COUNT(*) FROM ticket_panel_messages WHERE panel_id = ?", (panel_id,)).fetchone()[0]


class EditorView(BaseView):
    """編輯器共用：只有下指令的人看得到，所以不用再檢查是誰按的。"""

    def __init__(self):
        super().__init__(timeout=840)

    def add_button(self, label: str, row: int, callback, style=discord.ButtonStyle.secondary, disabled=False):
        button = discord.ui.Button(label=label, row=row, style=style, disabled=disabled)
        button.callback = callback
        self.add_item(button)

    def add_select(self, select, callback):
        select.callback = callback
        self.add_item(select)
        return select


class PanelEditor(EditorView):
    def __init__(self, guild: discord.Guild, panel_id: int):
        super().__init__()
        self.guild = guild
        self.panel = get_panel(panel_id)
        if not self.panel:
            raise UserError("這個面板已經刪掉了。")
        self.options = get_options(panel_id)
        self.published = published_count(panel_id)

        if self.options:
            # 這裡不帶表情：表情之後被刪掉的話，Discord 會退回整則訊息，編輯器就打不開了
            self.option_select = self.add_select(discord.ui.Select(
                placeholder="選一個選項來編輯", options=make_select_options(self.options, with_emoji=False), row=0),
                self.on_pick_option)
        log_channel = guild.get_channel(self.panel["log_channel_id"] or 0)
        self.log_select = self.add_select(discord.ui.ChannelSelect(
            placeholder="關閉後的紀錄要送到哪個頻道", channel_types=[discord.ChannelType.text], row=1,
            default_values=[log_channel] if log_channel else []), self.on_pick_log)

        self.add_button("面板文字", 2, self.on_text)
        self.add_button("面板嵌入", 2, self.on_embed)
        self.add_button("提示文字", 2, self.on_placeholder)
        self.add_button("新增選項", 2, self.on_add_option, discord.ButtonStyle.green)
        self.add_button("從現有面板帶入", 2, self.on_import)
        self.add_button("預覽", 3, self.on_preview)
        self.add_button("發送面板", 3, self.on_send, discord.ButtonStyle.blurple)
        self.add_button(f"更新已發出的面板（{self.published}）", 3, self.on_update, disabled=not self.published)
        self.add_button("刪除面板", 3, self.on_delete, discord.ButtonStyle.danger)

    def summary(self) -> discord.Embed:
        lines = []
        for i, option in enumerate(self.options, 1):
            roles = role_mentions(self.guild, load_json(option["role_ids_json"], []))
            lines.append(f"{i}. {option['emoji'] or ''} **{option['label']}**　{roles or f'{WARN_EMOJI} 還沒選身份組'}")
        problems = panel_problems(self.guild, self.panel, self.options)
        log_channel = self.guild.get_channel(self.panel["log_channel_id"] or 0)
        if problems:
            status = "還不能發送：\n" + "\n".join(f"・{p}" for p in problems)
        else:
            status = f"{TICK_EMOJI} 可以發送。"
            if self.published:
                status += "\n改了面板的文字或選項，要按「更新已發出的面板」才會換上去。"
        if log_channel:
            viewers = sum(1 for member in log_channel.members if not member.bot)
            open_to_all = log_channel.permissions_for(self.guild.default_role).view_channel
            status += (f"\n{WARN_EMOJI + ' ' if open_to_all else ''}客服單的完整對話會存到 {log_channel.mention}，"
                       f"目前有 {viewers} 位成員看得到那裡。")
        embed = discord.Embed(title=f"客服面板：{self.panel['name']}", color=parse_hex_color(DEFAULT_EMBED_COLOR),
                              description="**選項**\n" + ("\n".join(lines) or "（還沒有）"))
        embed.description = clip(embed.description, 4096)
        embed.add_field(name="狀態", value=status, inline=False)
        return embed

    async def show(self, interaction: discord.Interaction, note: Optional[str] = None):
        """重新讀一次資料庫再畫，改完馬上看得到。"""
        view = PanelEditor(self.guild, self.panel["id"])
        await redraw(interaction, content=note, embed=view.summary(), view=view)

    def save(self, **values):
        update_row("ticket_panels", self.panel["id"], **values)

    async def on_pick_option(self, interaction: discord.Interaction):
        await OptionEditor.open(interaction, self.guild, int(self.option_select.values[0]))

    async def on_pick_log(self, interaction: discord.Interaction):
        self.save(log_channel_id=self.log_select.values[0].id)
        await self.show(interaction)

    async def on_text(self, interaction: discord.Interaction):
        async def submit(inner, values):
            self.save(content=values["text"])
            await self.show(inner, "面板文字已更新")
        await interaction.response.send_modal(FormModal("面板文字", [
            ("text", dict(label="顯示在選單上面的文字", style=discord.TextStyle.paragraph, required=False,
                          max_length=2000, default=self.panel["content"] or None)),
        ], submit))

    async def on_embed(self, interaction: discord.Interaction):
        async def submit(inner, values):
            self.save(embed_json=embed_from_form(values))
            await self.show(inner, "面板嵌入已更新")
        await interaction.response.send_modal(FormModal("面板嵌入", embed_fields(self.panel["embed_json"]), submit))

    async def on_placeholder(self, interaction: discord.Interaction):
        async def submit(inner, values):
            self.save(placeholder=values["text"] or DEFAULT_PLACEHOLDER)
            await self.show(inner, "提示文字已更新")
        await interaction.response.send_modal(FormModal("提示文字", [
            ("text", dict(label="選單還沒點開時顯示的文字", required=False, max_length=150,
                          default=self.panel["placeholder"] or DEFAULT_PLACEHOLDER)),
        ], submit))

    async def on_add_option(self, interaction: discord.Interaction):
        async def submit(inner, values):
            emoji = parse_emoji(inner.client, self.guild, values["emoji"])
            option_id = add_option(self.panel["id"], values["label"], values["desc"] or None, emoji)
            await OptionEditor.open(inner, self.guild, option_id, "選項已新增，接著選哪些身份組看得到")
        await interaction.response.send_modal(FormModal("新增選項", [
            ("label", dict(label="選項名稱", max_length=100)),
            ("desc", dict(label="選項說明（可留空）", required=False, max_length=100)),
            ("emoji", dict(label="表情符號（可留空）", required=False, max_length=100,
                           placeholder="一般表情，或本伺服器的 :表情名稱:")),
        ], submit))

    async def on_import(self, interaction: discord.Interaction):
        async def submit(inner, values):
            await inner.response.defer()
            await self.show(inner, await import_panel(inner, self.panel["id"], values["link"]))
        await interaction.response.send_modal(FormModal("從現有面板帶入", [
            ("link", dict(label="訊息連結（會帶入文字、嵌入與選單選項）", max_length=200,
                          placeholder="在那則訊息上按右鍵或長按 → 複製訊息連結")),
        ], submit))

    async def on_preview(self, interaction: discord.Interaction):
        if not self.options or (not self.panel["content"] and not build_embed(self.panel["embed_json"])):
            raise UserError("要先有面板文字（或嵌入）和至少一個選項才能預覽。")
        try:
            await interaction.response.send_message(ephemeral=True,
                                                    **panel_message(self.panel, self.options, disabled=True))
        except discord.HTTPException as e:
            raise UserError(panel_rejected(e))

    async def on_send(self, interaction: discord.Interaction):
        problems = panel_problems(self.guild, self.panel, self.options)
        if problems:
            raise UserError("還不能發送：" + "、".join(problems))
        await interaction.response.edit_message(content="要發送到哪個頻道？", embed=None, view=SendPanelView(self))

    async def on_update(self, interaction: discord.Interaction):
        if not self.options:
            raise UserError("至少要有一個選項。")
        await interaction.response.defer()
        await self.show(interaction, await update_published(self.guild, self.panel, self.options))

    async def on_delete(self, interaction: discord.Interaction):
        async def confirm(inner):
            delete_panel(self.panel["id"])
            await inner.response.edit_message(
                content=f"已刪除面板「{self.panel['name']}」。已經發出去的面板訊息請自行刪除。", embed=None, view=None)

        view = EditorView()
        view.add_button("確定刪除", 0, confirm, discord.ButtonStyle.danger)
        view.add_button("返回", 0, self.show)
        await interaction.response.edit_message(
            content=f"確定要刪除面板「{self.panel['name']}」和它的 {len(self.options)} 個選項嗎？進行中的客服單不受影響。",
            embed=None, view=view)


def panel_rejected(error: discord.HTTPException) -> str:
    return f"Discord 不接受這個面板，通常是選項的表情符號或圖片網址有問題：{clip(error.text or str(error), 500)}"


class SendPanelView(EditorView):
    def __init__(self, editor: PanelEditor):
        super().__init__()
        self.editor = editor
        self.select = self.add_select(discord.ui.ChannelSelect(
            placeholder="選擇頻道", channel_types=[discord.ChannelType.text], row=0), self.on_pick)
        self.add_button("返回", 1, editor.show)

    async def on_pick(self, interaction: discord.Interaction):
        panel, options = self.editor.panel, self.editor.options
        channel = self.editor.guild.get_channel(self.select.values[0].id)
        if not channel:
            raise UserError("找不到這個頻道。")
        allowed = channel.permissions_for(interaction.user)
        if not (allowed.view_channel and allowed.send_messages):
            raise UserError(f"你在 {channel.mention} 沒有發言權限，不能把面板發到那裡。")
        await interaction.response.defer()
        try:
            message = await channel.send(allowed_mentions=discord.AllowedMentions.none(),
                                         **panel_message(panel, options))
        except discord.Forbidden:
            raise UserError(f"機器人在 {channel.mention} 沒有發言權限。")
        except discord.HTTPException as e:
            raise UserError(panel_rejected(e))
        with db(write=True) as conn:
            conn.execute("INSERT INTO ticket_panel_messages (message_id, channel_id, panel_id) VALUES (?, ?, ?)",
                         (message.id, channel.id, panel["id"]))
        await self.editor.show(interaction, f"{TICK_EMOJI} 已發送到 {channel.mention}")


async def update_published(guild: discord.Guild, panel: sqlite3.Row, options: list[sqlite3.Row]) -> str:
    with db() as conn:
        rows = conn.execute("SELECT * FROM ticket_panel_messages WHERE panel_id = ?", (panel["id"],)).fetchall()
    done, gone, failed = 0, [], []
    for row in rows:
        channel = guild.get_channel(row["channel_id"])
        if not channel:
            gone.append(row["message_id"])
            continue
        try:
            await channel.get_partial_message(row["message_id"]).edit(
                allowed_mentions=discord.AllowedMentions.none(), **panel_message(panel, options))
            done += 1
        except discord.NotFound:
            gone.append(row["message_id"])
        except discord.HTTPException as e:
            failed.append(f"{channel.mention}：{panel_rejected(e)}")
    with db(write=True) as conn:
        conn.executemany("DELETE FROM ticket_panel_messages WHERE message_id = ?", [(mid,) for mid in gone])
    note = f"{TICK_EMOJI} 已更新 {done} 則面板。"
    if gone:
        note += f"（{len(gone)} 則已經被刪掉，不再追蹤）"
    if failed:
        note += f"\n{CROSS_EMOJI} 沒更新成功：" + "；".join(failed)
    return clip(note, 2000)


async def import_panel(interaction: discord.Interaction, panel_id: int, link: str) -> str:
    """把一則現成的面板訊息（別的機器人發的也可以）搬進來：文字、嵌入、提示文字、選項名稱與表情。"""
    guild = interaction.guild
    match = re.search(r"channels/(\d+)/(\d+)/(\d+)", link)
    if not match or int(match.group(1)) != guild.id:
        raise UserError("請貼這個伺服器裡的訊息連結。")
    channel = guild.get_channel_or_thread(int(match.group(2)))
    allowed = channel.permissions_for(interaction.user) if channel else None
    if not allowed or not (allowed.view_channel and allowed.read_message_history):
        raise UserError("找不到那個頻道，或你沒有權限看。")
    try:
        message = await channel.fetch_message(int(match.group(3)))
    except discord.HTTPException:
        raise UserError("讀不到那則訊息，請確認機器人看得到那個頻道。")

    values, notes = {}, []
    if message.content:
        values["content"] = message.content[:2000]
        notes.append("文字")
    if message.embeds:
        source = message.embeds[0]
        values["embed_json"] = json.dumps({
            "title": source.title or "", "desc": (source.description or "")[:4000],
            "color": str(source.color) if source.color else DEFAULT_EMBED_COLOR, "image": source.image.url or "",
        }, ensure_ascii=False)
        notes.append("嵌入")

    existing = {o["label"] for o in get_options(panel_id)}
    added, dropped = 0, []
    for item in [child for row in message.components for child in getattr(row, "children", [])]:
        for source in getattr(item, "options", []):
            values.setdefault("placeholder", item.placeholder or DEFAULT_PLACEHOLDER)
            if source.label in existing:
                continue
            try:
                emoji = parse_emoji(interaction.client, guild, str(source.emoji or ""))
            except UserError:
                emoji = None
                dropped.append(source.label)
            add_option(panel_id, source.label, source.description, emoji)
            existing.add(source.label)
            added += 1
    if added:
        notes.append(f"{added} 個選項")
    if not notes:
        raise UserError("那則訊息沒有可以帶入的文字或選單。")
    if values:
        update_row("ticket_panels", panel_id, **values)
    text = f"{TICK_EMOJI} 已帶入：{'、'.join(notes)}。"
    if added:
        text += "接著逐一選每個選項，設定看得到的身份組。"
    if dropped:
        text += f"\n{WARN_EMOJI} 這幾個選項的表情機器人用不了，先拿掉了：{'、'.join(dropped)}"
    return clip(text, 2000)


class OptionEditor(EditorView):
    def __init__(self, guild: discord.Guild, option: sqlite3.Row):
        super().__init__()
        self.guild = guild
        self.option = option
        roles = [r for r in (guild.get_role(rid) for rid in load_json(option["role_ids_json"], [])) if r]
        category = guild.get_channel(option["category_id"] or 0)
        self.role_select = self.add_select(discord.ui.RoleSelect(
            placeholder="哪些身份組看得到、負責處理（可多選）", min_values=0, max_values=25, row=0,
            default_values=roles), self.on_roles)
        self.category_select = self.add_select(discord.ui.ChannelSelect(
            placeholder="客服單要開在哪個分類底下（可不選）", channel_types=[discord.ChannelType.category],
            min_values=0, max_values=1, row=1, default_values=[category] if category else []), self.on_category)
        self.add_button("名稱與頻道名", 2, self.on_basic)
        self.add_button("開單文字", 2, self.on_text)
        self.add_button("開單嵌入", 2, self.on_embed)
        self.add_button("預覽", 2, self.on_preview)
        self.add_button("返回", 3, self.on_back, discord.ButtonStyle.blurple)
        self.add_button("刪除選項", 3, self.on_delete, discord.ButtonStyle.danger)

    @classmethod
    async def open(cls, interaction: discord.Interaction, guild: discord.Guild, option_id: int,
                   note: Optional[str] = None):
        option = get_option(option_id)
        if not option:
            raise UserError("這個選項已經刪掉了。")
        view = cls(guild, option)
        await interaction.response.edit_message(content=note, embed=view.summary(interaction.user), view=view)

    def summary(self, member: discord.Member) -> discord.Embed:
        option = self.option
        category = self.guild.get_channel(option["category_id"] or 0)
        roles = role_mentions(self.guild, load_json(option["role_ids_json"], []))
        embed = discord.Embed(title=f"選項：{option['label']}", color=parse_hex_color(DEFAULT_EMBED_COLOR))
        embed.add_field(name="看得到的身份組", inline=False,
                        value=clip(roles, 1024) or f"{WARN_EMOJI} 還沒選，現在只有管理員看得到")
        embed.add_field(name="分類", value=category.name if category else "（不放進分類）", inline=True)
        embed.add_field(name="頻道名稱", inline=True,
                        value=ticket_channel_name(option["channel_name"], member, option["label"], 1))
        embed.add_field(name="開單文字", value=clip(option["content"] or DEFAULT_TICKET_TEXT, 500), inline=False)
        embed.add_field(name="開單嵌入", value="有" if build_embed(option["embed_json"]) else "沒有", inline=True)
        return embed

    async def saved(self, interaction: discord.Interaction, note: Optional[str] = None, **values):
        update_row("ticket_options", self.option["id"], **values)
        await self.open(interaction, self.guild, self.option["id"], note)

    async def on_roles(self, interaction: discord.Interaction):
        if any(role.id == self.guild.id for role in self.role_select.values):
            raise UserError("不能選 @everyone，這樣所有人都看得到客服單。")
        await self.saved(interaction, role_ids_json=json.dumps([role.id for role in self.role_select.values]))

    async def on_category(self, interaction: discord.Interaction):
        values = self.category_select.values
        await self.saved(interaction, category_id=values[0].id if values else None)

    async def on_basic(self, interaction: discord.Interaction):
        option = self.option
        order = [o["id"] for o in get_options(option["panel_id"])]
        if option["id"] not in order:
            raise UserError("這個選項已經刪掉了。")

        async def submit(inner, values):
            if not values["place"].isdecimal() or int(values["place"]) < 1:
                raise UserError("「排在選單的第幾個」請填數字。")
            emoji = parse_emoji(inner.client, self.guild, values["emoji"])
            move_option(option["panel_id"], option["id"], int(values["place"]))
            await self.saved(inner, "選項已更新", label=values["label"], description=values["desc"] or None,
                             emoji=emoji, channel_name=values["channel"] or None)

        await interaction.response.send_modal(FormModal("名稱與頻道名", [
            ("label", dict(label="選項名稱", max_length=100, default=option["label"])),
            ("desc", dict(label="選項說明（可留空）", required=False, max_length=100, default=option["description"] or None)),
            ("emoji", dict(label="表情符號（可留空）", required=False, max_length=100, default=option["emoji"] or None)),
            ("channel", dict(label="頻道名稱：{option} 選項 {name} 帳號 {id} 編號", required=False, max_length=100,
                             default=option["channel_name"] or DEFAULT_CHANNEL_NAME)),
            ("place", dict(label="排在選單的第幾個", max_length=2, default=str(order.index(option["id"]) + 1))),
        ], submit))

    async def on_text(self, interaction: discord.Interaction):
        async def submit(inner, values):
            await self.saved(inner, "開單文字已更新", content=values["text"])
        await interaction.response.send_modal(FormModal("開單文字", [
            ("text", dict(label="{user} 開單的人 {name} 名稱 {roles} 身份組 {id} 編號", required=False, max_length=2000,
                          style=discord.TextStyle.paragraph, default=self.option["content"] or DEFAULT_TICKET_TEXT)),
        ], submit))

    async def on_embed(self, interaction: discord.Interaction):
        async def submit(inner, values):
            await self.saved(inner, "開單嵌入已更新", embed_json=embed_from_form(values))
        await interaction.response.send_modal(FormModal("開單嵌入", embed_fields(self.option["embed_json"]), submit))

    async def on_preview(self, interaction: discord.Interaction):
        parts, embed = opening_message(self.guild, interaction.user, self.option, 1)
        await interaction.response.defer()
        for part in parts[:-1]:
            await interaction.followup.send(part, ephemeral=True)
        extra = {"embed": embed} if embed else {}
        await interaction.followup.send(parts[-1], ephemeral=True, view=TicketOpenView(disabled=True), **extra)

    async def on_back(self, interaction: discord.Interaction):
        view = PanelEditor(self.guild, self.option["panel_id"])
        await interaction.response.edit_message(content=None, embed=view.summary(), view=view)

    async def on_delete(self, interaction: discord.Interaction):
        with db(write=True) as conn:
            conn.execute("DELETE FROM ticket_options WHERE id = ?", (self.option["id"],))
        view = PanelEditor(self.guild, self.option["panel_id"])
        await interaction.response.edit_message(
            content=f"已刪除選項「{self.option['label']}」", embed=view.summary(), view=view)


# ── 指令 ────────────────────────────────────────────────

class TicketCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_load(self):
        with db(write=True) as conn:
            ensure_ticket_tables(conn)
            recover_unfinished(conn)
            panel_ids = [row["id"] for row in conn.execute("SELECT id FROM ticket_panels")]
        self.bot.add_view(TicketOpenView())
        self.bot.add_view(TicketClosedView())
        for panel_id in panel_ids:
            # 選單認的是 custom_id，真正的選項以發出去的那則訊息為準，這裡只是佔位
            self.bot.add_view(TicketPanelView(panel_id, None, [discord.SelectOption(label="—", value="0")]))

    @app_commands.command(name="客服面板", description="建立、編輯與發送客服單面板（團內管理員／管理員專用）")
    @app_commands.describe(名稱="面板的名字，用來分辨不同面板（不填＝客服）")
    @app_commands.guild_only()
    @is_bot_admin()
    async def panel(self, interaction: discord.Interaction, 名稱: app_commands.Range[str, 1, 50] = DEFAULT_PANEL_NAME):
        panel_id = get_or_create_panel(interaction.guild.id, 名稱.strip() or DEFAULT_PANEL_NAME)
        view = PanelEditor(interaction.guild, panel_id)
        await interaction.response.send_message(embed=view.summary(), view=view, ephemeral=True)

    @panel.autocomplete("名稱")
    async def panel_autocomplete(self, interaction: discord.Interaction, current: str):
        with db() as conn:
            names = [row["name"] for row in conn.execute(
                "SELECT name FROM ticket_panels WHERE guild_id = ? ORDER BY name", (interaction.guild_id,))]
        return [app_commands.Choice(name=n, value=n) for n in names if current in n][:25]

    @app_commands.command(name="客服單身份", description="把身份組或成員加進目前這張客服單（客服人員使用）")
    @app_commands.describe(身份組="要加進來的身份組", 身份組2="（選填）", 身份組3="（選填）",
                           成員="（選填）只加一個人", 動作="加入（預設）或移出")
    @app_commands.choices(動作=[
        app_commands.Choice(name="加入", value="add"),
        app_commands.Choice(name="移出", value="remove"),
    ])
    @app_commands.guild_only()
    async def ticket_access(
        self,
        interaction: discord.Interaction,
        身份組: Optional[discord.Role] = None,
        身份組2: Optional[discord.Role] = None,
        身份組3: Optional[discord.Role] = None,
        成員: Optional[discord.Member] = None,
        動作: Optional[app_commands.Choice[str]] = None,
    ):
        try:
            await change_access(interaction, [t for t in (身份組, 身份組2, 身份組3, 成員) if t],
                                動作 is not None and 動作.value == "remove")
        except (UserError, discord.HTTPException) as error:
            await report_error(interaction, error)


    @app_commands.command(name="關閉客服單", description="關閉目前這張客服單（按鈕那則訊息不見時用）")
    @app_commands.guild_only()
    async def close_command(self, interaction: discord.Interaction):
        try:
            ticket = current_ticket(interaction)
            if ticket["status"] == "closed" and is_ticket_staff(interaction, ticket):
                await say(interaction, "這張客服單已經關閉，確認處理完畢後按下面的按鈕。", view=TicketClosedView())
            else:
                await ask_to_close(interaction, ticket)
        except (UserError, discord.HTTPException) as error:
            await report_error(interaction, error)


async def change_access(interaction: discord.Interaction, targets: list, remove: bool) -> None:
    ticket = current_ticket(interaction)
    if not is_ticket_staff(interaction, ticket):
        raise UserError("只有客服人員可以用這個指令。")
    if ticket["status"] != "open":
        raise UserError("這張客服單已經關閉了。")
    if not targets:
        raise UserError("請至少選一個身份組或成員。")
    guild, channel = interaction.guild, interaction.channel
    fixed = {guild.id, guild.me.id, ticket["opener_id"], *load_json(ticket["role_ids_json"], [])}
    blocked = [t.mention for t in targets if t.id in fixed]
    if blocked:
        raise UserError(f"{'、'.join(blocked)} 不能用這個指令更改（開單的人、這張單原本的客服身份組、@everyone）。")

    await interaction.response.defer(ephemeral=True, thinking=True)
    done = []
    try:
        for target in targets:
            await channel.set_permissions(target, overwrite=None if remove else channel_permissions(guild, **TALK),
                                          reason=f"客服單身份（{interaction.user}）")
            done.append(target)
    finally:
        if done:
            names = "、".join(t.mention for t in done)
            await channel.send(
                f"{TICK_EMOJI} {interaction.user.mention} 已把 {names} {'移出' if remove else '加進'}這張客服單。",
                allowed_mentions=discord.AllowedMentions(
                    everyone=False, users=[] if remove else [t for t in done if isinstance(t, discord.Member)],
                    roles=[] if remove else [t for t in done if isinstance(t, discord.Role)]))
    await say(interaction, "完成。")


async def setup(bot: commands.Bot):
    await bot.add_cog(TicketCog(bot))
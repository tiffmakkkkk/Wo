import json
import re
from pathlib import Path
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands
from database import DEFAULT_EMBED_COLOR, get_conn, is_bot_admin, now_hk_str, parse_hex_color

TICK_EMOJI = "<a:rivory_tick:1580161845518536824>"
CROSS_EMOJI = "<a:rivory_cross:1580161520191672433>"
WARN_EMOJI = "<a:warn:1580161540601151538>"
LETTER_EMOJI = "<:letter:1583351241398820885>"
ARROE_EMOJI = "<a:Double_headed_arrow:1580161597698084934>"
BIN_EMOJI = "<:Bin:1583354336715612181>"
CAKE_EMOJI = "<:Birthday_cake:1583361216204636262>"
POPPER_EMOJI = "<a:party_popper:1583363944679215125>"
MELODY_EMOJI = "<:Melody:1583370088243798139>"

def get_panel_data(panel_name: str):
    with get_conn() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT title, description, placeholder, options, color FROM panels WHERE panel_name = ?",
            (panel_name,)
        )
        row = cursor.fetchone()
        if row:
            return {
                "title": row[0],
                "desc": row[1],
                "placeholder": row[2],
                "options": json.loads(row[3]) if row[3] else [],
                "color": row[4] or DEFAULT_EMBED_COLOR
            }
    return None


# 11 月初用舊版機器人發的面板，選單的 custom_id 是固定的 persistent_select_menu（沒有帶面板名稱）；
# 現在的程式只認 panel_select:<面板名稱>，所以那些舊面板一點就是「該應用程式未及時回應」。
# 這裡讓機器人也接得住舊面板，並在第一次被點時把它換成新版選單，不必刪掉重發。
LEGACY_SELECT_ID = "persistent_select_menu"


def find_legacy_panel(labels: list) -> Optional[str]:
    """舊面板沒有記是哪個面板，用選單上的選項標籤找回來：選項重疊最多的那個面板。
    至少要有一半的標籤對得上才算，避免只因為一兩個同名選項就認錯面板。"""
    with get_conn() as conn:
        rows = conn.execute("SELECT panel_name, options FROM panels").fetchall()
    label_set = set(labels)
    best, best_score = None, 0
    for panel_name, opts_json in rows:
        try:
            opts = json.loads(opts_json) if opts_json else []
        except (TypeError, ValueError):
            continue
        score = len({o.get("label") for o in opts} & label_set)
        if score > best_score:
            best, best_score = panel_name, score
    if best is None or best_score * 2 < len(label_set):
        return None
    return best


# 一次性的面板內容更新：(記號, 面板名稱, panel_updates/ 底下的內容檔)。
# 2026-12-08：地圖換成〈地圖身份圖鑑〉討論串裡的最新版（12-07 定稿，各頻道連結都對過還在）。
# 每個記號只做一次（記在 panel_migrations），之後用 /建立面板 改的內容不會被蓋回去。
PANEL_UPDATES_DIR = Path(__file__).resolve().parent.parent / "panel_updates"
ONE_TIME_PANEL_UPDATES = [
    ("20261208_map_latest", "map", "map_20261208.json"),
]


def apply_one_time_panel_updates(conn) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS panel_migrations (name TEXT PRIMARY KEY, applied_at TEXT)")
    for key, panel_name, filename in ONE_TIME_PANEL_UPDATES:
        if conn.execute("SELECT 1 FROM panel_migrations WHERE name = ?", (key,)).fetchone():
            continue
        try:
            content = json.loads((PANEL_UPDATES_DIR / filename).read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            # 不記號，修好內容檔之後下次重啟會再試
            print(f"[面板] 讀不到更新內容 {filename}，這次先跳過：{e}")
            continue
        rows = conn.execute("SELECT user_id, options FROM panels WHERE panel_name = ?", (panel_name,)).fetchall()
        for user_id, opts_json in rows:
            try:
                opts = json.loads(opts_json) if opts_json else []
            except (TypeError, ValueError):
                continue
            existing = {o.get("label"): o for o in opts}
            # 照內容檔的順序換內容；內容檔沒有、但資料庫裡有的選項保留在最後
            updated = []
            for label, response in content.items():
                option = dict(existing.get(label) or {"label": label, "desc": f"查看 {label}"})
                option["response"] = response
                updated.append(option)
            updated += [o for o in opts if o.get("label") not in content]
            conn.execute(
                "UPDATE panels SET options = ? WHERE user_id = ? AND panel_name = ?",
                (json.dumps(updated, ensure_ascii=False), user_id, panel_name)
            )
            print(f"[面板] 已把面板【{panel_name}】換成最新內容（{filename}，{len(updated)} 格，一次性）")
        conn.execute("INSERT INTO panel_migrations (name, applied_at) VALUES (?, ?)", (key, now_hk_str()))


def save_panel_data(user_id: int, panel_name: str, data: dict):
    options_str = json.dumps(data.get("options", []), ensure_ascii=False)
    color_str = data.get("color", DEFAULT_EMBED_COLOR)
    with get_conn() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT OR REPLACE INTO panels (user_id, panel_name, title, description, placeholder, options, color)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (user_id, panel_name, data.get("title"), data.get("desc"), data.get("placeholder"), options_str, color_str))
        conn.commit()


def get_reaction_role_mapping(message_id: str) -> dict:
    with get_conn() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT emoji, role_id FROM reaction_roles WHERE message_id = ?", (message_id,))
        return {row[0]: row[1] for row in cursor.fetchall()}


def save_reaction_role(message_id: str, emoji: str, role_id: int):
    with get_conn() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT OR REPLACE INTO reaction_roles (message_id, emoji, role_id)
            VALUES (?, ?, ?)
        """, (message_id, emoji, role_id))
        conn.commit()


MAX_CLAIM_ROLES = 5  # 一個反應最多綁幾個身份組（/領取身份 的選項數）


def ensure_multi_reaction_table(conn) -> None:
    # 一個反應對多個身份組。表名與欄位沿用 multi_reaction_roles（之前那版建過），已經存進去的綁定照樣讀得到。
    conn.execute("""
        CREATE TABLE IF NOT EXISTS multi_reaction_roles (
            message_id TEXT NOT NULL,
            emoji TEXT NOT NULL,
            guild_id INTEGER NOT NULL,
            role_ids_json TEXT NOT NULL,
            PRIMARY KEY (message_id, emoji)
        )
    """)


def emoji_key(emoji: str) -> str:
    """比對用的表情符號：自訂表情比 ID（表情改名也對得上），一般表情去掉 U+FE0F（❤ 跟 ❤️ 當成同一個）。"""
    text = str(emoji).strip()
    match = re.fullmatch(r"<a?:\w+:(\d+)>", text)
    if match:
        return match.group(1)
    return text.replace("\ufe0f", "")


def save_claim_roles(message_id: str, emoji: str, guild_id: int, role_ids: list[int]):
    """存一組「訊息＋表情 → 多個身份組」。同一則訊息同一個表情只留一組：新舊兩張表裡對得上的先刪掉再寫。"""
    key = emoji_key(emoji)
    with get_conn() as conn:
        ensure_multi_reaction_table(conn)
        for table in ("multi_reaction_roles", "reaction_roles"):
            rows = conn.execute(f"SELECT emoji FROM {table} WHERE message_id = ?", (message_id,)).fetchall()
            for (saved,) in rows:
                if emoji_key(saved) == key:
                    conn.execute(f"DELETE FROM {table} WHERE message_id = ? AND emoji = ?", (message_id, saved))
        conn.execute("""
            INSERT OR REPLACE INTO multi_reaction_roles (message_id, emoji, guild_id, role_ids_json)
            VALUES (?, ?, ?, ?)
        """, (message_id, str(emoji).strip(), guild_id, json.dumps(role_ids)))
        conn.commit()


def get_claim_role_ids(message_id: str, emoji: str) -> list[int]:
    """點這個反應要給哪些身份組。先找多身份組的綁定；沒有再找舊的單一綁定（以前用 /領取身份 設好的照常能用）。"""
    key = emoji_key(emoji)
    text = str(emoji)
    with get_conn() as conn:
        ensure_multi_reaction_table(conn)
        rows = conn.execute(
            "SELECT emoji, role_ids_json FROM multi_reaction_roles WHERE message_id = ?", (message_id,)
        ).fetchall()
    for saved, ids_json in rows:
        if emoji_key(saved) == key:
            try:
                return [int(rid) for rid in json.loads(ids_json)]
            except (TypeError, ValueError):
                return []
    for saved, role_id in get_reaction_role_mapping(message_id).items():
        # 舊綁定沿用原本的比對方式，再多認一種：去掉 U+FE0F 後相同
        if saved == text or saved in text or emoji_key(saved) == key:
            return [role_id]
    return []


class PublicSelectMenu(discord.ui.Select):
    def __init__(self, options_data: list, placeholder: str, panel_name: str = "default"):
        discord_options = [
            discord.SelectOption(label=opt["label"], value=f"opt_{i}", description=opt.get("desc", "點擊查看詳情"))
            for i, opt in enumerate(options_data)
        ]
        super().__init__(
            placeholder=placeholder,
            min_values=1,
            max_values=1,
            options=discord_options,
            custom_id=f"panel_select:{panel_name}"
        )
        self.options_data = options_data

    async def callback(self, interaction: discord.Interaction):
        idx = int(self.values[0].split("_")[1])
        await interaction.response.send_message(content=self.options_data[idx]["response"], ephemeral=True)


class PublicPanelView(discord.ui.View):
    def __init__(self, data: dict, is_preview: bool = False, user_id: int = None, panel_name: str = None):
        super().__init__(timeout=None)
        self.user_id = user_id
        self.panel_name = panel_name

        if data.get("options"):
            self.add_item(PublicSelectMenu(data["options"], data.get("placeholder", "請選擇內容..."), panel_name or "default"))

        if is_preview:
            buttons = [
                ("標題", discord.ButtonStyle.secondary, 1, "btn_title", self.edit_title_callback),
                ("內文", discord.ButtonStyle.secondary, 1, "btn_desc", self.edit_desc_callback),
                ("提示文字", discord.ButtonStyle.secondary, 1, "btn_ph", self.edit_placeholder_callback),
                ("顏色", discord.ButtonStyle.secondary, 1, "btn_color", self.edit_color_callback),
                ("新增選項", discord.ButtonStyle.green, 2, "btn_add", self.add_option_callback),
                ("刪除選項", discord.ButtonStyle.danger, 2, "btn_del", self.delete_option_callback),
                ("發送訊息", discord.ButtonStyle.blurple, 2, "btn_send", self.send_message_callback),
            ]
            for label, style, row, cid, cb in buttons:
                btn = discord.ui.Button(label=label, style=style, row=row, custom_id=cid)
                btn.callback = cb
                self.add_item(btn)

    async def edit_title_callback(self, interaction: discord.Interaction):
        await interaction.response.send_modal(EditTitleModal(self.user_id, self.panel_name))

    async def edit_desc_callback(self, interaction: discord.Interaction):
        await interaction.response.send_modal(EditDescModal(self.user_id, self.panel_name))

    async def edit_placeholder_callback(self, interaction: discord.Interaction):
        await interaction.response.send_modal(EditPlaceholderModal(self.user_id, self.panel_name))

    async def edit_color_callback(self, interaction: discord.Interaction):
        await interaction.response.send_modal(EditColorModal(self.user_id, self.panel_name))

    async def add_option_callback(self, interaction: discord.Interaction):
        await interaction.response.send_modal(AddOptionModal(self.user_id, self.panel_name))

    async def delete_option_callback(self, interaction: discord.Interaction):
        data = get_panel_data(self.panel_name)
        if not data or not data.get("options"):
            await interaction.response.send_message("目前沒有任何選項可以刪除", ephemeral=True)
            return
        await interaction.response.send_modal(DeleteOptionModal(self.user_id, self.panel_name, data["options"]))

    async def send_message_callback(self, interaction: discord.Interaction):
        await interaction.response.send_modal(SendChannelModal(self.user_id, self.panel_name))


async def refresh_preview(interaction: discord.Interaction, user_id: int, panel_name: str, success_msg: str):
    data = get_panel_data(panel_name)
    embed = discord.Embed(
        title=data.get("title") or None,
        description=data.get("desc"),
        color=parse_hex_color(data.get("color", DEFAULT_EMBED_COLOR))
    )
    view = PublicPanelView(data, is_preview=True, user_id=user_id, panel_name=panel_name)
    await interaction.response.edit_message(content=f"{success_msg}\n\n預覽畫面 (面板名稱: {panel_name})：", embed=embed, view=view)


class EditTitleModal(discord.ui.Modal, title="設定面板標題"):
    title_input = discord.ui.TextInput(label="請輸入新的面板標題", required=False)

    def __init__(self, user_id, panel_name):
        super().__init__()
        self.user_id = user_id
        self.panel_name = panel_name
        data = get_panel_data(panel_name)
        if data:
            self.title_input.default = data.get("title", "")

    async def on_submit(self, interaction: discord.Interaction):
        data = get_panel_data(self.panel_name) or {}
        data["title"] = self.title_input.value
        save_panel_data(self.user_id, self.panel_name, data)
        await refresh_preview(interaction, self.user_id, self.panel_name, "標題已更新")


class EditDescModal(discord.ui.Modal, title="設定面板主內文"):
    desc_input = discord.ui.TextInput(label="請輸入新的面板主內文", style=discord.TextStyle.paragraph, required=True)

    def __init__(self, user_id, panel_name):
        super().__init__()
        self.user_id = user_id
        self.panel_name = panel_name
        data = get_panel_data(panel_name)
        if data:
            self.desc_input.default = data.get("desc", "")

    async def on_submit(self, interaction: discord.Interaction):
        data = get_panel_data(self.panel_name) or {}
        data["desc"] = self.desc_input.value
        save_panel_data(self.user_id, self.panel_name, data)
        await refresh_preview(interaction, self.user_id, self.panel_name, "內文已更新")


class EditPlaceholderModal(discord.ui.Modal, title="設定下拉選單提示文字"):
    ph_input = discord.ui.TextInput(label="選單未點開時顯示的提示文字", required=True)

    def __init__(self, user_id, panel_name):
        super().__init__()
        self.user_id = user_id
        self.panel_name = panel_name
        data = get_panel_data(panel_name)
        if data:
            self.ph_input.default = data.get("placeholder", "")

    async def on_submit(self, interaction: discord.Interaction):
        data = get_panel_data(self.panel_name) or {}
        data["placeholder"] = self.ph_input.value
        save_panel_data(self.user_id, self.panel_name, data)
        await refresh_preview(interaction, self.user_id, self.panel_name, "提示文字已更新")


class EditColorModal(discord.ui.Modal, title="設定面板顏色 (16進制色碼)"):
    color_input = discord.ui.TextInput(label="請輸入 16 進制色碼", placeholder="例如：#d5eeff", required=True, max_length=7)

    def __init__(self, user_id, panel_name):
        super().__init__()
        self.user_id = user_id
        self.panel_name = panel_name
        data = get_panel_data(panel_name)
        if data:
            self.color_input.default = data.get("color", DEFAULT_EMBED_COLOR)

    async def on_submit(self, interaction: discord.Interaction):
        clean = self.color_input.value.strip().lstrip("#")
        if len(clean) != 6 or any(c not in "0123456789abcdefABCDEF" for c in clean):
            await interaction.response.send_message(
                "<a:rivory_cross:1574809561204916264> 色碼格式錯誤，請輸入 6 位 16 進制色碼（例如 `#d5eeff`）。",
                ephemeral=True
            )
            return
        hex_code = f"#{clean.lower()}"
        data = get_panel_data(self.panel_name) or {}
        data["color"] = hex_code
        save_panel_data(self.user_id, self.panel_name, data)
        await refresh_preview(interaction, self.user_id, self.panel_name, f"顏色已更新為 `{hex_code}`")


class AddOptionModal(discord.ui.Modal, title="新增清單選項"):
    label_input = discord.ui.TextInput(label="選項名稱", required=True)
    resp_input = discord.ui.TextInput(label="點擊後彈出的回覆內容", style=discord.TextStyle.paragraph, required=True)

    def __init__(self, user_id, panel_name):
        super().__init__()
        self.user_id = user_id
        self.panel_name = panel_name

    async def on_submit(self, interaction: discord.Interaction):
        data = get_panel_data(self.panel_name) or {"options": []}
        if len(data["options"]) >= 25:
            await interaction.response.send_message("Discord 選單最多只能有 25 個選項", ephemeral=True)
            return
        data["options"].append({
            "label": self.label_input.value,
            "response": self.resp_input.value,
            "desc": f"查看 {self.label_input.value}"
        })
        save_panel_data(self.user_id, self.panel_name, data)
        await refresh_preview(interaction, self.user_id, self.panel_name, f"成功新增選項：{self.label_input.value}")


class DeleteOptionModal(discord.ui.Modal, title="刪除指定清單選項"):
    index_input = discord.ui.TextInput(label="請輸入要刪除的選項編號", placeholder="例如：1", required=True)

    def __init__(self, user_id, panel_name, options):
        super().__init__()
        self.user_id = user_id
        self.panel_name = panel_name
        self.index_input.label = f"輸入要刪除的編號 (現有總數: {len(options)})"

    async def on_submit(self, interaction: discord.Interaction):
        try:
            idx = int(self.index_input.value.strip()) - 1
            data = get_panel_data(self.panel_name)
            if data and 0 <= idx < len(data["options"]):
                removed = data["options"].pop(idx)
                save_panel_data(self.user_id, self.panel_name, data)
                await refresh_preview(interaction, self.user_id, self.panel_name, f"已經成功刪除選項：{removed['label']}")
            else:
                await interaction.response.send_message("編號不正確，請重新輸入", ephemeral=True)
        except ValueError:
            await interaction.response.send_message("請輸入純數字編號", ephemeral=True)


class SendChannelModal(discord.ui.Modal, title="發送訊息到公開頻道"):
    channel_id_input = discord.ui.TextInput(label="請輸入目標頻道 ID", placeholder="例如：123456789012345678", required=True)

    def __init__(self, user_id, panel_name):
        super().__init__()
        self.user_id = user_id
        self.panel_name = panel_name

    async def on_submit(self, interaction: discord.Interaction):
        try:
            channel_id = int(self.channel_id_input.value.strip())
            channel = interaction.guild.get_channel(channel_id)
            if not channel:
                await interaction.response.send_message("找不到該頻道，請確認 ID 是否正確", ephemeral=True)
                return

            data = get_panel_data(self.panel_name)
            if not data:
                await interaction.response.send_message("找不到面板資料", ephemeral=True)
                return

            embed = discord.Embed(
                title=data.get("title") or None,
                description=data.get("desc"),
                color=parse_hex_color(data.get("color", DEFAULT_EMBED_COLOR))
            )
            await channel.send(embed=embed, view=PublicPanelView(data, is_preview=False, panel_name=self.panel_name))
            await interaction.response.send_message(
                f"成功！面板【{self.panel_name}】已經正式發送到 {channel.mention} 頻道，所有人均可見",
                ephemeral=True
            )
        except ValueError:
            await interaction.response.send_message("頻道 ID 格式錯誤，必須全部是數字", ephemeral=True)


class PanelCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_load(self):
        with get_conn() as conn:
            apply_one_time_panel_updates(conn)
            cursor = conn.cursor()
            cursor.execute("SELECT panel_name, title, description, placeholder, options, color FROM panels")
            for panel_name, title, desc, ph, opts, color in cursor.fetchall():
                data = {
                    "title": title,
                    "desc": desc,
                    "placeholder": ph,
                    "options": json.loads(opts) if opts else [],
                    "color": color or DEFAULT_EMBED_COLOR
                }
                self.bot.add_view(PublicPanelView(data, is_preview=False, panel_name=panel_name))
            ensure_multi_reaction_table(conn)
            conn.commit()

    @commands.Cog.listener()
    async def on_interaction(self, interaction: discord.Interaction):
        """接住舊面板的選單（custom_id＝persistent_select_menu），新面板照原本的方式處理。"""
        if interaction.type != discord.InteractionType.component:
            return
        data = interaction.data or {}
        if data.get("custom_id") != LEGACY_SELECT_ID or interaction.response.is_done():
            return
        values = data.get("values") or []
        labels, chosen = [], None
        for row in (interaction.message.components if interaction.message else []):
            for item in getattr(row, "children", []):
                if getattr(item, "custom_id", None) != LEGACY_SELECT_ID:
                    continue
                for opt in getattr(item, "options", []):
                    labels.append(opt.label)
                    if values and opt.value == values[0]:
                        chosen = opt.label
        panel_name = find_legacy_panel(labels) if labels else None
        data = get_panel_data(panel_name) if panel_name else None
        response = None
        if data and chosen:
            response = next((o.get("response") for o in data.get("options", []) if o.get("label") == chosen), None)
        if not data:
            response = "{WARN_EMOJI} 找不到這個面板的內容，請管理員用 /建立面板 重新發送一次。"
        elif not response:
            response = "{WARN_EMOJI} 這個選項已經拿掉了，選單剛更新，請再選一次。"
        try:
            await interaction.response.send_message(content=response, ephemeral=True)
        except discord.HTTPException as e:
            # 這次會查那麼久就是因為失敗不出聲，所以這裡一定要留一行
            print(f"[舊面板] 回覆失敗：面板={panel_name} 選項={chosen} 錯誤={e}")

        # 第一次被點就把舊選單換成資料庫裡的新版選單（panel_select:<面板名稱>），
        # 之後用 /建立面板 改選項或刪選項，這則訊息也會跟著變
        if data and data.get("options") and interaction.message:
            try:
                await interaction.message.edit(view=PublicPanelView(data, is_preview=False, panel_name=panel_name))
                print(f"[舊面板] 已把訊息 {interaction.message.id} 換成新版選單（面板={panel_name}）")
            except discord.HTTPException as e:
                print(f"[舊面板] 換新版選單失敗：訊息={interaction.message.id} 面板={panel_name} 錯誤={e}")

    async def _handle_reaction_role(self, payload: discord.RawReactionActionEvent, add: bool):
        if not payload.guild_id or (payload.member and payload.member.bot):
            return
        role_ids = get_claim_role_ids(str(payload.message_id), str(payload.emoji))
        if not role_ids:
            return

        guild = self.bot.get_guild(payload.guild_id)
        if not guild:
            return
        member = payload.member or guild.get_member(payload.user_id)
        if not member:
            try:
                member = await guild.fetch_member(payload.user_id)
            except discord.HTTPException:
                return
        if member.bot:
            return

        # 只動機器人給得了的身份組；點了就補上還沒有的，取消就收回身上有的
        roles = [role for role in (guild.get_role(rid) for rid in role_ids) if role and role.is_assignable()]
        if add:
            roles = [role for role in roles if role not in member.roles]
        else:
            roles = [role for role in roles if role in member.roles]
        if not roles:
            return
        try:
            if add:
                await member.add_roles(*roles, reason="領取身份：點了反應")
            else:
                await member.remove_roles(*roles, reason="領取身份：取消反應")
        except discord.HTTPException as e:
            print(f"[領取身份] {'給' if add else '收回'}身份組失敗（訊息 {payload.message_id}）：{e}")

    @commands.Cog.listener()
    async def on_raw_reaction_add(self, payload: discord.RawReactionActionEvent):
        await self._handle_reaction_role(payload, add=True)

    @commands.Cog.listener()
    async def on_raw_reaction_remove(self, payload: discord.RawReactionActionEvent):
        await self._handle_reaction_role(payload, add=False)

    @app_commands.command(name="建立面板", description="開啟或建立指定名稱的公開管理預覽面板")
    @app_commands.describe(面板名稱="輸入此面板的自訂名稱")
    async def create_panel(self, interaction: discord.Interaction, 面板名稱: str):
        user_id = interaction.user.id
        data = get_panel_data(面板名稱)
        if not data:
            data = {
                "title": f"面板 - {面板名稱}",
                "desc": "-\n。",
                "placeholder": "-",
                "options": [{"label": "規則說明", "response": "這是預設的規則詳細內容...", "desc": "查看規則"}],
                "color": DEFAULT_EMBED_COLOR
            }
            save_panel_data(user_id, 面板名稱, data)

        embed = discord.Embed(
            title=data["title"],
            description=data["desc"],
            color=parse_hex_color(data.get("color", DEFAULT_EMBED_COLOR))
        )
        view = PublicPanelView(data, is_preview=True, user_id=user_id, panel_name=面板名稱)
        await interaction.response.send_message(
            content=f"預覽畫面 (面板名稱：{面板名稱})：\n你可以透過下方按鈕隨意修改標題、內文、提示文字、顏色、新增選項或刪除選項，確認無誤後即可點擊發送訊息",
            embed=embed,
            view=view
        )

    @app_commands.command(name="領取身份", description="設定訊息反應與身份組的自動領取綁定，一個反應最多 5 個身份組（團內管理員／管理員專用）")
    @app_commands.describe(
        訊息編號="請輸入或貼上目標訊息的 ID",
        表情符號="請輸入想要的表情符號（例如 🎮 或自訂表情）",
        身份組="點這個反應會拿到的身份組",
        身份組2="（選填）同一個反應一起給的身份組",
        身份組3="（選填）同一個反應一起給的身份組",
        身份組4="（選填）同一個反應一起給的身份組",
        身份組5="（選填）同一個反應一起給的身份組",
    )
    @is_bot_admin()
    async def claim_role(
        self,
        interaction: discord.Interaction,
        訊息編號: str,
        表情符號: str,
        身份組: discord.Role,
        身份組2: Optional[discord.Role] = None,
        身份組3: Optional[discord.Role] = None,
        身份組4: Optional[discord.Role] = None,
        身份組5: Optional[discord.Role] = None,
    ):
        str_msg_id = 訊息編號.strip()
        emoji_str = 表情符號.strip()
        if not str_msg_id.isdigit():
            await interaction.response.send_message("{WARN_EMOJI} 訊息編號要是一串數字（對訊息按右鍵 →「複製訊息 ID」）。", ephemeral=True)
            return

        roles: list[discord.Role] = []
        for role in (身份組, 身份組2, 身份組3, 身份組4, 身份組5):
            if role and role not in roles:
                roles.append(role)
        unusable = [role for role in roles if role.is_default() or role.managed]
        if unusable:
            await interaction.response.send_message(
                f"{WARN_EMOJI} 這幾個身份組不能拿來領取：{'、'.join(role.mention for role in unusable)}"
                "（@everyone、機器人或整合服務自帶的身份組沒辦法手動發）。",
                ephemeral=True
            )
            return

        save_claim_roles(str_msg_id, emoji_str, interaction.guild_id, [role.id for role in roles])
        role_mentions = "、".join(role.mention for role in roles)
        too_high = [role for role in roles if not role.is_assignable()]
        note = ""
        if too_high:
            note = (f"\n{WARN_EMOJI} {'、'.join(role.mention for role in too_high)} 排在機器人的身份組上面，現在還發不出去；"
                    "到「伺服器設定 → 身份組」把機器人的身份組拖到它們上面就好。")

        try:
            msg = await interaction.channel.fetch_message(int(str_msg_id))
            await msg.add_reaction(emoji_str)
        except Exception:
            await interaction.response.send_message(
                "{WARN_EMOJI} 綁定成功！但機器人無法在該訊息上自動添加符號（可能訊息不在這個頻道或權限不足），請手動去補上符號。"
                f"\n點 `{emoji_str}` 會拿到：{role_mentions}{note}",
                ephemeral=True
            )
            return

        await interaction.response.send_message(
            f"<a:rivory_tick:1574809294598053929> 設定成功！成員只要在訊息 `{str_msg_id}` 點擊 `{emoji_str}`，即可一次獲得：{role_mentions}。"
            f"\n同一則訊息、同一個表情再設定一次，會整組換成新的。{note}",
            ephemeral=True
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(PanelCog(bot))
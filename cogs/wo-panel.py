import json
import discord
from discord import app_commands
from discord.ext import commands
from database import DEFAULT_EMBED_COLOR, get_conn, is_bot_admin, parse_hex_color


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

    async def _handle_reaction_role(self, payload: discord.RawReactionActionEvent, add: bool):
        if payload.member and payload.member.bot:
            return
        role_mapping = get_reaction_role_mapping(str(payload.message_id))
        if not role_mapping:
            return

        emoji_str = str(payload.emoji)
        target_role_id = next(
            (r_id for saved_emoji, r_id in role_mapping.items() if saved_emoji == emoji_str or saved_emoji in emoji_str),
            None
        )
        if not target_role_id:
            return

        guild = self.bot.get_guild(payload.guild_id)
        if not guild:
            return
        role = guild.get_role(target_role_id)
        member = guild.get_member(payload.user_id)
        if not member:
            try:
                member = await guild.fetch_member(payload.user_id)
            except discord.HTTPException:
                return
        if role and member:
            try:
                if add:
                    await member.add_roles(role)
                else:
                    await member.remove_roles(role)
            except discord.Forbidden:
                pass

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
                "title": f"伺服器公告面板 - {面板名稱}",
                "desc": "這裡沒有多餘的喧囂，只有潮汐與陪伴。\n在此期間請循規而行。",
                "placeholder": "請選擇你要查看的區域...",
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

    @app_commands.command(name="領取身份", description="設定訊息表情符號與身份組的自動領取綁定（團內管理員／管理員專用）")
    @app_commands.describe(
        訊息編號="請輸入或貼上目標訊息的 ID",
        表情符號="請輸入想要的表情符號（例如 🎮 或自訂表情）",
        身份組="請選擇要綁定的身份組"
    )
    @is_bot_admin()
    async def claim_role(self, interaction: discord.Interaction, 訊息編號: str, 表情符號: str, 身份組: discord.Role):
        str_msg_id = 訊息編號.strip()
        save_reaction_role(str_msg_id, 表情符號, 身份組.id)

        try:
            msg = await interaction.channel.fetch_message(int(str_msg_id))
            await msg.add_reaction(表情符號)
        except Exception:
            await interaction.response.send_message(
                "⚠️ 綁定成功！但機器人無法在該訊息上自動添加符號（可能訊息不在這個頻道或權限不足），請手動去補上符號。",
                ephemeral=True
            )
            return

        await interaction.response.send_message(
            f"<a:rivory_tick:1574809294598053929> 設定成功！成員只要在訊息 `{str_msg_id}` 點擊 `{表情符號}`，即可自動獲得 {身份組.mention} 身份組。",
            ephemeral=True
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(PanelCog(bot))

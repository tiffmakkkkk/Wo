import re
from urllib.parse import urlparse
import aiohttp
import discord
from discord import app_commands
from discord.ext import commands
from database import DEFAULT_EMBED_COLOR, has_bot_admin_permission

TICK_EMOJI = "<a:rivory_tick:1580161845518536824>"
CROSS_EMOJI = "<a:rivory_cross:1580161520191672433>"
WARN_EMOJI = "<a:warn:1580161540601151538>"
LETTER_EMOJI = "<:letter:1583351241398820885>"
ARROE_EMOJI = "<a:Double_headed_arrow:1580161597698084934>"
BIN_EMOJI = "<:Bin:1583354336715612181>"
CAKE_EMOJI = "<:Birthday_cake:1583361216204636262>"
POPPER_EMOJI = "<a:party_popper:1583363944679215125>"
MELODY_EMOJI = "<:Melody:1583370088243798139>"

CUSTOM_EMOJI_RE = re.compile(r"^<(a?):([A-Za-z0-9_]{2,32}):(\d{15,22})>$")
EMOJI_ID_RE = re.compile(r"^(\d{15,22})$")


def sanitize_emoji_name(raw: str | None, fallback: str = "copied_emoji") -> str:
    if not raw:
        return fallback
    cleaned = re.sub(r"[^A-Za-z0-9_]", "_", raw.strip())
    cleaned = re.sub(r"_+", "_", cleaned).strip("_")
    if len(cleaned) < 2:
        cleaned = (cleaned + "_emoji")[:2].ljust(2, "_")
    return cleaned[:32]


def parse_emoji_source(source: str, custom_name: str | None = None) -> dict | None:
    text = source.strip()

    m_custom = CUSTOM_EMOJI_RE.match(text)
    if m_custom:
        animated = bool(m_custom.group(1))
        orig_name = m_custom.group(2)
        emoji_id = m_custom.group(3)
        ext = "gif" if animated else "png"
        url = f"https://cdn.discordapp.com/emojis/{emoji_id}.{ext}?size=128&quality=lossless"
        final_name = sanitize_emoji_name(custom_name, orig_name)
        return {
            "name": final_name,
            "emoji_id": emoji_id,
            "animated": animated,
            "url": url,
            "raw_mention": f"<{'a' if animated else ''}:{orig_name}:{emoji_id}>",
            "colon_id": f":{final_name}:",
        }

    m_id = EMOJI_ID_RE.match(text)
    if m_id:
        emoji_id = m_id.group(1)
        final_name = sanitize_emoji_name(custom_name, f"emoji_{emoji_id[-6:]}")
        url = f"https://cdn.discordapp.com/emojis/{emoji_id}.gif?size=128&quality=lossless"
        return {
            "name": final_name,
            "emoji_id": emoji_id,
            "animated": True,
            "url": url,
            "raw_mention": f"<a:{final_name}:{emoji_id}>",
            "colon_id": f":{final_name}:",
        }

    parsed = urlparse(text)
    if parsed.scheme in ("http", "https") and parsed.netloc:
        path = parsed.path or ""
        base_filename = path.rsplit("/", 1)[-1].split("?", 1)[0]
        stem = base_filename.rsplit(".", 1)[0] if "." in base_filename else base_filename
        ext = base_filename.rsplit(".", 1)[-1].lower() if "." in base_filename else "png"
        animated = ext == "gif"

        discord_emoji_match = re.search(r"/emojis/(\d{15,22})\.(gif|png|jpg|jpeg|webp)", path, re.IGNORECASE)
        emoji_id = discord_emoji_match.group(1) if discord_emoji_match else "外部圖片"
        if discord_emoji_match:
            animated = discord_emoji_match.group(2).lower() == "gif"

        final_name = sanitize_emoji_name(custom_name, stem or "custom_emoji")
        return {
            "name": final_name,
            "emoji_id": emoji_id,
            "animated": animated,
            "url": text,
            "raw_mention": f"<{'a' if animated else ''}:{final_name}:{emoji_id}>" if emoji_id.isdigit() else f":{final_name}:",
            "colon_id": f":{final_name}:",
        }

    return None


async def download_emoji_bytes(session: aiohttp.ClientSession, info: dict) -> tuple[bytes | None, bool]:
    urls_to_try = [info["url"]]
    if str(info["emoji_id"]).isdigit() and info["url"].endswith((".gif?size=128&quality=lossless", ".png?size=128&quality=lossless")):
        eid = info["emoji_id"]
        urls_to_try = [
            f"https://cdn.discordapp.com/emojis/{eid}.gif?size=128&quality=lossless",
            f"https://cdn.discordapp.com/emojis/{eid}.png?size=128&quality=lossless",
        ]

    for u in urls_to_try:
        try:
            async with session.get(u, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                if resp.status == 200:
                    data = await resp.read()
                    if data:
                        is_gif = u.lower().endswith(".gif") or ".gif?" in u.lower() or data[:6] in (b"GIF87a", b"GIF89a")
                        return data, is_gif
        except Exception:
            continue
    return None, info["animated"]


class AddEmojiToServerButton(discord.ui.Button):
    def __init__(self, info: dict):
        super().__init__(
            label="新增至伺服器",
            emoji="{MELODY_EMOJI}",
            style=discord.ButtonStyle.secondary,
            custom_id="add_emoji_to_server_btn"
        )
        self.info = info

    async def callback(self, interaction: discord.Interaction):
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message(f"{CROSS_EMOJI} 只能在伺服器內使用此功能。", ephemeral=True)
            return

        if not has_bot_admin_permission(interaction) and not interaction.user.guild_permissions.manage_emojis_and_stickers:
            await interaction.response.send_message(
                f"{CROSS_EMOJI} 你需要「管理表情與貼圖」或管理員權限才能新增表情至伺服器。",
                ephemeral=True
            )
            return

        if not interaction.guild.me or not interaction.guild.me.guild_permissions.manage_emojis_and_stickers:
            await interaction.response.send_message(
                f"{CROSS_EMOJI} 機器人缺少「管理表情與貼圖」權限，無法新增表情。",
                ephemeral=True
            )
            return

        await interaction.response.defer(ephemeral=True)

        async with aiohttp.ClientSession() as session:
            img_bytes, _ = await download_emoji_bytes(session, self.info)

        if not img_bytes:
            await interaction.followup.send(
                f"{CROSS_EMOJI} 無法下載表情圖片，請確認表情或連結是否有效。",
                ephemeral=True
            )
            return

        try:
            created = await interaction.guild.create_custom_emoji(
                name=self.info["name"],
                image=img_bytes,
                reason=f"由 {interaction.user} 透過 /複製表情 新增"
            )
        except discord.HTTPException as e:
            await interaction.followup.send(
                f"{CROSS_EMOJI} 新增表情失敗（可能已達伺服器表情上限或名稱不合法）：`{e}`",
                ephemeral=True
            )
            return

        emoji_display = f"<a:{created.name}:{created.id}>" if created.animated else f"<:{created.name}:{created.id}>"
        await interaction.followup.send(
            f"{TICK_EMOJI} 已將 {emoji_display}（`{created.name}` · ID: `{created.id}`）新增至 **{interaction.guild.name}**！",
            ephemeral=True
        )


class EmojiInfoView(discord.ui.View):
    def __init__(self, info: dict):
        super().__init__(timeout=300)
        self.add_item(AddEmojiToServerButton(info))


class EmojiCloneCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="複製表情", description="解析自訂表情／表情ID／圖片連結並可一鍵新增至伺服器")
    @app_commands.describe(
        表情="自訂表情（如 <:name:id> / <a:name:id>）、表情 ID，或圖片網址",
        名稱="（可選）指定新增至伺服器時的表情名稱（2~32 個英數或底線字元）"
    )
    async def copy_emoji(self, interaction: discord.Interaction, 表情: str, 名稱: str = None):
        info = parse_emoji_source(表情, 名稱)
        if not info:
            await interaction.response.send_message(
                f"{CROSS_EMOJI} 無法辨識的表情或連結格式。請輸入自訂表情、表情 ID，或有效的圖片網址。",
                ephemeral=True
            )
            return

        category_text = "動態" if info["animated"] else "靜態"
        embed = discord.Embed(
            title="表情符號",
            color=discord.Color.from_str(DEFAULT_EMBED_COLOR)
        )
        embed.add_field(name="表情名稱", value=info["name"], inline=False)
        embed.add_field(name="表情符號ID", value=str(info["emoji_id"]), inline=False)
        embed.add_field(name="完整ID", value=info["colon_id"], inline=False)
        embed.add_field(name="表情符號連結", value=info["url"], inline=False)
        embed.add_field(name="表情類別", value=category_text, inline=False)
        embed.set_thumbnail(url=info["url"])

        if interaction.guild:
            embed.set_footer(text=f"{interaction.guild.name} • 點擊下方按鈕即可新增至伺服器")

        await interaction.response.send_message(embed=embed, view=EmojiInfoView(info))


async def setup(bot: commands.Bot):
    await bot.add_cog(EmojiCloneCog(bot))
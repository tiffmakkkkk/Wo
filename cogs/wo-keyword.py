import json
import random
import re
import discord
from discord import app_commands
from discord.ext import commands
from database import DEFAULT_EMBED_COLOR, get_conn, is_bot_admin

REPLY_SEP = "|||"
PURE_NUMBER_RE = re.compile(r"^\d+$")


def _ensure_keyword_tables(conn):
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS keyword_replies (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER,
            keyword TEXT,
            reply TEXT,
            UNIQUE(guild_id, keyword)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS keyword_ignored_channels (
            guild_id INTEGER,
            channel_id INTEGER,
            PRIMARY KEY (guild_id, channel_id)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS keyword_trigger_channels (
            guild_id INTEGER,
            channel_id INTEGER,
            PRIMARY KEY (guild_id, channel_id)
        )
        """
    )


def _get_channel_id_list(conn, table: str, guild_id: int) -> list[int]:
    _ensure_keyword_tables(conn)
    rows = conn.execute(
        f"SELECT channel_id FROM {table} WHERE guild_id = ? ORDER BY channel_id ASC",
        (guild_id,),
    ).fetchall()
    return [int(r[0]) for r in rows]


def _set_channel_id_list(conn, table: str, guild_id: int, channel_ids: list[int]):
    _ensure_keyword_tables(conn)
    conn.execute(f"DELETE FROM {table} WHERE guild_id = ?", (guild_id,))
    unique_ids = []
    for cid in channel_ids:
        c_int = int(cid)
        if c_int not in unique_ids:
            unique_ids.append(c_int)
    for cid in unique_ids:
        conn.execute(
            f"INSERT OR IGNORE INTO {table} (guild_id, channel_id) VALUES (?, ?)",
            (guild_id, cid),
        )


def _parse_multi_channels_input(raw: str | None, guild: discord.Guild) -> list[int]:
    if not raw or not raw.strip():
        return []
    ids: list[int] = []
    for token in re.split(r"[\s,，、]+", raw.strip()):
        token = token.strip()
        if not token:
            continue
        m = re.match(r"^<#(\d+)>$", token)
        cid_str = m.group(1) if m else token
        if cid_str.isdigit():
            cid = int(cid_str)
            if guild.get_channel(cid) and cid not in ids:
                ids.append(cid)
        else:
            clean_name = cid_str.lstrip("#").lower()
            for ch in guild.text_channels:
                if ch.name.lower() == clean_name and ch.id not in ids:
                    ids.append(ch.id)
    return ids


def _format_channel_mentions(guild: discord.Guild, channel_ids: list[int]) -> str:
    if not channel_ids:
        return "無（全部文字頻道皆可觸發）"
    parts = []
    for cid in channel_ids:
        ch = guild.get_channel(cid)
        parts.append(ch.mention if ch else f"<#{cid}> (`{cid}`)")
    return "、".join(parts)


class KeywordChannelSelect(discord.ui.ChannelSelect):
    def __init__(self, guild_id: int, initial_ids: list[int]):
        default_vals = [discord.Object(id=cid) for cid in initial_ids[:25]]
        super().__init__(
            placeholder="選擇可觸發關鍵詞的頻道（留空表示全部頻道皆可觸發）...",
            channel_types=[discord.ChannelType.text],
            min_values=0,
            max_values=25,
            default_values=default_vals,
        )
        self.guild_id = guild_id

    async def callback(self, interaction: discord.Interaction):
        if not interaction.guild:
            return
        selected_ids = [ch.id for ch in self.values]
        with get_conn() as conn:
            _set_channel_id_list(conn, "keyword_trigger_channels", self.guild_id, selected_ids)
            conn.commit()
        await interaction.response.edit_message(
            content=(
                "<a:rivory_tick:1574809294598053929> 已更新關鍵詞可觸發頻道設定：\n"
                f"{_format_channel_mentions(interaction.guild, selected_ids)}"
            ),
            view=None,
        )


class KeywordTriggerChannelView(discord.ui.View):
    def __init__(self, guild_id: int, initial_ids: list[int]):
        super().__init__(timeout=120)
        self.add_item(KeywordChannelSelect(guild_id, initial_ids))


class KeywordCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        with get_conn() as conn:
            _ensure_keyword_tables(conn)
            conn.commit()

    @app_commands.command(name="新增關鍵詞", description="新增或更新自動回覆關鍵詞（多組回覆可用 ||| 分隔）（管理員專用）")
    @app_commands.describe(關鍵詞="觸發關鍵詞", 回覆="回覆內容，多組可用 ||| 分隔隨機抽取")
    @is_bot_admin()
    async def add_keyword(self, interaction: discord.Interaction, 關鍵詞: str, 回覆: str):
        if not interaction.guild:
            return
        kw = 關鍵詞.strip()
        rep = 回覆.strip()
        if not kw or not rep:
            await interaction.response.send_message(
                "<a:rivory_cross:1574809561204916264> 關鍵詞與回覆內容不能為空。",
                ephemeral=True,
            )
            return
        with get_conn() as conn:
            _ensure_keyword_tables(conn)
            conn.execute(
                """
                INSERT INTO keyword_replies (guild_id, keyword, reply)
                VALUES (?, ?, ?)
                ON CONFLICT(guild_id, keyword) DO UPDATE SET reply = excluded.reply
                """,
                (interaction.guild.id, kw, rep),
            )
            conn.commit()
        options_cnt = len([p.strip() for p in rep.split(REPLY_SEP) if p.strip()])
        await interaction.response.send_message(
            f"<a:rivory_tick:1574809294598053929> 已儲存關鍵詞 **`{kw}`**（共 `{options_cnt}` 組回覆）。",
            ephemeral=True,
        )

    @app_commands.command(name="刪除關鍵詞", description="刪除指定的自動回覆關鍵詞（管理員專用）")
    @app_commands.describe(關鍵詞="要刪除的關鍵詞")
    @is_bot_admin()
    async def delete_keyword(self, interaction: discord.Interaction, 關鍵詞: str):
        if not interaction.guild:
            return
        kw = 關鍵詞.strip()
        with get_conn() as conn:
            _ensure_keyword_tables(conn)
            cur = conn.execute(
                "DELETE FROM keyword_replies WHERE guild_id = ? AND keyword = ?",
                (interaction.guild.id, kw),
            )
            conn.commit()
        if cur.rowcount == 0:
            await interaction.response.send_message(
                f"<a:rivory_cross:1574809561204916264> 找不到關鍵詞 `{kw}`。",
                ephemeral=True,
            )
            return
        await interaction.response.send_message(
            f"<a:rivory_tick:1574809294598053929> 已刪除關鍵詞 **`{kw}`**。",
            ephemeral=True,
        )

    @app_commands.command(name="查看關鍵詞", description="查看本伺服器所有關鍵詞與觸發頻道設定")
    async def list_keywords(self, interaction: discord.Interaction):
        if not interaction.guild:
            return
        with get_conn() as conn:
            _ensure_keyword_tables(conn)
            rows = conn.execute(
                "SELECT keyword, reply FROM keyword_replies WHERE guild_id = ? ORDER BY id ASC",
                (interaction.guild.id,),
            ).fetchall()
            trigger_ids = _get_channel_id_list(conn, "keyword_trigger_channels", interaction.guild.id)
            ignored_ids = _get_channel_id_list(conn, "keyword_ignored_channels", interaction.guild.id)

        if not rows:
            await interaction.response.send_message("本伺服器目前沒有設定任何關鍵詞。", ephemeral=True)
            return

        lines = []
        for kw, rep in rows[:25]:
            choices = [p.strip() for p in rep.split(REPLY_SEP) if p.strip()]
            preview = " / ".join(choices)
            if len(preview) > 70:
                preview = preview[:67] + "..."
            lines.append(f"• **`{kw}`**（`{len(choices)}` 組）：{preview}")

        embed = discord.Embed(
            title=f"💬 {interaction.guild.name} · 關鍵詞列表",
            description="\n".join(lines),
            color=discord.Color.from_str(DEFAULT_EMBED_COLOR),
        )
        embed.add_field(
            name="可觸發頻道",
            value=_format_channel_mentions(interaction.guild, trigger_ids),
            inline=False,
        )
        embed.add_field(
            name="忽略頻道",
            value=_format_channel_mentions(interaction.guild, ignored_ids) if ignored_ids else "無",
            inline=False,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="忽略關鍵詞頻道", description="新增或移除不觸發關鍵詞自動回覆的頻道（管理員專用）")
    @app_commands.describe(頻道="要切換忽略狀態的文字頻道")
    @is_bot_admin()
    async def ignore_keyword_channel(self, interaction: discord.Interaction, 頻道: discord.TextChannel):
        if not interaction.guild:
            return
        with get_conn() as conn:
            _ensure_keyword_tables(conn)
            exists = conn.execute(
                "SELECT 1 FROM keyword_ignored_channels WHERE guild_id = ? AND channel_id = ?",
                (interaction.guild.id, 頻道.id),
            ).fetchone()
            if exists:
                conn.execute(
                    "DELETE FROM keyword_ignored_channels WHERE guild_id = ? AND channel_id = ?",
                    (interaction.guild.id, 頻道.id),
                )
                msg = f"<a:rivory_tick:1574809294598053929> 已將 {頻道.mention} 移出關鍵詞忽略頻道。"
            else:
                conn.execute(
                    "INSERT INTO keyword_ignored_channels (guild_id, channel_id) VALUES (?, ?)",
                    (interaction.guild.id, 頻道.id),
                )
                msg = f"<a:rivory_tick:1574809294598053929> 已將 {頻道.mention} 加入關鍵詞忽略頻道。"
            conn.commit()
        await interaction.response.send_message(msg, ephemeral=True)

    @app_commands.command(name="查詢關鍵詞觸發頻道", description="查詢目前設定為可觸發關鍵詞的頻道清單")
    async def query_keyword_trigger_channels(self, interaction: discord.Interaction):
        if not interaction.guild:
            return
        with get_conn() as conn:
            trigger_ids = _get_channel_id_list(conn, "keyword_trigger_channels", interaction.guild.id)
            ignored_ids = _get_channel_id_list(conn, "keyword_ignored_channels", interaction.guild.id)

        embed = discord.Embed(
            title=f"🔎 {interaction.guild.name} · 關鍵詞觸發頻道查詢",
            color=discord.Color.from_str(DEFAULT_EMBED_COLOR),
        )
        embed.add_field(
            name="可觸發頻道",
            value=_format_channel_mentions(interaction.guild, trigger_ids),
            inline=False,
        )
        embed.add_field(
            name="額外忽略頻道",
            value=_format_channel_mentions(interaction.guild, ignored_ids) if ignored_ids else "無",
            inline=False,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(
        name="關鍵詞可触发頻道",
        description="設定可觸發關鍵詞的頻道（支援下拉多選或直接輸入多個頻道）（管理員專用）",
    )
    @app_commands.describe(
        頻道清單="（可選）輸入多個 #頻道 或頻道 ID（留空並按送出可使用下拉多選選單）",
        清空全部="（可選）勾選以清除限制，讓所有頻道皆可觸發",
    )
    @is_bot_admin()
    async def set_keyword_trigger_channels(
        self,
        interaction: discord.Interaction,
        頻道清單: str = None,
        清空全部: bool = False,
    ):
        if not interaction.guild:
            return
        with get_conn() as conn:
            _ensure_keyword_tables(conn)
            current_ids = _get_channel_id_list(conn, "keyword_trigger_channels", interaction.guild.id)

            if 清空全部:
                _set_channel_id_list(conn, "keyword_trigger_channels", interaction.guild.id, [])
                conn.commit()
                await interaction.response.send_message(
                    "<a:rivory_tick:1574809294598053929> 已清除關鍵詞觸發頻道限制，目前全部文字頻道皆可觸發。",
                    ephemeral=True,
                )
                return

            if 頻道清單 and 頻道清單.strip():
                parsed_ids = _parse_multi_channels_input(頻道清單, interaction.guild)
                if not parsed_ids:
                    await interaction.response.send_message(
                        "<a:rivory_cross:1574809561204916264> 找不到任何有效頻道，請確認輸入的是本伺服器文字頻道。",
                        ephemeral=True,
                    )
                    return
                _set_channel_id_list(conn, "keyword_trigger_channels", interaction.guild.id, parsed_ids)
                conn.commit()
                await interaction.response.send_message(
                    "<a:rivory_tick:1574809294598053929> 已更新關鍵詞可觸發頻道：\n"
                    f"{_format_channel_mentions(interaction.guild, parsed_ids)}",
                    ephemeral=True,
                )
                return

        await interaction.response.send_message(
            "請從下方選單選擇可觸發關鍵詞的頻道（可多選；留空並提交表示全部頻道皆可觸發）：",
            view=KeywordTriggerChannelView(interaction.guild.id, current_ids),
            ephemeral=True,
        )

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if not message.guild or message.author.bot:
            return
        content = (message.content or "").strip()
        if not content:
            return
        if PURE_NUMBER_RE.match(content):
            return

        with get_conn() as conn:
            _ensure_keyword_tables(conn)
            ignored_ids = _get_channel_id_list(conn, "keyword_ignored_channels", message.guild.id)
            if message.channel.id in ignored_ids:
                return

            trigger_ids = _get_channel_id_list(conn, "keyword_trigger_channels", message.guild.id)
            if trigger_ids and message.channel.id not in trigger_ids:
                return

            rows = conn.execute(
                "SELECT keyword, reply FROM keyword_replies WHERE guild_id = ? ORDER BY id ASC",
                (message.guild.id,),
            ).fetchall()

        if not rows:
            return

        lower_content = content.lower()
        for kw, rep in rows:
            if not kw:
                continue
            if kw.lower() in lower_content:
                choices = [p.strip() for p in rep.split(REPLY_SEP) if p.strip()]
                if not choices:
                    continue
                chosen = random.choice(choices)
                try:
                    await message.channel.send(chosen)
                except (discord.Forbidden, discord.HTTPException):
                    pass
                break


async def setup(bot: commands.Bot):
    await bot.add_cog(KeywordCog(bot))

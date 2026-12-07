import json
import random
import discord
from discord import app_commands
from discord.ext import commands
from database import DEFAULT_EMBED_COLOR, get_conn, is_bot_admin, now_hk_str

TICK_EMOJI = "<a:rivory_tick:1574809294598053929>"
CROSS_EMOJI = "<a:rivory_cross:1574809561204916264>"


def normalize_text(text: str) -> str:
    return "".join(ch.lower() for ch in text.strip() if not ch.isspace())


def _ensure_chain_tables(conn):
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS number_chain_game (
            guild_id INTEGER PRIMARY KEY,
            channel_id INTEGER,
            current_number INTEGER DEFAULT 0,
            last_user_id INTEGER,
            enabled INTEGER DEFAULT 1
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS word_chain_game (
            guild_id INTEGER PRIMARY KEY,
            channel_id INTEGER,
            last_word TEXT,
            last_char TEXT,
            last_user_id INTEGER,
            used_words TEXT DEFAULT '[]',
            chain_count INTEGER DEFAULT 0,
            enabled INTEGER DEFAULT 1
        )
        """
    )


class UtilityCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        with get_conn() as conn:
            _ensure_chain_tables(conn)
            conn.commit()

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or not message.guild:
            return

        content = message.content.strip()
        if not content:
            return

        guild_id = message.guild.id
        channel_id = message.channel.id

        with get_conn() as conn:
            _ensure_chain_tables(conn)
            cursor = conn.cursor()

            # 1. 數數接龍
            num_row = cursor.execute(
                "SELECT channel_id, current_number, last_user_id, COALESCE(enabled, 1) FROM number_chain_game WHERE guild_id = ?",
                (guild_id,),
            ).fetchone()
            if num_row and num_row[3] and num_row[0] == channel_id:
                current_num, last_user_id = num_row[1] or 0, num_row[2]
                if content.isdigit():
                    num = int(content)
                    expected = current_num + 1
                    if last_user_id == message.author.id:
                        try:
                            await message.add_reaction(CROSS_EMOJI)
                        except discord.HTTPException:
                            pass
                        await message.reply(f"❌ 不能連續數數喔！目前輪到 **`{expected}`**。", delete_after=6)
                        return
                    if num != expected:
                        try:
                            await message.add_reaction(CROSS_EMOJI)
                        except discord.HTTPException:
                            pass
                        await message.reply(f"❌ 數字不對喔！下一個應該是 **`{expected}`**。", delete_after=6)
                        return
                    cursor.execute(
                        "UPDATE number_chain_game SET current_number = ?, last_user_id = ? WHERE guild_id = ?",
                        (num, message.author.id, guild_id),
                    )
                    conn.commit()
                    try:
                        await message.add_reaction(TICK_EMOJI)
                    except discord.HTTPException:
                        pass
                return

            # 2. 詞語接龍（支援重置後由任意成員輸入第一個詞語開局）
            word_row = cursor.execute(
                "SELECT channel_id, last_word, last_char, last_user_id, used_words, chain_count, COALESCE(enabled, 1) FROM word_chain_game WHERE guild_id = ?",
                (guild_id,),
            ).fetchone()
            if word_row and word_row[6] and word_row[0] == channel_id:
                _, last_word, last_char, last_user_id, used_words_json, chain_count, _ = word_row
                if len(content) < 2:
                    try:
                        await message.add_reaction(CROSS_EMOJI)
                    except discord.HTTPException:
                        pass
                    tip = f"接下 **`{last_char}`**" if last_char else "開始接龍"
                    await message.reply(f"❌ 請輸入至少兩個字的詞語{tip}。", delete_after=6)
                    return

                # 若為新開局（last_char 為空），直接接受此詞語作為首詞
                if not last_char:
                    used_words = [content]
                    cursor.execute(
                        """
                        UPDATE word_chain_game
                        SET last_word = ?, last_char = ?, last_user_id = ?, used_words = ?, chain_count = 1
                        WHERE guild_id = ?
                        """,
                        (
                            content,
                            content[-1],
                            message.author.id,
                            json.dumps(used_words, ensure_ascii=False),
                            guild_id,
                        ),
                    )
                    conn.commit()
                    try:
                        await message.add_reaction(TICK_EMOJI)
                    except discord.HTTPException:
                        pass
                    return

                if last_user_id == message.author.id:
                    try:
                        await message.add_reaction(CROSS_EMOJI)
                    except discord.HTTPException:
                        pass
                    await message.reply(f"❌ 不能連續接龍喔！請等其他成員接下 **`{last_char}`**。", delete_after=6)
                    return

                first_char_norm = normalize_text(content[0])
                required_char_norm = normalize_text(last_char)
                if first_char_norm != required_char_norm:
                    try:
                        await message.add_reaction(CROSS_EMOJI)
                    except discord.HTTPException:
                        pass
                    await message.reply(f"❌ 接龍字不符！必須以 **`{last_char}`** 開頭。", delete_after=6)
                    return

                used_words = json.loads(used_words_json) if used_words_json else []
                used_keys = {normalize_text(w) for w in used_words}
                word_key = normalize_text(content)
                if word_key in used_keys:
                    try:
                        await message.add_reaction(CROSS_EMOJI)
                    except discord.HTTPException:
                        pass
                    await message.reply(f"❌ **「{content}」** 已經接過啦，換一個詞語吧！", delete_after=6)
                    return

                used_words.append(content)
                cursor.execute(
                    """
                    UPDATE word_chain_game
                    SET last_word = ?, last_char = ?, last_user_id = ?, used_words = ?, chain_count = ?
                    WHERE guild_id = ?
                    """,
                    (
                        content,
                        content[-1],
                        message.author.id,
                        json.dumps(used_words, ensure_ascii=False),
                        (chain_count or 0) + 1,
                        guild_id,
                    ),
                )
                conn.commit()
                try:
                    await message.add_reaction(TICK_EMOJI)
                except discord.HTTPException:
                    pass
                return

    @app_commands.command(name="數數頻道", description="設定或關閉數數接龍頻道（由 1 開始、不可連續，管理員專用）")
    @app_commands.describe(
        頻道="要設為數數接龍的文字頻道",
        啟用="是否啟用此數數接龍頻道（選 False 可關閉）",
    )
    @is_bot_admin()
    async def counting_channel_cmd(self, interaction: discord.Interaction, 頻道: discord.TextChannel, 啟用: bool = True):
        if not interaction.guild:
            return
        with get_conn() as conn:
            _ensure_chain_tables(conn)
            if 啟用:
                conn.execute(
                    """
                    INSERT INTO number_chain_game (guild_id, channel_id, current_number, last_user_id, enabled)
                    VALUES (?, ?, 0, NULL, 1)
                    ON CONFLICT(guild_id) DO UPDATE SET
                        channel_id = excluded.channel_id,
                        current_number = 0,
                        last_user_id = NULL,
                        enabled = 1
                    """,
                    (interaction.guild.id, 頻道.id),
                )
            else:
                conn.execute(
                    "UPDATE number_chain_game SET enabled = 0 WHERE guild_id = ?",
                    (interaction.guild.id,),
                )
            conn.commit()
        status_txt = f"✅ 已啟用 {頻道.mention} 為數數接龍頻道（請由 `1` 開始）。" if 啟用 else f"✅ 已停用數數接龍頻道。"
        await interaction.response.send_message(status_txt, ephemeral=True)

    @app_commands.command(name="詞語頻道", description="設定或關閉詞語接龍頻道（管理員專用）")
    @app_commands.describe(
        頻道="要設為詞語接龍的文字頻道",
        啟用="是否啟用此詞語接龍頻道（選 False 可關閉）",
    )
    @is_bot_admin()
    async def word_chain_channel_cmd(self, interaction: discord.Interaction, 頻道: discord.TextChannel, 啟用: bool = True):
        if not interaction.guild:
            return
        with get_conn() as conn:
            _ensure_chain_tables(conn)
            if 啟用:
                conn.execute(
                    """
                    INSERT INTO word_chain_game (guild_id, channel_id, last_word, last_char, last_user_id, used_words, chain_count, enabled)
                    VALUES (?, ?, NULL, NULL, NULL, '[]', 0, 1)
                    ON CONFLICT(guild_id) DO UPDATE SET
                        channel_id = excluded.channel_id,
                        last_word = NULL,
                        last_char = NULL,
                        last_user_id = NULL,
                        used_words = '[]',
                        chain_count = 0,
                        enabled = 1
                    """,
                    (interaction.guild.id, 頻道.id),
                )
            else:
                conn.execute(
                    "UPDATE word_chain_game SET enabled = 0 WHERE guild_id = ?",
                    (interaction.guild.id,),
                )
            conn.commit()
        status_txt = f"✅ 已啟用 {頻道.mention} 為詞語接龍頻道（可直接輸入任意兩字以上詞語開始接龍）。" if 啟用 else f"✅ 已停用詞語接龍頻道。"
        await interaction.response.send_message(status_txt, ephemeral=True)

    @app_commands.command(name="重置詞語", description="清空目前詞語接龍進度並重新開始（管理員專用）")
    @is_bot_admin()
    async def reset_word_chain_cmd(self, interaction: discord.Interaction):
        if not interaction.guild:
            return
        with get_conn() as conn:
            _ensure_chain_tables(conn)
            conn.execute(
                """
                UPDATE word_chain_game
                SET last_word = NULL, last_char = NULL, last_user_id = NULL, used_words = '[]', chain_count = 0
                WHERE guild_id = ?
                """,
                (interaction.guild.id,),
            )
            conn.commit()
        await interaction.response.send_message(f"✅ 已清空目前詞語接龍進度，可自由輸入新詞語開始接龍。", ephemeral=True)

    @app_commands.command(name="抽籤", description="從多個選項中隨機抽出一個結果（以逗號或換行分隔）")
    @app_commands.describe(選項="多個選項，可用逗號、頓號或換行分隔")
    async def draw_lot(self, interaction: discord.Interaction, 選項: str):
        raw = 選項.replace("，", ",").replace("、", ",").replace("\n", ",")
        items = [p.strip() for p in raw.split(",") if p.strip()]
        if len(items) < 2:
            await interaction.response.send_message(
                f"❌ 請至少提供 2 個選項（以逗號或換行分隔）。",
                ephemeral=True,
            )
            return
        chosen = random.choice(items)
        embed = discord.Embed(
            title="🎲 抽籤結果",
            description=f"候選項目：`{', '.join(items)}`\n\n抽中：**`{chosen}`**",
            color=discord.Color.from_str(DEFAULT_EMBED_COLOR),
        )
        embed.set_footer(text=f"{now_hk_str()} (UTC+8)")
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="隨機數字", description="在指定範圍內產生一個隨機整數")
    @app_commands.describe(最小值="最小整數（預設 1）", 最大值="最大整數（預設 100）")
    async def random_number(
        self,
        interaction: discord.Interaction,
        最小值: int = 1,
        最大值: int = 100,
    ):
        if 最小值 > 最大值:
            最小值, 最大值 = 最大值, 最小值
        num = random.randint(最小值, 最大值)
        embed = discord.Embed(
            title="🔢 隨機數字",
            description=f"範圍：`{最小值}` ～ `{最大值}`\n結果：**`{num}`**",
            color=discord.Color.from_str(DEFAULT_EMBED_COLOR),
        )
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="伺服器資訊", description="查看目前伺服器的基本資訊")
    async def server_info(self, interaction: discord.Interaction):
        if not interaction.guild:
            return
        g = interaction.guild
        embed = discord.Embed(
            title=f"🏰 {g.name}",
            color=discord.Color.from_str(DEFAULT_EMBED_COLOR),
        )
        if g.icon:
            embed.set_thumbnail(url=g.icon.url)
        embed.add_field(name="伺服器 ID", value=f"`{g.id}`", inline=True)
        embed.add_field(name="建立時間", value=discord.utils.format_dt(g.created_at, style="D"), inline=True)
        embed.add_field(name="頻道數量", value=f"`{len(g.channels)}`", inline=True)
        embed.add_field(name="身分組數量", value=f"`{len(g.roles)}`", inline=True)
        embed.set_footer(text=f"{now_hk_str()} (UTC+8)")
        await interaction.response.send_message(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(UtilityCog(bot))

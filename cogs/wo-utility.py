import json
import logging
import random
import re
import discord
from discord import app_commands
from discord.ext import commands
from database import DEFAULT_EMBED_COLOR, get_conn, is_bot_admin, now_hk_str

log = logging.getLogger(__name__)

TICK_EMOJI = "<a:rivory_tick:1580161845518536824>"
CROSS_EMOJI = "<a:rivory_cross:1580161520191672433>"
WARN_EMOJI = "<a:warn:1580161540601151538>"
LETTER_EMOJI = "<:letter:1583351241398820885>"
ARROE_EMOJI = "<a:Double_headed_arrow:1580161597698084934>"
BIN_EMOJI = "<:Bin:1583354336715612181>"
CAKE_EMOJI = "<:Birthday_cake:1583361216204636262>"
POPPER_EMOJI = "<a:party_popper:1583363944679215125>"
MELODY_EMOJI = "<:Melody:1583370088243798139>"

# 開新局、/重置詞語 時從這裡抽一個開局字，由機器人在接龍頻道公告。
DEFAULT_START_CHARS = list("天地風雲星海夢光影花月心語星辰森川")

_t2s = None
_opencc_error = None
try:
    from opencc import OpenCC
    for _cfg in ("t2s", "t2s.json"):
        try:
            _t2s = OpenCC(_cfg).convert
            break
        except Exception as e:
            _opencc_error = e
            continue
except Exception as e:
    _t2s = None
    _opencc_error = e

# 開機時在終端機印一行，一眼看出繁簡轉換有沒有真的載入
if _t2s is not None:
    print("詞語接龍繁簡轉換：已使用 opencc")
else:
    print(f"詞語接龍繁簡轉換：opencc 沒有載入（{_opencc_error!r}），只能用內建對照表比對常見字。"
          "建議執行 pip3 install opencc-python-reimplemented")

# 內建繁簡雙向映射（作為 opencc 之外的保底轉換，確保「紙」<->「纸」等常見字互通）
_BUILTIN_TC_SC_PAIRS = [
    ("紙", "纸"), ("這", "这"), ("個", "个"), ("開", "开"), ("關", "关"),
    ("語", "语"), ("詞", "词"), ("龍", "龙"), ("國", "国"), ("學", "学"),
    ("會", "会"), ("說", "说"), ("話", "话"), ("電", "电"), ("車", "车"),
    ("馬", "马"), ("鳥", "鸟"), ("魚", "鱼"), ("風", "风"), ("雲", "云"),
    ("書", "书"), ("畫", "画"), ("門", "门"), ("間", "间"), ("時", "时"),
    ("點", "点"), ("東", "东"), ("西", "西"), ("南", "南"), ("北", "北"),
    ("發", "发"), ("見", "见"), ("聽", "听"), ("買", "买"), ("賣", "卖"),
    ("錢", "钱"), ("銀", "银"), ("鐵", "铁"), ("鋼", "钢"), ("頭", "头"),
    ("臉", "脸"), ("眼", "眼"), ("腳", "脚"), ("體", "体"), ("動", "动"),
    ("靜", "静"), ("樂", "乐"), ("愛", "爱"), ("歡", "欢"), ("氣", "气"),
    ("節", "节"), ("慶", "庆"), ("禮", "礼"), ("義", "义"), ("信", "信"),
    ("誠", "诚"), ("萬", "万"), ("億", "亿"), ("幾", "几"), ("雙", "双"),
    ("對", "对"), ("單", "单"), ("專", "专"), ("業", "业"), ("務", "务"),
    ("實", "实"), ("現", "现"), ("際", "际"), ("係", "系"), ("統", "统"),
    ("計", "计"), ("數", "数"), ("據", "据"), ("資", "资"), ("訊", "讯"),
    ("網", "网"), ("絡", "络"), ("頻", "频"), ("道", "道"), ("聲", "声"),
    ("機", "机"), ("器", "器"), ("軟", "软"), ("硬", "硬"), ("盤", "盘"),
    ("鍵", "键"), ("鼠", "鼠"), ("標", "标"), ("題", "题"), ("目", "目"),
    ("錄", "录"), ("頁", "页"), ("碼", "码"), ("號", "号"), ("稱", "称"),
    ("名", "名"), ("字", "字"), ("句", "句"), ("段", "段"), ("章", "章"),
    ("篇", "篇"), ("詩", "诗"), ("賦", "赋"), ("經", "经"), ("傳", "传"),
    ("史", "史"), ("記", "记"), ("檔", "档"), ("案", "案"), ("夾", "夹"),
    ("袋", "袋"), ("箱", "箱"), ("盒", "盒"), ("罐", "罐"), ("瓶", "瓶"),
    ("杯", "杯"), ("碗", "碗"), ("筷", "筷"), ("湯", "汤"), ("飯", "饭"),
    ("麵", "面"), ("餅", "饼"), ("糕", "糕"), ("糖", "糖"), ("鹽", "盐"),
    ("油", "油"), ("醬", "酱"), ("醋", "醋"), ("茶", "茶"), ("酒", "酒"),
    ("飲", "饮"), ("食", "食"), ("物", "物"), ("品", "品"), ("貨", "货"),
    ("購", "购"), ("選", "选"), ("擇", "择"), ("決", "决"), ("定", "定"),
    ("劃", "划"), ("籌", "筹"), ("備", "备"), ("準", "准"), ("完", "完"),
    ("成", "成"), ("結", "结"), ("束", "束"), ("始", "始"), ("進", "进"),
    ("行", "行"), ("退", "退"), ("出", "出"), ("入", "入"), ("來", "来"),
    ("去", "去"), ("回", "回"), ("歸", "归"), ("轉", "转"), ("變", "变"),
    ("換", "换"), ("改", "改"), ("修", "修"), ("補", "补"), ("增", "增"),
    ("減", "减"), ("刪", "删"), ("除", "除"), ("查", "查"), ("找", "找"),
    ("尋", "寻"), ("問", "问"), ("答", "答"), ("覆", "覆"), ("認", "认"),
    ("識", "识"), ("知", "知"), ("懂", "懂"), ("憶", "忆"), ("忘", "忘"),
    ("想", "想"), ("念", "念"), ("思", "思"), ("考", "考"), ("慮", "虑"),
    ("巾", "巾"), ("份", "份"), ("紙", "纸"), ("花", "花"), ("草", "草"),
    ("樹", "树"), ("木", "木"), ("林", "林"), ("森", "森"), ("海", "海"),
    ("洋", "洋"), ("河", "河"), ("江", "江"), ("湖", "湖"), ("山", "山"),
    ("石", "石"), ("火", "火"), ("水", "水"), ("土", "土"), ("金", "金"),
    ("日", "日"), ("月", "月"), ("星", "星"), ("天", "天"), ("地", "地"),
    ("人", "人"), ("子", "子"), ("女", "女"), ("心", "心"), ("手", "手"),
    ("足", "足"), ("口", "口"), ("目", "目"), ("耳", "耳"),
]

_FALLBACK_MAP = {}
for _tc, _sc in _BUILTIN_TC_SC_PAIRS:
    _FALLBACK_MAP[_tc] = _sc
    _FALLBACK_MAP[_sc] = _sc


def _apply_fallback_sc(s: str) -> str:
    return "".join(_FALLBACK_MAP.get(ch, ch) for ch in s)


def to_simplified(text: str) -> str:
    res = text
    if _t2s is not None:
        try:
            res = _t2s(res)
        except Exception:
            pass
    return _apply_fallback_sc(res)


def normalize_text(text: str) -> str:
    return "".join(ch.lower() for ch in text.strip() if not ch.isspace())


def chain_key(text: str) -> str:
    """接龍比對用：去空白、轉小寫，再統一轉成簡體，讓「紙」和「纸」算同一個字。"""
    return to_simplified(normalize_text(text))


def first_char_of(text: str) -> str:
    """取第一個有效字元（略過開頭標點／符號）。"""
    text = text.strip()
    for ch in text:
        if ch.isalnum():
            return ch
    return text[0]


def last_char_of(text: str) -> str:
    """取最後一個有效字元（略過結尾標點／符號，例如「蘋果！」→「果」）。"""
    text = text.strip()
    for ch in reversed(text):
        if ch.isalnum():
            return ch
    return text[-1]


_CHAIN_NOISE = (
    re.compile(r"<a?:\w+:\d+>"),        # 自訂表情
    re.compile(r"<[@#][!&]?\d+>"),       # 提及
    re.compile(r"https?://\S+"),         # 網址
)


def chain_text(text: str) -> str:
    """接龍判斷用的內容：拿掉自訂表情、提及、網址（不然 <:x:123> 會被當成以「3」結尾）。"""
    for pat in _CHAIN_NOISE:
        text = pat.sub(" ", text)
    return text.strip()


def chain_char_count(text: str) -> int:
    return sum(1 for ch in text if ch.isalnum())


async def safe_reply(message: discord.Message, text: str, **kwargs):
    try:
        await message.reply(text, **kwargs)
    except discord.HTTPException:
        pass


async def safe_react(message: discord.Message, emoji: str):
    try:
        await message.add_reaction(emoji)
    except discord.HTTPException:
        pass


def _ensure_chain_tables(conn):
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS number_chain_game (
            guild_id INTEGER PRIMARY KEY,
            channel_id INTEGER,
            current_number INTEGER DEFAULT 0,
            last_user_id INTEGER,
            enabled INTEGER DEFAULT 1,
            last_message_id INTEGER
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
            enabled INTEGER DEFAULT 1,
            last_message_id INTEGER
        )
        """
    )
    for table in ("number_chain_game", "word_chain_game"):
        cols = [c[1] for c in conn.execute(f"PRAGMA table_info({table})").fetchall()]
        if cols and "last_message_id" not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN last_message_id INTEGER")


class UtilityCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_load(self):
        with get_conn() as conn:
            _ensure_chain_tables(conn)
            conn.commit()

    async def _announce(self, channel_id: int, text: str) -> bool:
        """在頻道裡發一則公告；回傳有沒有送出去。"""
        channel = self.bot.get_channel(channel_id) if self.bot else None
        if channel is None:
            return False
        try:
            await channel.send(text, allowed_mentions=discord.AllowedMentions.none())
            return True
        except discord.HTTPException:
            return False

    async def _announce_or_tell(self, interaction: discord.Interaction, channel_id: int, text: str):
        """在接龍頻道公告開局字；機器人在那裡發不了言，就私下告訴下指令的管理員。"""
        if await self._announce(channel_id, text):
            return
        try:
            await interaction.followup.send(
                f"{WARN_EMOJI} 機器人沒辦法在 <#{channel_id}> 發言，請自己告訴大家：{text}", ephemeral=True)
        except discord.HTTPException:
            pass

    @commands.Cog.listener()
    async def on_raw_message_delete(self, payload: discord.RawMessageDeleteEvent):
        """有人刪掉剛被接受的那一則，接龍照算，由機器人說清楚下一個是什麼。"""
        if not payload.guild_id:
            return
        with get_conn() as conn:
            _ensure_chain_tables(conn)
            num = conn.execute(
                "SELECT current_number FROM number_chain_game WHERE guild_id = ? AND channel_id = ? AND last_message_id = ? AND COALESCE(enabled, 1) = 1",
                (payload.guild_id, payload.channel_id, payload.message_id),
            ).fetchone()
            word = conn.execute(
                "SELECT last_word, last_char FROM word_chain_game WHERE guild_id = ? AND channel_id = ? AND last_message_id = ? AND COALESCE(enabled, 1) = 1",
                (payload.guild_id, payload.channel_id, payload.message_id),
            ).fetchone()
            if num:
                conn.execute("UPDATE number_chain_game SET last_message_id = NULL WHERE guild_id = ?", (payload.guild_id,))
            if word:
                conn.execute("UPDATE word_chain_game SET last_message_id = NULL WHERE guild_id = ?", (payload.guild_id,))
            conn.commit()
        if num:
            await self._announce(payload.channel_id, f"{WARN_EMOJI} 剛剛接上的 **`{num[0]}`** 被刪掉了，接龍照算：下一個是 **`{num[0] + 1}`**。")
        if word:
            await self._announce(payload.channel_id, f"{WARN_EMOJI} 剛剛接上的「{word[0]}」被刪掉了，接龍照算：請接 **`{word[1]}`**。")

    @commands.Cog.listener()
    async def on_raw_message_edit(self, payload: discord.RawMessageUpdateEvent):
        """有人把剛被接受的那一則改掉，接龍照原本的內容算，由機器人說清楚。"""
        if not payload.guild_id or "content" not in (payload.data or {}):
            return
        new_content = (payload.data.get("content") or "").strip()
        with get_conn() as conn:
            _ensure_chain_tables(conn)
            num = conn.execute(
                "SELECT current_number FROM number_chain_game WHERE guild_id = ? AND channel_id = ? AND last_message_id = ? AND COALESCE(enabled, 1) = 1",
                (payload.guild_id, payload.channel_id, payload.message_id),
            ).fetchone()
            word = conn.execute(
                "SELECT last_word, last_char FROM word_chain_game WHERE guild_id = ? AND channel_id = ? AND last_message_id = ? AND COALESCE(enabled, 1) = 1",
                (payload.guild_id, payload.channel_id, payload.message_id),
            ).fetchone()
            num = num if num and new_content != str(num[0]) else None
            word = word if word and new_content != (word[0] or "").strip() else None
            if num:
                conn.execute("UPDATE number_chain_game SET last_message_id = NULL WHERE guild_id = ?", (payload.guild_id,))
            if word:
                conn.execute("UPDATE word_chain_game SET last_message_id = NULL WHERE guild_id = ?", (payload.guild_id,))
            conn.commit()
        if num:
            await self._announce(payload.channel_id, f"{WARN_EMOJI} 剛剛接上的 **`{num[0]}`** 被改掉了，接龍照原本的算：下一個是 **`{num[0] + 1}`**。")
        if word:
            await self._announce(payload.channel_id, f"{WARN_EMOJI} 剛剛接上的「{word[0]}」被改掉了，接龍照原本的算：請接 **`{word[1]}`**。")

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

            word_row = cursor.execute(
                "SELECT channel_id, last_word, last_char, last_user_id, used_words, chain_count, COALESCE(enabled, 1) FROM word_chain_game WHERE guild_id = ?",
                (guild_id,),
            ).fetchone()
            word_here = bool(word_row and word_row[6] and word_row[0] == channel_id)

            # 1. 數數接龍
            num_row = cursor.execute(
                "SELECT channel_id, current_number, last_user_id, COALESCE(enabled, 1) FROM number_chain_game WHERE guild_id = ?",
                (guild_id,),
            ).fetchone()
            if num_row and num_row[3] and num_row[0] == channel_id:
                current_num, last_user_id = num_row[1] or 0, num_row[2]
                if content.isdecimal():
                    num = int(content)
                    expected = current_num + 1
                    if last_user_id == message.author.id:
                        await safe_reply(message, f"{CROSS_EMOJI} 不能連續數數喔！目前輪到 **`{expected}`**。", delete_after=6)
                        await safe_react(message, CROSS_EMOJI)
                        return
                    if num != expected:
                        await safe_reply(message, f"{CROSS_EMOJI} 數字不對喔！下一個應該是 **`{expected}`**。", delete_after=6)
                        await safe_react(message, CROSS_EMOJI)
                        return
                    cursor.execute(
                        "UPDATE number_chain_game SET current_number = ?, last_user_id = ?, last_message_id = ? WHERE guild_id = ?",
                        (num, message.author.id, message.id, guild_id),
                    )
                    conn.commit()
                    await safe_react(message, TICK_EMOJI)
                    return
                if not word_here:
                    return

            # 2. 詞語接龍（支援簡繁互换與開局字）
            if word_here:
                _, last_word, last_char, last_user_id, used_words_json, chain_count, _ = word_row
                clean = chain_text(content)
                if chain_char_count(clean) < 2:
                    tip = f"接下 **`{last_char}`**" if last_char else "開始接龍"
                    await safe_reply(message, f"{CROSS_EMOJI} 請輸入至少兩個字的詞語{tip}（只有表情或符號不算）。", delete_after=6)
                    await safe_react(message, CROSS_EMOJI)
                    return

                # 沒有開局字（舊資料）：直接接受此詞語作為首詞
                if not last_char:
                    used_words = [content]
                    cursor.execute(
                        """
                        UPDATE word_chain_game
                        SET last_word = ?, last_char = ?, last_user_id = ?, used_words = ?, chain_count = 1, last_message_id = ?
                        WHERE guild_id = ?
                        """,
                        (
                            content,
                            last_char_of(clean),
                            message.author.id,
                            json.dumps(used_words, ensure_ascii=False),
                            message.id,
                            guild_id,
                        ),
                    )
                    conn.commit()
                    await safe_react(message, TICK_EMOJI)
                    return

                if last_user_id == message.author.id:
                    await safe_reply(message, f"{CROSS_EMOJI} 不能連續接龍喔！請等其他成員接下 **`{last_char}`**。", delete_after=6)
                    await safe_react(message, CROSS_EMOJI)
                    return

                _f_raw = first_char_of(clean)
                _r_raw = last_char
                first_char_norm = chain_key(_f_raw)
                required_char_norm = chain_key(_r_raw)
                if first_char_norm != required_char_norm:
                    log.info(
                        "[接龍除錯] guild=%s ch=%s content=%r f_raw=%r(%s) r_raw=%r(%s) t2s=%s",
                        guild_id, channel_id, content, _f_raw, repr(first_char_norm),
                        _r_raw, repr(required_char_norm), _t2s is not None,
                    )
                    await safe_reply(message, f"{CROSS_EMOJI} 接龍字不符！必須以 **`{last_char}`** 開頭。", delete_after=6)
                    await safe_react(message, CROSS_EMOJI)
                    return

                used_words = json.loads(used_words_json) if used_words_json else []
                used_keys = {chain_key(w) for w in used_words}
                word_key = chain_key(content)
                if word_key in used_keys:
                    await safe_reply(message, f"{CROSS_EMOJI} **「{content}」** 已經接過啦，換一個詞語吧！", delete_after=6)
                    await safe_react(message, CROSS_EMOJI)
                    return

                used_words.append(content)
                cursor.execute(
                    """
                    UPDATE word_chain_game
                    SET last_word = ?, last_char = ?, last_user_id = ?, used_words = ?, chain_count = ?, last_message_id = ?
                    WHERE guild_id = ?
                    """,
                    (
                        content,
                        last_char_of(clean),
                        message.author.id,
                        json.dumps(used_words, ensure_ascii=False),
                        (chain_count or 0) + 1,
                        message.id,
                        guild_id,
                    ),
                )
                conn.commit()
                await safe_react(message, TICK_EMOJI)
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
                clash = conn.execute(
                    "SELECT 1 FROM word_chain_game WHERE guild_id = ? AND channel_id = ? AND COALESCE(enabled, 1) = 1",
                    (interaction.guild.id, 頻道.id),
                ).fetchone()
                if clash:
                    await interaction.response.send_message(
                        f"{CROSS_EMOJI} {頻道.mention} 已經是詞語接龍頻道了，兩個遊戲請放在不同頻道。", ephemeral=True)
                    return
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
        status_txt = f"{TICK_EMOJI} 已啟用 {頻道.mention} 為數數接龍頻道（請由 `1` 開始）。" if 啟用 else f"{TICK_EMOJI} 已停用數數接龍頻道。"
        await interaction.response.send_message(status_txt, ephemeral=True)

    @app_commands.command(name="詞語頻道", description="設定或關閉詞語接龍頻道（管理員專用）")
    @app_commands.describe(
        頻道="要設為詞語接龍的文字頻道",
        啟用="是否啟用此詞語接龍頻道（選 False 可關閉，進度會保留）",
    )
    @is_bot_admin()
    async def word_chain_channel_cmd(self, interaction: discord.Interaction, 頻道: discord.TextChannel, 啟用: bool = True):
        if not interaction.guild:
            return
        if not 啟用:
            with get_conn() as conn:
                _ensure_chain_tables(conn)
                conn.execute(
                    "UPDATE word_chain_game SET enabled = 0 WHERE guild_id = ?",
                    (interaction.guild.id,),
                )
                conn.commit()
            await interaction.response.send_message(
                f"{TICK_EMOJI} 已停用詞語接龍頻道（進度保留，之後對同一個頻道重新啟用會接回來）。", ephemeral=True)
            return

        with get_conn() as conn:
            _ensure_chain_tables(conn)
            clash = conn.execute(
                "SELECT 1 FROM number_chain_game WHERE guild_id = ? AND channel_id = ? AND COALESCE(enabled, 1) = 1",
                (interaction.guild.id, 頻道.id),
            ).fetchone()
            if clash:
                await interaction.response.send_message(
                    f"{CROSS_EMOJI} {頻道.mention} 已經是數數接龍頻道了，兩個遊戲請放在不同頻道。", ephemeral=True)
                return
            row = conn.execute(
                "SELECT channel_id, last_char, chain_count, COALESCE(enabled, 1) FROM word_chain_game WHERE guild_id = ?",
                (interaction.guild.id,),
            ).fetchone()
            if row and row[0] == 頻道.id and row[1]:
                was_enabled = bool(row[3])
                next_char, count = row[1], row[2] or 0
                conn.execute("UPDATE word_chain_game SET enabled = 1 WHERE guild_id = ?", (interaction.guild.id,))
            else:
                was_enabled = False
                next_char, count = random.choice(DEFAULT_START_CHARS), 0
                conn.execute(
                    """
                    INSERT INTO word_chain_game (guild_id, channel_id, last_word, last_char, last_user_id, used_words, chain_count, enabled, last_message_id)
                    VALUES (?, ?, NULL, ?, NULL, '[]', 0, 1, NULL)
                    ON CONFLICT(guild_id) DO UPDATE SET
                        channel_id = excluded.channel_id,
                        last_word = NULL,
                        last_char = excluded.last_char,
                        last_user_id = NULL,
                        used_words = '[]',
                        chain_count = 0,
                        enabled = 1,
                        last_message_id = NULL
                    """,
                    (interaction.guild.id, 頻道.id, next_char),
                )
            conn.commit()

        if was_enabled:
            await interaction.response.send_message(
                f"{TICK_EMOJI} {頻道.mention} 的詞語接龍本來就在進行中（已接 {count} 個，下一個接 **`{next_char}`**），進度沒有動。要重開一局請用 `/重置詞語`。",
                ephemeral=True)
            return
        if count:
            await interaction.response.send_message(
                f"{TICK_EMOJI} 已重新啟用 {頻道.mention} 的詞語接龍，接回原本進度：已接 {count} 個，下一個接 **`{next_char}`**。要重開一局請用 `/重置詞語`。",
                ephemeral=True)
            public = f"🔤 詞語接龍重新開放，接著上次的進度：請接 **`{next_char}`**。"
        else:
            await interaction.response.send_message(
                f"{TICK_EMOJI} 已啟用 {頻道.mention} 為詞語接龍頻道，開局字是 **`{next_char}`**。", ephemeral=True)
            public = f"🔤 詞語接龍開始！開局字是 **`{next_char}`**，請接一個以它開頭、兩個字以上的詞語（繁簡皆可）。"
        await self._announce_or_tell(interaction, 頻道.id, public)

    @app_commands.command(name="重置詞語", description="清空目前詞語接龍進度並重新抽開局字（管理員專用）")
    @is_bot_admin()
    async def reset_word_chain_cmd(self, interaction: discord.Interaction):
        if not interaction.guild:
            return
        with get_conn() as conn:
            _ensure_chain_tables(conn)
            row = conn.execute(
                "SELECT channel_id, COALESCE(enabled, 1) FROM word_chain_game WHERE guild_id = ?",
                (interaction.guild.id,),
            ).fetchone()
            if not row:
                await interaction.response.send_message(
                    f"{CROSS_EMOJI} 還沒有設定詞語接龍頻道，請先用 `/詞語頻道`。", ephemeral=True)
                return
            start_char = random.choice(DEFAULT_START_CHARS)
            conn.execute(
                """
                UPDATE word_chain_game
                SET last_word = NULL, last_char = ?, last_user_id = NULL, used_words = '[]', chain_count = 0, last_message_id = NULL
                WHERE guild_id = ?
                """,
                (start_char, interaction.guild.id),
            )
            conn.commit()
        if not row[1]:
            await interaction.response.send_message(
                f"{TICK_EMOJI} 已清空詞語接龍進度，新的開局字是 **`{start_char}`**（接龍目前停用中，重新啟用時會公告）。",
                ephemeral=True)
            return
        await interaction.response.send_message(
            f"{TICK_EMOJI} 已清空詞語接龍進度，新的開局字是 **`{start_char}`**。", ephemeral=True)
        await self._announce_or_tell(
            interaction, row[0],
            f"詞語接龍重新開局！開局字是 **`{start_char}`**，請接一個以它開頭、兩個字以上的詞語（繁簡皆可）。")

    @app_commands.command(name="抽籤", description="從多個選項中隨機抽出一個結果（以逗號或換行分隔）")
    @app_commands.describe(選項="多個選項，可用逗號、頓號或換行分隔")
    async def draw_lot(self, interaction: discord.Interaction, 選項: str):
        raw = 選項.replace("，", ",").replace("、", ",").replace("\n", ",")
        items = [p.strip() for p in raw.split(",") if p.strip()]
        if len(items) < 2:
            await interaction.response.send_message(
                f"{CROSS_EMOJI}請至少提供 2 個選項（以逗號或換行分隔）。",
                ephemeral=True,
            )
            return
        chosen = random.choice(items)
        embed = discord.Embed(
            title="抽籤結果",
            description=f"候選項目：`{', '.join(items)}`\n\n抽中：**`{chosen}`**",
            color=discord.Color.from_str(DEFAULT_EMBED_COLOR),
        )
        embed.set_footer(text=f"{now_hk_str()} (UTC+8)")
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="隨機數", description="在指定數字範圍內抽取隨機號碼")
    @app_commands.describe(
        最小值="起始數字（預設 1）",
        最大值="結束數字（預設 100）",
        數量="抽取數量（1 至 50，預設 1）",
        不重複="是否不重複抽取（預設 True）",
    )
    async def random_number_cmd(
        self,
        interaction: discord.Interaction,
        最小值: int = 1,
        最大值: int = 100,
        數量: app_commands.Range[int, 1, 50] = 1,
        不重複: bool = True,
    ):
        if 最小值 > 最大值:
            最小值, 最大值 = 最大值, 最小值
        pool_size = 最大值 - 最小值 + 1
        if 不重複 and 數量 > pool_size:
            await interaction.response.send_message(
                f"{CROSS_EMOJI} 範圍 `{最小值}～{最大值}` 只有 `{pool_size}` 個數字，無法抽出 `{數量}` 個不重複號碼。",
                ephemeral=True,
            )
            return
        if 不重複:
            picks = random.sample(range(最小值, 最大值 + 1), 數量)
        else:
            picks = [random.randint(最小值, 最大值) for _ in range(數量)]
        picks_str = "、".join(f"`{n}`" for n in picks)
        await interaction.response.send_message(
            f"範圍 **`{最小值} ～ {最大值}`** 抽獎結果：{picks_str}"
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

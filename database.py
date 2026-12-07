import datetime
import os
import sqlite3
from zoneinfo import ZoneInfo
import discord
from discord import app_commands

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "bot_panels.db")
DEFAULT_EMBED_COLOR = "#d5eeff"
HK_TZ = ZoneInfo("Asia/Hong_Kong")


def get_conn() -> sqlite3.Connection:
    return sqlite3.connect(DB_PATH)


def now_hk_str(fmt: str = "%Y-%m-%d %H:%M") -> str:
    return datetime.datetime.now(HK_TZ).strftime(fmt)


def parse_hex_color(hex_str: str) -> discord.Color:
    if not hex_str:
        return discord.Color.from_str(DEFAULT_EMBED_COLOR)
    clean = hex_str.strip().lstrip("#")
    if len(clean) == 6 and all(c in "0123456789abcdefABCDEF" for c in clean):
        try:
            return discord.Color.from_str(f"#{clean}")
        except ValueError:
            pass
    return discord.Color.from_str(DEFAULT_EMBED_COLOR)


def init_db():
    with get_conn() as conn:
        cursor = conn.cursor()

        cursor.execute("PRAGMA table_info(panels)")
        columns = [col[1] for col in cursor.fetchall()]
        if columns and "panel_name" not in columns:
            cursor.execute("DROP TABLE IF EXISTS panels")

        # 數數接龍資料表（統一使用 number_chain_game）
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS number_chain_game (
                guild_id INTEGER PRIMARY KEY,
                channel_id INTEGER,
                current_number INTEGER DEFAULT 0,
                last_user_id INTEGER,
                enabled INTEGER DEFAULT 1
            )
        """)
        num_cols = [c[1] for c in cursor.execute("PRAGMA table_info(number_chain_game)").fetchall()]
        if num_cols and "enabled" not in num_cols:
            cursor.execute("ALTER TABLE number_chain_game ADD COLUMN enabled INTEGER DEFAULT 1")

        # 詞語接龍資料表
        cursor.execute("""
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
        """)
        wc_cols = [c[1] for c in cursor.execute("PRAGMA table_info(word_chain_game)").fetchall()]
        if wc_cols and "enabled" not in wc_cols:
            cursor.execute("ALTER TABLE word_chain_game ADD COLUMN enabled INTEGER DEFAULT 1")

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS panels (
                user_id INTEGER,
                panel_name TEXT,
                title TEXT,
                description TEXT,
                placeholder TEXT,
                options TEXT,
                color TEXT DEFAULT '#d5eeff',
                PRIMARY KEY (user_id, panel_name)
            )
        """)

        cursor.execute("PRAGMA table_info(panels)")
        panel_columns = [col[1] for col in cursor.fetchall()]
        if panel_columns and "color" not in panel_columns:
            cursor.execute("ALTER TABLE panels ADD COLUMN color TEXT DEFAULT '#d5eeff'")

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS reaction_roles (
                message_id TEXT,
                emoji TEXT,
                role_id INTEGER,
                PRIMARY KEY (message_id, emoji)
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS cooperations (
                user_id TEXT PRIMARY KEY,
                status TEXT,
                summary TEXT,
                operator TEXT,
                updated_at TEXT
            )
        """)

        cursor.execute("PRAGMA table_info(cooperations)")
        coop_columns = [col[1] for col in cursor.fetchall()]
        if coop_columns and "status" not in coop_columns:
            cursor.execute("ALTER TABLE cooperations ADD COLUMN status TEXT")

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS birthdays (
                user_id INTEGER,
                guild_id INTEGER,
                birth_date TEXT,
                PRIMARY KEY (user_id, guild_id)
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS birthday_settings (
                guild_id INTEGER PRIMARY KEY,
                channel_id INTEGER,
                custom_message TEXT
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS birthday_roles (
                guild_id INTEGER PRIMARY KEY,
                role_id INTEGER
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS keyword_responses (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER,
                keyword TEXT,
                match_mode TEXT,
                response TEXT,
                UNIQUE(guild_id, keyword)
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS bot_admins (
                guild_id INTEGER,
                target_type TEXT,
                target_id INTEGER,
                PRIMARY KEY (guild_id, target_type, target_id)
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS punishment_settings (
                guild_id INTEGER PRIMARY KEY,
                channel_id INTEGER
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS punishments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER,
                record_code TEXT,
                user_id TEXT,
                user_name TEXT,
                punish_type TEXT,
                reason TEXT,
                punished_at TEXT,
                operator_id INTEGER,
                operator_name TEXT,
                UNIQUE(guild_id, record_code)
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS anon_settings (
                guild_id INTEGER PRIMARY KEY,
                public_channel_id INTEGER,
                log_channel_id INTEGER
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS anon_bans (
                guild_id INTEGER,
                user_id INTEGER,
                banned_by INTEGER,
                banned_at TEXT,
                PRIMARY KEY (guild_id, user_id)
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS anon_logs (
                log_message_id INTEGER PRIMARY KEY,
                guild_id INTEGER,
                sender_id INTEGER,
                sender_tag TEXT,
                public_channel_id INTEGER,
                public_message_id INTEGER,
                content TEXT,
                created_at TEXT
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS antiraid_settings (
                guild_id INTEGER PRIMARY KEY,
                trap_channel_id INTEGER,
                log_channel_id INTEGER
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS checkin_tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER,
                result_channel_id INTEGER,
                target_guild_id INTEGER,
                target_channel_id INTEGER,
                target_message_id INTEGER,
                message_url TEXT,
                deadline_ts INTEGER,
                deadline_str TEXT,
                target_emoji TEXT,
                creator_id INTEGER
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS role_keep_settings (
                guild_id INTEGER PRIMARY KEY,
                enabled INTEGER DEFAULT 1,
                log_channel_id INTEGER
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS saved_member_roles (
                guild_id INTEGER,
                user_id INTEGER,
                user_name TEXT,
                role_ids TEXT,
                left_at TEXT,
                PRIMARY KEY (guild_id, user_id)
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS server_log_settings (
                guild_id INTEGER PRIMARY KEY,
                enabled INTEGER DEFAULT 1,
                default_channel_id INTEGER,
                member_channel_id INTEGER,
                server_channel_id INTEGER,
                voice_channel_id INTEGER,
                message_channel_id INTEGER,
                join_leave_channel_id INTEGER,
                ignored_channels TEXT DEFAULT '[]'
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS member_counter_settings (
                guild_id INTEGER NOT NULL,
                stat_type TEXT NOT NULL DEFAULT 'all',
                channel_id INTEGER NOT NULL,
                name_template TEXT NOT NULL,
                enabled INTEGER DEFAULT 1,
                PRIMARY KEY (guild_id, stat_type)
            )
        """)
        conn.commit()


def has_bot_admin_permission(interaction: discord.Interaction) -> bool:
    if not interaction.guild or not isinstance(interaction.user, discord.Member):
        return False
    if interaction.user.guild_permissions.administrator:
        return True

    user_id = interaction.user.id
    role_ids = [role.id for role in interaction.user.roles]

    with get_conn() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT 1 FROM bot_admins WHERE guild_id = ? AND target_type = 'user' AND target_id = ?",
            (interaction.guild.id, user_id)
        )
        if cursor.fetchone():
            return True

        if role_ids:
            placeholders = ",".join("?" for _ in role_ids)
            cursor.execute(
                f"SELECT 1 FROM bot_admins WHERE guild_id = ? AND target_type = 'role' AND target_id IN ({placeholders})",
                [interaction.guild.id, *role_ids]
            )
            if cursor.fetchone():
                return True

    return False


def is_bot_admin():
    async def predicate(interaction: discord.Interaction) -> bool:
        if has_bot_admin_permission(interaction):
            return True
        raise app_commands.CheckFailure("你沒有權限使用這個指令（需要管理員或團內管理員權限）。")
    return app_commands.check(predicate)

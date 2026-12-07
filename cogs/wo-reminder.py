import asyncio
import datetime
import discord
from discord import app_commands
from discord.ext import commands
from database import DEFAULT_EMBED_COLOR, HK_TZ, get_conn, now_hk_str


def _ensure_reminder_table(conn):
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS reminders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER,
            channel_id INTEGER,
            user_id INTEGER,
            message TEXT,
            remind_at_epoch INTEGER,
            remind_at_str TEXT,
            sent INTEGER DEFAULT 0
        )
        """
    )


class ReminderCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        with get_conn() as conn:
            _ensure_reminder_table(conn)
            conn.commit()
        self.reminder_task = self.bot.loop.create_task(self._reminder_loop())

    def cog_unload(self):
        if getattr(self, "reminder_task", None) and not self.reminder_task.done():
            self.reminder_task.cancel()

    async def _reminder_loop(self):
        await self.bot.wait_until_ready()
        while not self.bot.is_closed():
            try:
                now_epoch = int(datetime.datetime.now(HK_TZ).timestamp())
                with get_conn() as conn:
                    _ensure_reminder_table(conn)
                    due = conn.execute(
                        """
                        SELECT id, guild_id, channel_id, user_id, message
                        FROM reminders WHERE sent = 0 AND remind_at_epoch <= ?
                        """,
                        (now_epoch,),
                    ).fetchall()
                    for rid, gid, cid, uid, msg in due:
                        guild = self.bot.get_guild(gid) if gid else None
                        ch = guild.get_channel(cid) if guild and cid else None
                        embed = discord.Embed(
                            title="⏰ 提醒時間到！",
                            description=msg,
                            color=discord.Color.from_str(DEFAULT_EMBED_COLOR),
                        )
                        embed.set_footer(text=f"{now_hk_str()} (UTC+8)")
                        delivered = False
                        if isinstance(ch, discord.TextChannel):
                            try:
                                await ch.send(content=f"<@{uid}>", embed=embed)
                                delivered = True
                            except Exception:
                                pass
                        if not delivered:
                            try:
                                u = await self.bot.fetch_user(uid)
                                await u.send(embed=embed)
                                delivered = True
                            except Exception:
                                pass
                        if delivered:
                            conn.execute("UPDATE reminders SET sent = 1 WHERE id = ?", (rid,))
                    if due:
                        conn.commit()
            except asyncio.CancelledError:
                break
            except Exception:
                pass
            await asyncio.sleep(15)

    @app_commands.command(name="新增提醒", description="設定指定分鐘數後的提醒通知")
    @app_commands.describe(分鐘="幾分鐘後提醒（1 至 43200）", 內容="提醒事項內容")
    async def add_reminder(
        self,
        interaction: discord.Interaction,
        分鐘: app_commands.Range[int, 1, 43200],
        內容: str,
    ):
        now_hk = datetime.datetime.now(HK_TZ)
        target_dt = now_hk + datetime.timedelta(minutes=int(分鐘))
        epoch_ts = int(target_dt.timestamp())
        dt_str = target_dt.strftime("%Y-%m-%d %H:%M")

        with get_conn() as conn:
            _ensure_reminder_table(conn)
            cur = conn.execute(
                """
                INSERT INTO reminders (guild_id, channel_id, user_id, message, remind_at_epoch, remind_at_str, sent)
                VALUES (?, ?, ?, ?, ?, ?, 0)
                """,
                (
                    interaction.guild.id if interaction.guild else None,
                    interaction.channel.id if interaction.channel else None,
                    interaction.user.id,
                    內容.strip(),
                    epoch_ts,
                    dt_str,
                ),
            )
            rid = cur.lastrowid
            conn.commit()

        await interaction.response.send_message(
            f"<a:rivory_tick:1574809294598053929> 已設定提醒 `#{rid}`，將於 **`{dt_str}` (UTC+8)** 提醒你：{內容.strip()}",
            ephemeral=True,
        )

    @app_commands.command(name="查看提醒", description="查看你目前尚未發送的提醒清單")
    async def list_reminders(self, interaction: discord.Interaction):
        with get_conn() as conn:
            _ensure_reminder_table(conn)
            rows = conn.execute(
                """
                SELECT id, message, remind_at_str FROM reminders
                WHERE user_id = ? AND sent = 0 ORDER BY remind_at_epoch ASC LIMIT 20
                """,
                (interaction.user.id,),
            ).fetchall()

        if not rows:
            await interaction.response.send_message("你目前沒有待發送的提醒。", ephemeral=True)
            return

        lines = [f"`#{rid}` **{dt_str} (UTC+8)** — {msg}" for rid, msg, dt_str in rows]
        embed = discord.Embed(
            title="⏰ 你的待發送提醒",
            description="\n".join(lines),
            color=discord.Color.from_str(DEFAULT_EMBED_COLOR),
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="刪除提醒", description="依編號取消指定的待發送提醒")
    @app_commands.describe(編號="提醒編號（數字）")
    async def delete_reminder(self, interaction: discord.Interaction, 編號: int):
        with get_conn() as conn:
            _ensure_reminder_table(conn)
            cur = conn.execute(
                "DELETE FROM reminders WHERE id = ? AND user_id = ? AND sent = 0",
                (編號, interaction.user.id),
            )
            conn.commit()
        if cur.rowcount == 0:
            await interaction.response.send_message(
                f"<a:rivory_cross:1574809561204916264> 找不到編號 `#{編號}` 的待發送提醒。",
                ephemeral=True,
            )
            return
        await interaction.response.send_message(
            f"<a:rivory_tick:1574809294598053929> 已取消提醒 `#{編號}`。",
            ephemeral=True,
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(ReminderCog(bot))

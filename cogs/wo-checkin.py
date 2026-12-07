import datetime
import re
from zoneinfo import ZoneInfo
import discord
from discord import app_commands
from discord.ext import commands, tasks
from database import DEFAULT_EMBED_COLOR, HK_TZ, get_conn, is_bot_admin

MESSAGE_LINK_PATTERN = re.compile(
    r"https?://(?:ptb\.|canary\.)?discord(?:app)?\.com/channels/(\d+)/(\d+)/(\d+)"
)


def parse_hk_deadline(dt_str: str):
    """解析 yyyy.mm.dd hh:mm 為香港時間 datetime"""
    try:
        naive = datetime.datetime.strptime(dt_str.strip(), "%Y.%m.%d %H:%M")
        return naive.replace(tzinfo=HK_TZ)
    except ValueError:
        return None


def emoji_matches(reaction_emoji, filter_emoji: str) -> bool:
    """比對表情符號（支援標準 Emoji、變體字元與自訂表情名稱/ID）"""
    if not filter_emoji:
        return True
    clean_filter = filter_emoji.strip().replace("\ufe0f", "")
    r_str = str(reaction_emoji).replace("\ufe0f", "")
    if r_str == clean_filter or clean_filter in r_str:
        return True
    r_name = getattr(reaction_emoji, "name", None)
    if r_name and r_name.replace("\ufe0f", "") == clean_filter.strip(":"):
        return True
    return False


class CheckinCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_load(self):
        if not self.checkin_scheduler_task.is_running():
            self.checkin_scheduler_task.start()

    async def cog_unload(self):
        if self.checkin_scheduler_task.is_running():
            self.checkin_scheduler_task.cancel()

    async def build_checkin_result_embed(
        self,
        target_channel_id: int,
        target_message_id: int,
        message_url: str,
        deadline_str: str,
        target_emoji: str = None
    ):
        """抓取目標訊息並生成簽到統計 Embed（支援 @成員 與 @身份組）"""
        channel = self.bot.get_channel(target_channel_id)
        if not channel:
            try:
                channel = await self.bot.fetch_channel(target_channel_id)
            except Exception as e:
                return None, f"<a:rivory_cross:1574809561204916264> 無法讀取目標頻道：{e}"

        try:
            target_msg = await channel.fetch_message(target_message_id)
        except discord.NotFound:
            return None, "<a:rivory_cross:1574809561204916264> 找不到該目標訊息（可能已被刪除）。"
        except discord.Forbidden:
            return None, "<a:rivory_cross:1574809561204916264> 機器人沒有權限讀取該頻道的訊息或歷史記錄。"
        except Exception as e:
            return None, f"<a:rivory_cross:1574809561204916264> 讀取目標訊息失敗：{e}"

        # 1. 取得該訊息中被直接標記 (@成員) 以及被標記身份組 (@身份組) 的所有成員（排除機器人）
        mentioned_ids = []
        seen_mentions = set()

        for user in target_msg.mentions:
            if not user.bot and user.id not in seen_mentions:
                seen_mentions.add(user.id)
                mentioned_ids.append(user.id)

        for role in target_msg.role_mentions:
            for member in role.members:
                if not member.bot and member.id not in seen_mentions:
                    seen_mentions.add(member.id)
                    mentioned_ids.append(member.id)

        mentioned_set = set(mentioned_ids)

        # 2. 取得有點擊反應的所有成員（排除機器人）
        reacted_ids = []
        seen_reactors = set()
        for reaction in target_msg.reactions:
            if not emoji_matches(reaction.emoji, target_emoji):
                continue
            async for user in reaction.users():
                if not user.bot and user.id not in seen_reactors:
                    seen_reactors.add(user.id)
                    reacted_ids.append(user.id)
        reacted_set = set(reacted_ids)

        # 3. 統計四項人數
        total_required = len(mentioned_set)
        checked_in_ids = [uid for uid in mentioned_ids if uid in reacted_set]
        checked_in_count = len(checked_in_ids)
        absent_count = len(mentioned_set - reacted_set)
        unrelated_count = len(reacted_set - mentioned_set)

        absent_ids = sorted(mentioned_set - reacted_set)

        if checked_in_ids:
            checkin_list_text = "\n".join(f"* <@{uid}>" for uid in checked_in_ids)
        else:
            checkin_list_text = "* （暫無成員完成簽到）"

        if absent_ids:
            absent_list_text = "\n".join(f"* <@{uid}>" for uid in absent_ids)
        else:
            absent_list_text = "* （無缺席成員）"

        emoji_note = f"\n指定表情：{target_emoji.strip()}" if target_emoji else ""
        desc_text = (
            f"簽到截止時間：{deadline_str}\n"
            f"結算目標：[簽到]({message_url}){emoji_note}\n\n"
            f"**統計**\n"
            f"• 總共需簽到幾人：{total_required} 人\n"
            f"• 簽到人數：{checked_in_count} 人\n"
            f"• 缺席人數：{absent_count} 人\n"
            f"• 無關人數：{unrelated_count} 人\n\n"
            f"**簽到名單**\n"
            f"{checkin_list_text}\n\n"
            f"**缺席名單**\n"
            f"{absent_list_text}"
        )

        if len(desc_text) > 4000:
            desc_text = desc_text[:3980] + "\n…（名單過長已截斷）"

        embed = discord.Embed(
            title="📋 簽到檢查統計報告",
            description=desc_text,
            color=discord.Color.from_str(DEFAULT_EMBED_COLOR)
        )
        return embed, None

    @tasks.loop(seconds=30)
    async def checkin_scheduler_task(self):
        await self.bot.wait_until_ready()
        now_ts = int(datetime.datetime.now(HK_TZ).timestamp())

        with get_conn() as conn:
            due_tasks = conn.execute("""
                SELECT id, result_channel_id, target_channel_id, target_message_id, message_url, deadline_str, target_emoji
                FROM checkin_tasks
                WHERE deadline_ts <= ?
            """, (now_ts,)).fetchall()

        for task_id, res_ch_id, tgt_ch_id, tgt_msg_id, msg_url, dl_str, tgt_emoji in due_tasks:
            with get_conn() as conn:
                conn.execute("DELETE FROM checkin_tasks WHERE id = ?", (task_id,))
                conn.commit()

            res_channel = self.bot.get_channel(res_ch_id)
            if not res_channel:
                try:
                    res_channel = await self.bot.fetch_channel(res_ch_id)
                except Exception:
                    continue

            embed, err_msg = await self.build_checkin_result_embed(
                tgt_ch_id, tgt_msg_id, msg_url, dl_str, tgt_emoji
            )
            try:
                if embed:
                    await res_channel.send(embed=embed)
                elif err_msg:
                    await res_channel.send(err_msg)
            except discord.Forbidden:
                pass

    @checkin_scheduler_task.before_loop
    async def before_checkin_task(self):
        await self.bot.wait_until_ready()

    @app_commands.command(name="簽到檢查", description="統計指定訊息中被標記成員的表情反應簽到狀況（支援即時或預約結算）")
    @app_commands.describe(
        目標訊息連結="（必填）請貼上要檢查的 Discord 訊息連結",
        預約結算時間="（可選）預約自動結算時間，格式：yyyy.mm.dd hh:mm（不填則立即結算）",
        指定表情回應="（可選）只計算點擊此表情符號的反應（不填則計算任何表情反應）"
    )
    @is_bot_admin()
    async def checkin_check(
        self,
        interaction: discord.Interaction,
        目標訊息連結: str,
        預約結算時間: str = None,
        指定表情回應: str = None
    ):
        clean_url = 目標訊息連結.strip()
        match = MESSAGE_LINK_PATTERN.match(clean_url)
        if not match:
            await interaction.response.send_message(
                "<a:rivory_cross:1574809561204916264> 目標訊息連結格式錯誤！請右鍵點擊目標訊息並選擇「複製訊息連結」。",
                ephemeral=True
            )
            return

        target_guild_id = int(match.group(1))
        target_channel_id = int(match.group(2))
        target_message_id = int(match.group(3))

        if target_guild_id != interaction.guild.id:
            await interaction.response.send_message(
                "<a:rivory_cross:1574809561204916264> 目標訊息必須位於本伺服器內。",
                ephemeral=True
            )
            return

        now_hk = datetime.datetime.now(HK_TZ)

        # 情況 A：即時結算
        if not 預約結算時間:
            await interaction.response.defer()
            deadline_str = now_hk.strftime("%Y.%m.%d %H:%M")
            embed, err_msg = await self.build_checkin_result_embed(
                target_channel_id,
                target_message_id,
                clean_url,
                deadline_str,
                指定表情回應
            )
            if err_msg:
                await interaction.followup.send(err_msg, ephemeral=True)
                return
            await interaction.followup.send(embed=embed)
            return

        # 情況 B：預約結算
        deadline_dt = parse_hk_deadline(預約結算時間)
        if not deadline_dt:
            await interaction.response.send_message(
                "<a:rivory_cross:1574809561204916264> 時間格式錯誤！請依照 `yyyy.mm.dd hh:mm` 格式填寫（例如 `2026.11.28 22:00`）。",
                ephemeral=True
            )
            return

        if deadline_dt <= now_hk:
            await interaction.response.send_message(
                "<a:rivory_cross:1574809561204916264> 預約結算時間必須晚於目前時間（香港時間 UTC+8）。",
                ephemeral=True
            )
            return

        formatted_dl = deadline_dt.strftime("%Y.%m.%d %H:%M")
        with get_conn() as conn:
            conn.execute("""
                INSERT INTO checkin_tasks (
                    guild_id, result_channel_id, target_guild_id, target_channel_id,
                    target_message_id, message_url, deadline_ts, deadline_str, target_emoji, creator_id
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                interaction.guild.id,
                interaction.channel.id,
                target_guild_id,
                target_channel_id,
                target_message_id,
                clean_url,
                int(deadline_dt.timestamp()),
                formatted_dl,
                指定表情回應.strip() if 指定表情回應 else None,
                interaction.user.id
            ))
            conn.commit()

        emoji_info = f"\n**指定表情**：{指定表情回應.strip()}" if 指定表情回應 else "\n**統計表情**：任何表情反應"
        embed = discord.Embed(
            title="<a:rivory_tick:1574809294598053929> 已建立預約簽到檢查",
            description=(
                f"**結算目標**：[簽到]({clean_url})\n"
                f"**預約結算時間**：`{formatted_dl}` (UTC+8)"
                f"{emoji_info}\n"
                f"**發送頻道**：{interaction.channel.mention}"
            ),
            color=discord.Color.from_str(DEFAULT_EMBED_COLOR)
        )
        await interaction.response.send_message(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(CheckinCog(bot))
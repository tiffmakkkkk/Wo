import asyncio
import datetime
import discord
from discord import app_commands
from discord.ext import commands
from database import DEFAULT_EMBED_COLOR, HK_TZ, get_conn, has_bot_admin_permission

TICK_EMOJI = "<a:rivory_tick:1580161845518536824>"
CROSS_EMOJI = "<a:rivory_cross:1580161520191672433>"
MAX_PURGE_COUNT = 500
BATCH_LIMIT = 100


def _can_purge(interaction: discord.Interaction) -> bool:
    if not interaction.guild or not isinstance(interaction.user, discord.Member):
        return False
    return has_bot_admin_permission(interaction)


def _get_punishment_channel_id(guild_id: int) -> int | None:
    try:
        with get_conn() as conn:
            row = conn.execute(
                "SELECT channel_id FROM punishment_settings WHERE guild_id = ?",
                (guild_id,),
            ).fetchone()
        return row[0] if row else None
    except Exception:
        return None


class PurgeCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(
        name="刪除訊息",
        description="批量刪除頻道訊息（支援超過 100 則，最高 500 則，並通報至處罰信息頻道）",
    )
    @app_commands.describe(
        數量="要刪除的訊息數量（1 至 500 則，超過 100 則會自動分批刪除）",
        指定成員="（可選）只刪除該成員的訊息",
        目標頻道="（可選）要清理的文字頻道（不填則為當前頻道）",
    )
    async def delete_messages(
        self,
        interaction: discord.Interaction,
        數量: app_commands.Range[int, 1, MAX_PURGE_COUNT],
        指定成員: discord.Member = None,
        目標頻道: discord.TextChannel = None,
    ):
        if not _can_purge(interaction):
            await interaction.response.send_message(
                f"{CROSS_EMOJI} 權限不足！只有伺服器管理員或「團內管理員」可使用此指令。",
                ephemeral=True,
            )
            return

        channel = 目標頻道 or interaction.channel
        if not isinstance(channel, discord.TextChannel):
            await interaction.response.send_message(
                f"{CROSS_EMOJI} 只能在一般文字頻道使用此指令。",
                ephemeral=True,
            )
            return

        me = interaction.guild.me
        if not me or not channel.permissions_for(me).manage_messages:
            await interaction.response.send_message(
                f"{CROSS_EMOJI} 機器人在 {channel.mention} 缺少「管理訊息 (Manage Messages)」權限，無法刪除訊息。",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)

        remaining = 數量
        total_deleted = 0
        check_fn = (lambda m: m.author.id == 指定成員.id) if 指定成員 else (lambda m: True)

        try:
            while remaining > 0:
                step = min(BATCH_LIMIT, remaining)
                deleted = await channel.purge(limit=step, check=check_fn)
                deleted_count = len(deleted)
                total_deleted += deleted_count
                remaining -= step

                if deleted_count == 0:
                    break

                if remaining > 0:
                    await asyncio.sleep(1.2)
        except discord.Forbidden:
            await interaction.followup.send(
                f"{CROSS_EMOJI} 沒有權限刪除 {channel.mention} 的訊息。",
                ephemeral=True,
            )
            return
        except discord.HTTPException as e:
            await interaction.followup.send(
                f"{CROSS_EMOJI} 已刪除 **`{total_deleted}`** 則，但後續刪除發生錯誤（Discord 規定無法批量刪除超過 14 天的訊息）：`{e}`",
                ephemeral=True,
            )
            return

        now_str = datetime.datetime.now(HK_TZ).strftime("%Y/%m/%d %H:%M:%S")
        embed = discord.Embed(
            title="🧹 訊息清理管理記錄",
            color=discord.Color.from_str(DEFAULT_EMBED_COLOR),
        )
        embed.add_field(name="目標頻道", value=channel.mention, inline=True)
        embed.add_field(name="已刪除數量", value=f"**`{total_deleted}`** 則", inline=True)
        embed.add_field(name="執行人員", value=interaction.user.mention, inline=True)
        if 指定成員:
            embed.add_field(name="篩選成員", value=指定成員.mention, inline=True)
        embed.set_footer(text=f"執行時間：{now_str} (UTC+8)")

        log_status = "未設定處罰信息頻道"
        log_channel_id = _get_punishment_channel_id(interaction.guild.id)
        if log_channel_id:
            log_ch = interaction.guild.get_channel(log_channel_id)
            if isinstance(log_ch, discord.TextChannel):
                try:
                    await log_ch.send(embed=embed)
                    log_status = f"已通報至 {log_ch.mention}"
                except discord.Forbidden:
                    log_status = f"處罰信息頻道 {log_ch.mention} 缺少發送訊息權限"
                except discord.HTTPException as e:
                    log_status = f"通報失敗：`{e}`"
            else:
                log_status = "找不到已設定的處罰信息頻道"

        reply_embed = embed.copy()
        reply_embed.title = f"{TICK_EMOJI} 訊息清理完成"
        reply_embed.add_field(name="處罰記錄通報", value=log_status, inline=False)
        await interaction.followup.send(embed=reply_embed, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(PurgeCog(bot))

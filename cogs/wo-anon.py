import discord
from discord import app_commands
from discord.ext import commands
from database import DEFAULT_EMBED_COLOR, get_conn, is_bot_admin, now_hk_str


def get_anon_settings(guild_id: int):
    with get_conn() as conn:
        row = conn.execute(
            "SELECT public_channel_id, log_channel_id FROM anon_settings WHERE guild_id = ?",
            (guild_id,)
        ).fetchone()
    return row if row else (None, None)


def is_anon_banned(guild_id: int, user_id: int) -> bool:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT 1 FROM anon_bans WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id)
        ).fetchone()
    return row is not None


class AnonSubmitModal(discord.ui.Modal, title="投遞匿名訊息"):
    content_input = discord.ui.TextInput(
        label="請輸入想發送的匿名內容",
        style=discord.TextStyle.paragraph,
        placeholder="請遵守伺服器與匿名信箱規範，勿發表違規內容...",
        required=True,
        max_length=1800
    )

    async def on_submit(self, interaction: discord.Interaction):
        guild = interaction.guild
        if not guild:
            return

        if is_anon_banned(guild.id, interaction.user.id):
            await interaction.response.send_message(
                "<a:rivory_cross:1574809561204916264> 你已被禁止使用本伺服器的匿名信箱功能。",
                ephemeral=True
            )
            return

        public_ch_id, log_ch_id = get_anon_settings(guild.id)
        if not public_ch_id or not log_ch_id:
            await interaction.response.send_message(
                "⚠️ 伺服器尚未完成匿名頻道設定，請聯繫管理員使用 `/設定匿名頻道`。",
                ephemeral=True
            )
            return

        public_channel = guild.get_channel(public_ch_id)
        log_channel = guild.get_channel(log_ch_id)
        if not public_channel or not log_channel:
            await interaction.response.send_message(
                "⚠️ 找不到設定的匿名查看或後台頻道，請管理員重新設定。",
                ephemeral=True
            )
            return

        raw_text = self.content_input.value.strip()
        # 防止成員透過匿名輸入 @everyone / @here 或亂標記身份組
        safe_mentions = discord.AllowedMentions.none()

        # 1. 發送至「匿名查看」公開頻道（純文字，還原截圖 2 樣式）
        try:
            public_msg = await public_channel.send(raw_text, allowed_mentions=safe_mentions)
        except discord.Forbidden:
            await interaction.response.send_message(
                "<a:rivory_cross:1574809561204916264> 機器人沒有權限在匿名查看頻道發送訊息。",
                ephemeral=True
            )
            return

        # 2. 發送至「匿名後台」頻道（Embed + 暴雷遮罩發送者 + 三顆管理按鈕）
        sent_time = now_hk_str("%d %B %Y at %H:%M")
        sender_tag = f"{interaction.user.name} ({interaction.user.id})"

        log_embed = discord.Embed(color=discord.Color.from_str(DEFAULT_EMBED_COLOR))
        log_embed.add_field(name="發送時間", value=f"{sent_time} (UTC+8)", inline=False)
        log_embed.add_field(name="訊息內容", value=raw_text[:1024], inline=False)
        log_embed.add_field(name="發送訊息者", value=f"||{sender_tag}||", inline=False)
        log_embed.set_footer(text=f"{guild.name} • 匿名後台存檔")

        log_view = AnonLogManageView(jump_url=public_msg.jump_url)
        log_msg = await log_channel.send(embed=log_embed, view=log_view)

        # 3. 寫入資料庫，確保重啟機器人後按鈕依然能對應到這則訊息
        with get_conn() as conn:
            conn.execute("""
                INSERT INTO anon_logs (
                    log_message_id, guild_id, sender_id, sender_tag,
                    public_channel_id, public_message_id, content, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                log_msg.id, guild.id, interaction.user.id, sender_tag,
                public_channel.id, public_msg.id, raw_text, sent_time
            ))
            conn.commit()

        await interaction.response.send_message(
            f"<a:rivory_tick:1574809294598053929> 匿名訊息已成功投遞至 {public_channel.mention}！",
            ephemeral=True
        )


class AnonInboxView(discord.ui.View):
    """貼在 #匿名信箱 的永久面板視圖"""
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="匿名系統",
        style=discord.ButtonStyle.success,
        emoji="📩",
        custom_id="anon_system:open_modal"
    )
    async def open_anon_modal(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.guild and is_anon_banned(interaction.guild.id, interaction.user.id):
            await interaction.response.send_message(
                "<a:rivory_cross:1574809561204916264> 你已被禁止使用匿名信箱功能。",
                ephemeral=True
            )
            return
        await interaction.response.send_modal(AnonSubmitModal())


class AnonLogManageView(discord.ui.View):
    """貼在 #匿名后台 每筆紀錄下方的永久管理按鈕"""
    def __init__(self, jump_url: str = None):
        super().__init__(timeout=None)
        if jump_url:
            self.add_item(discord.ui.Button(
                label="前往目的地",
                style=discord.ButtonStyle.link,
                url=jump_url,
                emoji="↗️"
            ))

    @discord.ui.button(
        label="刪除訊息",
        style=discord.ButtonStyle.danger,
        emoji="🗑️",
        custom_id="anon_system:delete_msg"
    )
    async def delete_public_message(self, interaction: discord.Interaction, button: discord.ui.Button):
        with get_conn() as conn:
            row = conn.execute(
                "SELECT public_channel_id, public_message_id FROM anon_logs WHERE log_message_id = ?",
                (interaction.message.id,)
            ).fetchone()

        if not row:
            await interaction.response.send_message("⚠️ 找不到此筆存檔資料（可能是舊紀錄）。", ephemeral=True)
            return

        pub_ch_id, pub_msg_id = row
        pub_channel = interaction.guild.get_channel(pub_ch_id)
        deleted_status = "已刪除公開訊息"
        if pub_channel:
            try:
                target_msg = await pub_channel.fetch_message(pub_msg_id)
                await target_msg.delete()
            except discord.NotFound:
                deleted_status = "公開訊息先前已被刪除"
            except discord.Forbidden:
                await interaction.response.send_message(
                    "<a:rivory_cross:1574809561204916264> 機器人沒有權限刪除該頻道的訊息。",
                    ephemeral=True
                )
                return

        button.disabled = True
        button.label = "已刪除訊息"
        embed = interaction.message.embeds[0] if interaction.message.embeds else None
        if embed:
            embed.set_footer(text=f"{deleted_status} • 操作者：{interaction.user.display_name} ({now_hk_str()})")
        await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(
        label="Ban用戶",
        style=discord.ButtonStyle.danger,
        custom_id="anon_system:ban_user"
    )
    async def ban_anon_user(self, interaction: discord.Interaction, button: discord.ui.Button):
        with get_conn() as conn:
            row = conn.execute(
                "SELECT sender_id, sender_tag FROM anon_logs WHERE log_message_id = ?",
                (interaction.message.id,)
            ).fetchone()

            if not row:
                await interaction.response.send_message("⚠️ 找不到此筆存檔資料。", ephemeral=True)
                return

            sender_id, sender_tag = row
            conn.execute("""
                INSERT OR REPLACE INTO anon_bans (guild_id, user_id, banned_by, banned_at)
                VALUES (?, ?, ?, ?)
            """, (interaction.guild.id, sender_id, interaction.user.id, now_hk_str()))
            conn.commit()

        button.disabled = True
        button.label = "已Ban用戶"
        embed = interaction.message.embeds[0] if interaction.message.embeds else None
        if embed:
            embed.set_footer(text=f"已封鎖該用戶使用匿名功能 • 操作者：{interaction.user.display_name} ({now_hk_str()})")
        await interaction.response.edit_message(embed=embed, view=self)
        await interaction.followup.send(
            f"<a:rivory_tick:1574809294598053929> 已禁止 `{sender_tag}` 繼續使用匿名信箱（如需解封請使用 `/匿名解封`）。",
            ephemeral=True
        )


class AnonCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_load(self):
        # 註冊永久按鈕監聽，重啟機器人後點擊舊面板或舊後台按鈕依然有效
        self.bot.add_view(AnonInboxView())
        self.bot.add_view(AnonLogManageView())

    @app_commands.command(name="設定匿名頻道", description="設定匿名查看頻道與匿名後台頻道（團內管理員／管理員專用）")
    @app_commands.describe(
        匿名查看頻道="公開顯示匿名內容的頻道（例如 #匿名查看）",
        匿名後台頻道="管理員查看發送者與管理訊息的頻道（例如 #匿名后台）"
    )
    @is_bot_admin()
    async def setup_anon_channels(
        self,
        interaction: discord.Interaction,
        匿名查看頻道: discord.TextChannel,
        匿名後台頻道: discord.TextChannel
    ):
        with get_conn() as conn:
            conn.execute("""
                INSERT OR REPLACE INTO anon_settings (guild_id, public_channel_id, log_channel_id)
                VALUES (?, ?, ?)
            """, (interaction.guild.id, 匿名查看頻道.id, 匿名後台頻道.id))
            conn.commit()

        await interaction.response.send_message(
            f"<a:rivory_tick:1574809294598053929> 匿名系統頻道已設定完成！\n"
            f"• **匿名查看頻道**：{匿名查看頻道.mention}\n"
            f"• **匿名後台頻道**：{匿名後台頻道.mention}",
            ephemeral=True
        )

    @app_commands.command(name="發送匿名面板", description="在指定頻道發送「匿名系統」投遞按鈕面板（團內管理員／管理員專用）")
    @app_commands.describe(
        頻道="要放置匿名投遞面板的頻道（例如 #匿名信箱）",
        標題="面板標題（預設為伺服器名稱 + 匿名系統）",
        內文="面板說明文字（可留空使用預設文案）"
    )
    @is_bot_admin()
    async def send_anon_panel(
        self,
        interaction: discord.Interaction,
        頻道: discord.TextChannel,
        標題: str = None,
        內文: str = None
    ):
        panel_title = 標題 or f"{interaction.guild.name} 匿名系統"
        panel_desc = 內文 or (
            f"使用匿名信箱\n"
            f"默認同意 **{interaction.guild.name}** 匿名信箱規則\n"
            f"請點擊以下按鈕投放匿名訊息"
        )

        embed = discord.Embed(
            title=panel_title,
            description=panel_desc,
            color=discord.Color.from_str(DEFAULT_EMBED_COLOR)
        )
        embed.set_footer(text=interaction.guild.name)

        await 頻道.send(embed=embed, view=AnonInboxView())
        await interaction.response.send_message(
            f"<a:rivory_tick:1574809294598053929> 已在 {頻道.mention} 發送匿名系統面板！",
            ephemeral=True
        )

    @app_commands.command(name="匿名解封", description="解除指定成員的匿名信箱封鎖限制（團內管理員／管理員專用）")
    @app_commands.describe(使用者編號="要解除封鎖的 Discord 使用者 ID 或直接標記成員")
    @is_bot_admin()
    async def unban_anon_user(self, interaction: discord.Interaction, 使用者編號: str):
        clean_id = 使用者編號.strip("<@!> ")
        if not clean_id.isdigit():
            await interaction.response.send_message(
                "<a:rivory_cross:1574809561204916264> 請輸入正確的純數字使用者 ID。",
                ephemeral=True
            )
            return

        with get_conn() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM anon_bans WHERE guild_id = ? AND user_id = ?",
                (interaction.guild.id, int(clean_id))
            )
            deleted = cursor.rowcount
            conn.commit()

        if deleted:
            await interaction.response.send_message(
                f"<a:rivory_tick:1574809294598053929> 已解除 `<@{clean_id}>` (`{clean_id}`) 的匿名信箱封鎖。",
                ephemeral=True
            )
        else:
            await interaction.response.send_message(
                f"⚠️ 用戶 `{clean_id}` 目前並不在匿名封鎖名單中。",
                ephemeral=True
            )


async def setup(bot: commands.Bot):
    await bot.add_cog(AnonCog(bot))

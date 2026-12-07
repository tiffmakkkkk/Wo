import discord
from discord import app_commands
from discord.ext import commands


class PromoCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="互宣申請", description="發送互宣申請回覆訊息")
    @app_commands.describe(
        交接人員="（可選）負責交接的成員，不填預設為指令使用者本人",
        他團代表="（可選）標記前來申請合作的代表"
    )
    async def promo_apply(
        self,
        interaction: discord.Interaction,
        交接人員: discord.Member = None,
        他團代表: discord.Member = None
    ):
        handover_user = 交接人員 if 交接人員 else interaction.user
        prefix_mention = f"{他團代表.mention}\n" if 他團代表 else ""

        reply_text = (
            f"{prefix_mention}"
            f"感謝您前來我團申請合作\n"
            f"接下來會由 {handover_user.mention} 來與您交接\n"
            f"請詳細閱讀我團的 合作條款 宣文 並附上貴團宣文條款合約\n"
            f"-# 如貴團或貴團員工含黑避及澄清文請一同附上"
        )
        await interaction.response.send_message(reply_text)

    @app_commands.command(name="互宣結束", description="發送互宣結束結案訊息")
    @app_commands.describe(
        聯繫方式="（必填）選擇後續問題聯繫方式",
        團體名稱="（可選）代表團體名稱，不填預設為本團",
        其他聯繫方式="（可選）當聯繫方式選擇「其他」時，請在此自行輸入"
    )
    @app_commands.choices(聯繫方式=[
        app_commands.Choice(name="客服", value="客服"),
        app_commands.Choice(name="私訊", value="私訊"),
        app_commands.Choice(name="詢問區", value="詢問區"),
        app_commands.Choice(name="其他", value="other")
    ])
    async def promo_end(
        self,
        interaction: discord.Interaction,
        聯繫方式: app_commands.Choice[str],
        團體名稱: str = None,
        其他聯繫方式: str = None
    ):
        group_name = 團體名稱.strip() if (團體名稱 and 團體名稱.strip()) else "本團"

        if 聯繫方式.value == "other":
            if not 其他聯繫方式 or not 其他聯繫方式.strip():
                await interaction.response.send_message(
                    "❌ 聯繫方式選擇「其他」時，請在「其他聯繫方式」欄位輸入內容。",
                    ephemeral=True
                )
                return
            contact_text = 其他聯繫方式.strip()
        else:
            contact_text = 聯繫方式.value

        reply_text = (
            f"請確認合約宣文等是否有問題\n"
            f"這邊代表 {group_name} 祝我們雙方合作愉快\n"
            f"後續如有任何問題\n"
            f"如：交接、宣文更改、貴團名稱更改等等\n"
            f"請使用 {contact_text} 聯繫"
        )
        await interaction.response.send_message(reply_text)

    @app_commands.command(name="團內交接", description="發送團內公關交接通知訊息")
    @app_commands.describe(
        交接類型="（必填）選擇原代表 / 等待原代表 / 同時更換代表",
        貴團項目="（必填）選擇需麻煩貴團提供的項目",
        他團代表="（可選）標記他團代表",
        代表人員="（可選）選擇「等待原代表」或「同時更換代表」時需標記的成員/公關"
    )
    @app_commands.choices(
        交接類型=[
            app_commands.Choice(name="原代表", value="original"),
            app_commands.Choice(name="等待原代表", value="wait_original"),
            app_commands.Choice(name="同時更換代表", value="change_rep")
        ],
        貴團項目=[
            app_commands.Choice(name="條款合約", value="條款合約"),
            app_commands.Choice(name="宣文", value="宣文"),
            app_commands.Choice(name="條款合約宣文", value="條款合約宣文")
        ]
    )
    async def internal_handover(
        self,
        interaction: discord.Interaction,
        交接類型: app_commands.Choice[str],
        貴團項目: app_commands.Choice[str],
        他團代表: discord.Member = None,
        代表人員: discord.Member = None
    ):
        prefix_mention = f"{他團代表.mention}\n" if 他團代表 else ""
        item_text = 貴團項目.value

        if 交接類型.value == "original":
            reply_text = (
                f"{prefix_mention}"
                f"抱歉，感謝您的耐心等待\n"
                f"麻煩貴團{item_text}"
            )
        elif 交接類型.value == "wait_original":
            if not 代表人員:
                await interaction.response.send_message(
                    "❌ 選擇「等待原代表」時，請在「代表人員」欄位選擇要標記的人。",
                    ephemeral=True
                )
                return
            reply_text = (
                f"{prefix_mention}"
                f"麻煩您的耐心等候\n"
                f"麻煩等待我團原代表 {代表人員.mention}\n"
                f"在等待期間麻煩貴團{item_text}"
            )
        else:
            if not 代表人員:
                await interaction.response.send_message(
                    "❌ 選擇「同時更換代表」時，請在「代表人員」欄位選擇要標記的公關。",
                    ephemeral=True
                )
                return
            reply_text = (
                f"{prefix_mention}"
                f"抱歉\n"
                f"由於原公關已經離職\n"
                f"這邊幫您 {代表人員.mention} 作出更換及交接的動作\n"
                f"在等待期間麻煩貴團的{item_text}"
            )

        await interaction.response.send_message(reply_text)

    @app_commands.command(name="團外交接", description="發送對外互宣交接、更換宣文或更換名稱通知")
    @app_commands.describe(
        交接類型="（必填）選擇更換代表 / 更換宣文 / 更換名稱",
        團名稱="（必填）輸入團體名稱",
        加入解約提醒="（可選）是否加入「如三天內沒有回覆這邊會進行解約」"
    )
    @app_commands.choices(
        交接類型=[
            app_commands.Choice(name="更換代表", value="rep"),
            app_commands.Choice(name="更換宣文", value="doc"),
            app_commands.Choice(name="更換名稱", value="name")
        ],
        加入解約提醒=[
            app_commands.Choice(name="是", value="yes"),
            app_commands.Choice(name="否", value="no")
        ]
    )
    async def external_handover(
        self,
        interaction: discord.Interaction,
        交接類型: app_commands.Choice[str],
        團名稱: str,
        加入解約提醒: app_commands.Choice[str] = None
    ):
        group_name = 團名稱.strip()

        if 交接類型.value == "rep":
            reply_text = (
                f"打擾\n"
                f"這邊是 {group_name} 的公關\n"
                f"因本團原公關已離職\n"
                f"這邊前來交接"
            )
        elif 交接類型.value == "doc":
            reply_text = (
                f"打擾\n"
                f"這邊是 {group_name} 的公關\n"
                f"因本團宣文已進行更改\n"
                f"這邊前來更換"
            )
        else:
            reply_text = (
                f"打擾\n"
                f"這邊是 {group_name} 的公關\n"
                f"因本團名稱已進行更改\n"
                f"這邊前來更換"
            )

        if 加入解約提醒 and 加入解約提醒.value == "yes":
            reply_text += "\n如三天內沒有回覆這邊會進行解約"

        await interaction.response.send_message(reply_text)


async def setup(bot: commands.Bot):
    await bot.add_cog(PromoCog(bot))
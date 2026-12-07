import datetime
import discord
from discord import app_commands
from discord.ext import commands
from database import DEFAULT_EMBED_COLOR, HK_TZ

HELP_CATEGORIES = {
    "工具": (
        "```工具```"
        "`/建立面板`\n"
        "開啟或建立自訂下拉選單與 Embed 預覽面板\n"
        "`/領取身份`[管理]\n"
        "設定訊息表情符號身份組領取\n"
        "`/身份保留`[管理]\n"
        "開啟或關閉成員離團記錄身份組、回團自動補發功能\n"
        "`/複製表情`[管理]\n"
        "將其他伺服器表情符號複製到本伺服器\n"
        "`/互宣申請`\n"
        "發送互宣申請接待回覆訊息\n"
        "`/互宣結束`\n"
        "發送互宣結案與合作愉快訊息\n"
        "`/隨機數`\n"
        "在指定數字範圍內抽取不重複隨機號碼\n"
        "`/簽到檢查`[管理]\n"
        "即時或預約統計指定訊息的簽到與缺席名單\n"
        "`/計算`\n"
        "進行四則運算（支援 + 加、- 減、* 乘、/ 除）\n"
        "`/抽籤`\n"
        "多選項隨機抽籤\n"
        "`/伺服器資訊`\n"
        "伺服器基本資訊查詢"
    ),
    "加入離開加成": (
        "```加入離開加成```"
        "`/編輯加入訊息`[管理]\n"
        "編輯歡迎加入訊息\n"
        "`/測試加入訊息`[管理]\n"
        "測試歡迎加入訊息\n"
        "`編輯離開訊息`[管理]\n"
        "編輯離開訊息\n"
        "`/測試離開訊息`[管理]\n"
        "測試離開訊息\n"
        "`/編輯加成訊息`[管理]\n"
        "編輯加成訊息\n"
        "`/測試加成訊息`[管理]\n"
        "測試加成訊息"
    ),
   "關鍵詞": (
        "```關鍵詞```"
        "`/查看關鍵詞`\n"
        "列出所有已設定的關鍵詞、檢索方式與回覆內容\n"
        "`/關鍵詞回應`[管理]\n"
        "新增「包含關鍵詞」或「僅此訊息」自動回覆\n"
        "`/關鍵詞編輯`[管理]\n"
        "選擇並編輯指定關鍵詞的觸發條件或回覆\n"
        "`/關鍵詞刪除`[管理]\n"
        "選擇並刪除指定的關鍵詞\n"
        "`/關鍵詞可触发頻道`[管理]\n"
        "開啟多選選單，指定哪些頻道可以觸發關鍵詞（白名單模式）\n"
        "`/查詢關鍵詞觸發頻道`\n"
        "查看哪些頻道可以觸發關鍵詞／處罰、哪些頻道不會觸發"
     ),
    "管理": (
        "```管理```"
        "`/停權`[管理]\n"
        "輸入使用者 ID 與原因執行停權（清除 24 小時訊息並存檔）\n"
        "`/解除停權`[管理]\n"
        "輸入使用者 ID 與原因解除伺服器停權\n"
        "`/禁言`[管理]\n"
        "輸入使用者 ID 與分鐘數執行禁言（Timeout）\n"
        "`/解除禁言`[管理]\n"
        "輸入使用者 ID 與原因解除成員禁言\n"
        "`/刪除訊息`[管理]\n"
        "批量刪除 1～500 則頻道訊息\n"
        "`/增加處罰記錄`[管理]\n"
        "登記處罰紀錄並產生專屬編號\n"
        "`/刪除處罰紀錄`[管理]\n"
        "刪除處罰紀錄\n"
        "`/查看處罰記錄`[管理]\n"
        "查詢成員所有處罰記錄\n"
        "`/處罰信息頻道`[管理]\n"
        "所有停權、禁言、處罰與防炸通報統一發送的頻道\n"
        "`/設定團內管理員`[管理]\n"
        "設定無需伺服器管理員權限即可使用管理指令的成員或身份組\n"
        "`/設定防炸頻道`[管理]\n"
        "設定或關閉防炸自動停權誘餌頻道與警報頻道\n"
        "`/開啟日誌`[管理]\n"
        "開啟 訊息刪除/編輯/批量刪除 成員加入/離開伺服器 成員資料/身分組/暱稱等更新 成員被停權/解除停權/禁言/解除禁言、被踢出 頻道/討論串/身分組建立、刪除、更新 伺服器設定/表情符號更新 加入/離開/切換語音 靜音/拒聽/解除靜音/解除拒聽 開啟／關閉畫面分享、視訊鏡頭 伺服器壓制/解除壓制 請求發言狀態變動 所有監聽紀錄\n"
        "`/日誌分流`[管理]\n"
        "將訊息／成員／語音／伺服器日誌分流至不同頻道或設定忽略頻道\n"
        "`/關閉日誌`[管理]\n"
        "關閉本伺服器的後台日誌\n"
        "`/人數統計`[管理]\n"
        "設定或關閉全體成員、真人成員或機器人數量統計頻道\n"
    ),
    "生日": (
        "生日⎯⎯⎯⎯⎯⎯⎯⊹⟡꙳⟡⊹⎯⎯⎯⎯⎯⎯⎯⎯⎯\n\n"
        "`/記錄生日`\n"
        "記錄個人生日與時區（管理員可代為記錄）\n"
        "`/生日列表`\n"
        "依距離今天最近的生日順序，列出群內所有成員生日（MM.DD）\n"
        "`/生日查詢`\n"
        "查詢指定成員或自己的生日記錄與倒數天數\n"
        "`/生日身份`[管理]\n"
        "設定壽星身份組\n"
        "`/生日通知訊息`[管理]\n"
        "自訂生日通知文案（支援 {user} {name} {date} {wishes}）\n"
        "`/生日通知頻道`[管理]\n"
        "設定生日廣播頻道\n"
        "`/測試生日通知`[管理]\n"
        "發送測試生日通知預覽（不消耗隨機庫祝福次數）\n"
        "`/新增生日祝福`[管理]\n"
        "新增祝福語至不重複隨機庫（用過即不再抽到，支援 ||| 批量）\n"
        "`/查看生日祝福`[管理]\n"
        "查看隨機庫內所有祝福語與未使用／已使用狀態\n"
        "`/刪除生日祝福`[管理]\n"
        "從隨機庫中選擇並刪除指定祝福語\n"
        "`/重置生日祝福`[管理]\n"
        "將已使用的祝福恢復為未使用，或清空隨機庫"
    ),
    "等級": (
        "```等級```"
        "`/等級`\n"
        "查詢自己或指定成員的目前等級、經驗值與排行榜名次\n"
        "`/等級排行`\n"
        "查看本伺服器經驗值與等級排行榜前 15 名\n"
        "`/設定等級系統`[管理]\n"
        "設定等級系統開關、升級通知方式、經驗值區間與冷卻時間\n"
        "`/等級免算頻道`[管理]\n"
        "將指定頻道加入或移出「不計算經驗值名單」\n"
        "`/等級身分組`[管理]\n"
        "設定達到指定等級自動發放的獎勵身分組\n"
        "`/調整經驗值`[管理]\n"
        "直接設定成員等級、重設等級，或加減／設定指定經驗值\n"
        "`/語音經驗設定`[管理]\n"
        "設定或開關語音頻道掛機／在線獲得經驗值\n"
        "`/自訂等級卡片`[管理]\n"
        "自訂等級查詢卡片的標題、顏色、縮圖網址與進度條樣式"
    ),
    "積分": (
        "```積分```"
        "`/積分`\n"
        "查詢自己或指定成員的積分與排名\n"
        "`/積分排行`\n"
        "查看本伺服器積分排行榜前 15 名\n"
        "`/兌換商店`\n"
        "查看可以用積分兌換的品項\n"
        "`/兌換`\n"
        "用積分兌換商店裡的品項\n"
        "`/加積分`[管理]\n"
        "增加成員積分，依職位選擇原因並公開發送通知\n"
        "`/扣積分`[管理]\n"
        "扣除成員積分並公開發送通知\n"
        "`/積分紀錄`[管理]\n"
        "查看成員最近的積分變動紀錄\n"
        "`/兌換品項`[管理]\n"
        "上架、修改或下架兌換商店的品項\n"
        "`/兌換處理`[管理]\n"
        "把兌換單標記為已發放，或退回積分\n"
        "`/兌換紀錄`[管理]\n"
        "查看待處理或最近的兌換單\n"
        "`/兌換通知頻道`[管理]\n"
        "設定有人兌換時通知管理員的頻道\n"
        "`/貨幣設定`[管理]\n"
        "自訂貨幣的名稱與顯示符號"
    ),
    "娛樂": (
        "```娛樂```"
        "`/設定匿名頻道`[管理]\n"
        "設定匿名查看頻道與匿名後台管理頻道\n"
        "`/發送匿名面板`[管理]\n"
        "在指定頻道發送「匿名系統」投遞按鈕面板\n"
        "`/匿名解封`[管理]\n"
        "解除指定成員的匿名信箱封鎖限制\n"
        "`/數數頻道`[管理]\n"
        "設定或關閉數數接龍頻道\n"
        "`/詞語頻道`[管理]\n"
        "設定或關閉詞語接龍頻道（支援繁簡互通）\n"
        "`/重置詞語`[管理]\n"
        "清空目前詞語接龍進度並重新抽取開局字"
    ),
}

CATEGORY_META = [
    ("overview", "分類導覽（總覽）", "查看所有指令類別總覽"),
    ("工具", "工具", "面板、身份領取、身份保留、表情複製、互宣、簽到檢查、計算、抽籤、伺服器資訊"),
    ("加入離開加成", "加入離開加成", "歡迎加入、離開與伺服器加成訊息編輯及測試"),
    ("關鍵詞", "關鍵詞", "查看、新增、編輯、刪除關鍵詞與忽略頻道設定"),
    ("管理", "管理", "停權、禁言、刪訊、處罰紀錄、防炸、26 項日誌與統計"),
    ("生日", "生日", "生日記錄、查詢、列表、壽星身份組與廣播通知"),
    ("等級", "等級", "等級查詢、排行榜、經驗值調整、獎勵身分組、語音經驗與卡片自訂"),
    ("積分", "積分", "積分查詢、排行、兌換商店、兌換處理與貨幣設定"),
    ("娛樂", "娛樂", "匿名投遞系統、數數接龍與詞語接龍"),
]

CATEGORY_ORDER = ["工具", "加入離開加成", "關鍵詞", "管理", "生日", "等級", "積分", "娛樂"]


def build_help_embed(bot_user: discord.ClientUser | None, category: str = "overview") -> discord.Embed:
    bot_mention = bot_user.mention if bot_user else "<@1554148634654674974>"
    now_str = datetime.datetime.now(HK_TZ).strftime("%Y/%m/%d %H:%M")

    if category in HELP_CATEGORIES:
        idx = CATEGORY_ORDER.index(category) + 1
        total = len(CATEGORY_ORDER)
        desc = (
            f"以下為 {bot_mention} 指令幫助中心（**{category}**）：\n"
            "請透過下方下拉式選單切換其他類別；標註 `[管理]` 需具備伺服器管理員或「團內管理員」權限。\n\n"
            f"{HELP_CATEGORIES[category]}"
        )
        embed = discord.Embed(
            title=f"機械人指令幫助中心 · {category}",
            description=desc,
            color=discord.Color.from_str(DEFAULT_EMBED_COLOR),
        )
        embed.set_footer(text=f"第 {idx} / {total} 頁 · 查詢時間：{now_str}")
        return embed

    overview_desc = (
        f"以下為 {bot_mention} 指令幫助中心：\n"
        "請點擊下方下拉式選單查看該類別下的所有指令；標註 `[管理]` 需具備伺服器管理員或「團內管理員」權限。\n\n"
        "```分類導覽```"
        "**工具**\n"
        "面板建立、身份領取、身份保留、表情複製、互宣與隨機數\n"
        "**加入離開加成**\n"
        "歡迎加入、離開與伺服器加成訊息編輯及測試\n"
        "**關鍵詞**\n"
        "關鍵詞自動回覆設定、查詢、編輯、刪除與忽略頻道\n"
        "**管理**\n"
        "停權、禁言、刪訊、處罰紀錄、防炸頻道、26 項日誌與統計\n"
        "**生日**\n"
        "生日記錄、查詢、列表、壽星身份組與廣播通知\n"
        "**等級**\n"
        "等級查詢、排行榜、經驗值調整、獎勵身分組、語音經驗與卡片自訂\n"
        "**積分**\n"
        "積分查詢、排行、兌換商店、兌換處理與貨幣設定\n"
        "**娛樂**\n"
        "匿名投遞系統、數數接龍與詞語接龍"
    )
    embed = discord.Embed(
        title="機械人指令幫助中心（分類導覽）",
        description=overview_desc,
        color=discord.Color.from_str(DEFAULT_EMBED_COLOR),
    )
    embed.set_footer(text=f"共 {len(CATEGORY_ORDER)} 個分類 · 查詢時間：{now_str} (UTC+8)")
    return embed


class HelpCategorySelect(discord.ui.Select):
    def __init__(self, current_category: str = "overview"):
        options = [
            discord.SelectOption(
                label=label,
                value=val,
                description=desc,
                default=(val == current_category),
            )
            for val, label, desc in CATEGORY_META
        ]
        super().__init__(
            placeholder="請選擇要查看的指令類別…",
            min_values=1,
            max_values=1,
            options=options,
        )

    async def callback(self, interaction: discord.Interaction):
        view: HelpSelectView = self.view  # type: ignore
        if interaction.user.id != view.author_id:
            await interaction.response.send_message(
                "此幫助面板僅限指令發起人操作，請自行輸入指令開啟。",
                ephemeral=True,
            )
            return
        selected = self.values[0]
        view.current_category = selected
        view.refresh_select()
        embed = build_help_embed(interaction.client.user, selected)
        await interaction.response.edit_message(embed=embed, view=view)


class HelpSelectView(discord.ui.View):
    def __init__(self, author_id: int, current_category: str = "overview"):
        super().__init__(timeout=300)
        self.author_id = author_id
        self.current_category = current_category
        self.refresh_select()

    def refresh_select(self):
        self.clear_items()
        self.add_item(HelpCategorySelect(current_category=self.current_category))


class HelpPanelCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="幫助", description="開啟機械人指令幫助中心")
    async def help_command(self, interaction: discord.Interaction):
        embed = build_help_embed(self.bot.user, category="overview")
        view = HelpSelectView(author_id=interaction.user.id, current_category="overview")
        await interaction.response.send_message(embed=embed, view=view)


async def setup(bot: commands.Bot):
    await bot.add_cog(HelpPanelCog(bot))
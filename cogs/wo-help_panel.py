import datetime
import discord
from discord import app_commands
from discord.ext import commands
from database import DEFAULT_EMBED_COLOR, HK_TZ

HELP_CATEGORIES = {
    "工具": (
        "```工具```"
        "`/建立面板`\n"
        "開啟或建立指定名稱的公開管理預覽面板\n"
        "`/領取身份`[管理]\n"
        "設定訊息反應與身分組的自動領取綁定，一個反應最多 5 個身分組\n"
        "`/身份保留`[管理]\n"
        "開啟或關閉成員離團自動記錄身分組、回團自動補發功能\n"
        "`/複製表情`\n"
        "解析自訂表情 / ID / 圖片連結並可一鍵新增至伺服器\n"
        "`/互宣申請`\n"
        "發送互宣申請與宣傳文案\n"
        "`/互宣結束`\n"
        "發送互宣結束結案訊息\n"
        "`/團內交接`\n"
        "發送團內公開交接通知訊息\n"
        "`/團外交接`\n"
        "發送對外互宣交接、更換文宣或更換名稱通知\n"
        "`/隨機數`\n"
        "在指定數字範圍內抽取隨機號碼\n"
        "`/簽到檢查`\n"
        "統計指定訊息中被標記成員的表情反應簽到狀況（支援即時或預約結算）\n"
        "`/計算`\n"
        "執行四則運算（支援 + 加、- 減、* 乘、/ 除）\n"
        "`/抽籤`\n"
        "從多個選項中隨機抽出一個結果（以逗號、頓號或換行分隔）\n"
        "`/伺服器資訊`\n"
        "查看目前伺服器的基本資訊\n"
        "`/幫助`\n"
        "開啟機器人指令幫助中心"
    ),
    "加入離開加成": (
        "```加入離開加成```"
        "`/進團身份`[管理]\n"
        "設定新成員進伺服器時自動給的身份組，真人與機器人分開設\n"
        "`/編輯加入訊息`[管理]\n"
        "開啟加入訊息互動表單編輯器，即時調整樣式並查看預覽\n"
        "`/測試加入訊息`[管理]\n"
        "發送一則測試加入訊息預覽（可選指定頻道）\n"
        "`/編輯離開訊息`[管理]\n"
        "開啟離開訊息互動表單編輯器，即時調整樣式並查看預覽\n"
        "`/測試離開訊息`[管理]\n"
        "發送一則測試離開訊息預覽（可選指定頻道）\n"
        "`/編輯加成訊息`[管理]\n"
        "開啟伺服器加成（Boost）互動表單編輯器，即時調整樣式並查看預覽\n"
        "`/測試加成訊息`[管理]\n"
        "發送一則測試加成訊息預覽（可選指定頻道）"
    ),
    "關鍵詞": (
        "```關鍵詞```"
        "`/查看關鍵詞`\n"
        "列出所有已設定的關鍵詞、檢索方式與回覆內容\n"
        "`/關鍵詞新增`[管理]\n"
        "新增「包含關鍵詞」或「僅此訊息」自動回覆\n"
        "`/關鍵詞編輯`[管理]\n"
        "選擇並編輯指定關鍵詞的觸發條件或回覆\n"
        "`/關鍵詞刪除`[管理]\n"
        "選擇並刪除指定的關鍵詞\n"
        "`/關鍵詞可觸發頻道`[管理]\n"
        "開啟多選選單，指定哪些頻道可以觸發關鍵詞\n"
        "`/關鍵詞頻道狀態`\n"
        "查看哪些頻道可以觸發關鍵詞／處罰、哪些頻道不會觸發"
    ),
    "管理": (
        "```管理```"
        "`/停權`[管理]\n"
        "將指定使用者 ID 停權（Ban）並同步發送至處罰信息頻道\n"
        "`/解除停權`[管理]\n"
        "解除指定使用者 ID 的停權（Unban）並發送至處罰信息頻道\n"
        "`/禁言`[管理]\n"
        "將指定使用者 ID 禁言（Timeout）指定分鐘數並發送至處罰信息頻道\n"
        "`/解除禁言`[管理]\n"
        "解除指定使用者 ID 的禁言（Remove Timeout）並發送至處罰信息頻道\n"
        "`/刪除訊息`[管理]\n"
        "批量刪除頻道訊息（支援超過 100 則，最高 500 則，並通報至處罰信息頻道）\n"
        "`/增加處罰記錄`[管理]\n"
        "僅手動登記成員處罰記錄並自動產生編號\n"
        "`/刪除處罰記錄`[管理]\n"
        "刪除指定成員的處罰記錄\n"
        "`/查看處罰記錄`\n"
        "輸入使用者 ID 或使用者名稱查詢該成員的所有處罰記錄\n"
        "`/處罰信息頻道`[管理]\n"
        "設定所有停權、禁言、解除處罰與防炸通報統一發送的信息頻道\n"
        "`/設定管理員`[管理]\n"
        "新增或移除無管理員權限即可使用本機器人管理指令的成員或身分組\n"
        "`/設定防炸頻道`[管理]\n"
        "啟用或關閉防炸自動停權誘餌頻道\n"
        "`/開啟日誌`\n"
        "開啟伺服器後台日誌紀錄（可自訂日誌頻道與忽略頻道）\n"
        "`/日誌分流`\n"
        "（選用）將特定類型的後台日誌分流至不同頻道，或設定忽略頻道\n"
        "`/關閉日誌`[管理]\n"
        "關閉本伺服器的後台日誌監聽系統\n"
        "`/人數統計`[管理]\n"
        "設定或關閉全體成員、真人成員或機器人數量統計頻道\n"
        "`/同步指令`[管理]\n"
        "立即重新同步本伺服器或全域斜線指令\n"
        "`/重載模組`[管理]\n"
        "重新載入指定的 wo-* 模組檔案\n"
        "`/機器人狀態`\n"
        "查看 wo-bot 延遲、已載入模組與運行時間"
    ),
    "客服": (
        "```客服```"
        "`/客服面板`[管理]\n"
        "建立、編輯與發送客服單面板\n"
        "`/客服加身份`\n"
        "把身分組或成員加進目前這張客服單（客服人員使用）\n"
        "`/重發客服按鈕`\n"
        "重發目前這張客服單的操作按鈕（按鈕那則訊息不見時用）"
    ),
    "生日": (
        "生日⎯⎯⎯⎯⎯⎯⎯⊹⟡꙳⟡⊹⎯⎯⎯⎯⎯⎯⎯⎯⎯\n\n"
        "`/記錄生日`\n"
        "記錄生日（統一格式 MM.DD，可為該使用者單獨設定專屬時區）\n"
        "`/生日列表`\n"
        "依距離今天最近的生日順序，列出本伺服器所有已記錄的生日（MM.DD）\n"
        "`/生日查詢`\n"
        "查詢指定成員或自己的生日與專屬時區記錄\n"
        "`/生日身份`[管理]\n"
        "設定壽星自動獲得的生日身分組\n"
        "`/生日通知訊息`[管理]\n"
        "自訂生日通知文案（支援 {user} {name} {date} {wishes}）\n"
        "`/生日通知頻道`[管理]\n"
        "設定生日祝福廣播頻道\n"
        "`/測試生日通知`[管理]\n"
        "發送一則測試生日通知預覽（不消耗隨機庫祝福次數）\n"
        "`/新增生日祝福`\n"
        "新增自訂隨機生日祝福語（不重複抽取，支援 ||| 一次新增多條）\n"
        "`/查看生日祝福`[管理]\n"
        "查看生日祝福隨機庫的所有文案與使用狀態\n"
        "`/刪除生日祝福`[管理]\n"
        "搜尋並從生日祝福隨機庫中刪除指定祝福語\n"
        "`/重置生日祝福`[管理]\n"
        "重置已使用的生日祝福狀態，或清空全部隨機庫"
    ),
    "等級": (
        "```等級```"
        "`/等級`\n"
        "查詢自己或指定成員的目前等級、經驗值與排行榜名次\n"
        "`/等級排行`\n"
        "查看本伺服器經驗值與等級排行榜前 15 名\n"
        "`/設定等級系統`[管理]\n"
        "設定等級系統開關、升級通知方式、經驗值區間與冷卻時間\n"
        "`/經驗排除`[管理]\n"
        "將頻道或身分組加入或移出「不計算經驗值名單」\n"
        "`/等級身分組`\n"
        "設定達到指定等級自動發放的獎勵身分組（不填身分組則移除該等級獎勵）\n"
        "`/調整經驗值`[管理]\n"
        "直接設定成員等級、重設等級，或加減／設定指定經驗值\n"
        "`/語音經驗設定`[管理]\n"
        "設定或關閉語音頻道掛機／在線獲得經驗值\n"
        "`/自訂等級卡片`[管理]\n"
        "自訂／等級查詢卡片的標題、顏色、縮圖網址與進度條樣式"
    ),
    "積分": (
        "```積分```"
        "`/積分`\n"
        "查詢自己或他人的積分與排名\n"
        "`/積分排行`\n"
        "查看本伺服器積分排行榜前 15 名\n"
        "`/兌換商店`\n"
        "查看可以用積分兌換的品項\n"
        "`/兌換`\n"
        "用積分兌換商店裡的品項\n"
        "`/加積分`[管理]\n"
        "增加成員積分並公開發送通知\n"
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
        "設定匿名查看頻道與匿名後台頻道\n"
        "`/發送匿名面板`[管理]\n"
        "在指定頻道發送「匿名系統」投遞按鈕面板\n"
        "`/匿名解封`[管理]\n"
        "解除指定成員的匿名信箱封鎖限制\n"
        "`/數數頻道`[管理]\n"
        "設定或關閉數數接龍頻道（由 1 開始、不可連續）\n"
        "`/詞語頻道`[管理]\n"
        "設定或關閉詞語接龍頻道\n"
        "`/重置詞語`[管理]\n"
        "清空目前詞語接龍進度並重新抽開局字"
    ),
}

CATEGORY_META = [
    ("overview", "分類導覽（總覽）", "查看所有指令類別總覽"),
    ("工具", "工具", "面板、身份領取、身份保留、表情複製、互宣、簽到檢查、計算、抽籤"),
    ("加入離開加成", "加入離開加成", "進團身份、歡迎加入、離開與伺服器加成訊息編輯及測試"),
    ("關鍵詞", "關鍵詞", "查看、新增、編輯、刪除關鍵詞與頻道狀態"),
    ("管理", "管理", "停權、禁言、刪訊、處罰紀錄、防炸、日誌、統計、同步與重載"),
    ("客服", "客服", "客服單面板、加入成員／身分組與重發操作按鈕"),
    ("生日", "生日", "生日記錄、查詢、列表、壽星身份組與廣播通知"),
    ("等級", "等級", "等級查詢、排行榜、經驗值調整、獎勵身分組、語音經驗與卡片自訂"),
    ("積分", "積分", "積分查詢、排行、兌換商店、兌換處理與貨幣設定"),
    ("娛樂", "娛樂", "匿名投遞系統、數數接龍與詞語接龍"),
]

CATEGORY_ORDER = ["工具", "加入離開加成", "關鍵詞", "管理", "客服", "生日", "等級", "積分", "娛樂"]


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
        "面板建立、身份領取、身份保留、表情複製、互宣、簽到檢查與隨機數\n"
        "**加入離開加成**\n"
        "進團身份、歡迎加入、離開與伺服器加成訊息編輯及測試\n"
        "**關鍵詞**\n"
        "關鍵詞自動回覆設定、查詢、編輯、刪除與頻道狀態\n"
        "**管理**\n"
        "停權、禁言、刪訊、處罰紀錄、防炸頻道、日誌、統計、同步與重載\n"
        "**客服**\n"
        "客服單面板、加入成員／身分組與重發操作按鈕\n"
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

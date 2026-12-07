import datetime
import discord
from discord import app_commands
from discord.ext import commands
from database import DEFAULT_EMBED_COLOR, HK_TZ, get_conn, is_bot_admin

# 一次最多能調整／兌換的數量（防止手滑多打幾個零）
MAX_AMOUNT = 1_000_000
MAX_QUANTITY = 99

TICK_EMOJI = "<a:rivory_tick:1574809294598053929>"
CROSS_EMOJI = "<a:rivory_cross:1574809561204916264>"
WARN_EMOJI = "⚠️"
RIGHT_ARROW_EMOJI = "➔"

DEFAULT_REASON_CHOICES = [
    "有活躍",
    "有活躍及做事",
    "統計業績",
    "發佈公告",
    "互宣",
    "交接",
    "宣傳",
    "處理客服單",
    "接待",
    "做卡",
    "策劃活動",
    "排版",
    "說話",
    "該職位業績最高",
    "其他",
]


def _now_str() -> str:
    return datetime.datetime.now(HK_TZ).strftime("%Y/%m/%d %H:%M")


def _now_dot_str() -> str:
    return datetime.datetime.now(HK_TZ).strftime("%Y.%m.%d %H:%M")


def ensure_points_tables(conn) -> None:
    """積分系統用到的資料表（第一次載入時自動建立）"""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS points_balance (
            guild_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            points INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (guild_id, user_id)
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS points_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            delta INTEGER NOT NULL,
            balance_after INTEGER NOT NULL,
            reason TEXT,
            operator_id INTEGER,
            created_at TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS points_shop (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            price INTEGER NOT NULL,
            stock INTEGER,
            description TEXT,
            role_id INTEGER,
            active INTEGER NOT NULL DEFAULT 1,
            UNIQUE (guild_id, name)
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS points_redemptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            item_name TEXT NOT NULL,
            quantity INTEGER NOT NULL,
            cost INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT NOT NULL,
            handled_by INTEGER,
            handled_at TEXT
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS points_settings (
            guild_id INTEGER PRIMARY KEY,
            notify_channel_id INTEGER,
            symbol TEXT,
            currency_name TEXT
        )
    """)


# ── 資料操作（不碰 Discord，方便單獨測試）────────────────────────

def begin_write(conn) -> None:
    """先拿寫入鎖再讀。"""
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")


def get_balance(conn, guild_id: int, user_id: int) -> int:
    row = conn.execute(
        "SELECT points FROM points_balance WHERE guild_id = ? AND user_id = ?",
        (guild_id, user_id),
    ).fetchone()
    return row[0] if row else 0


def change_points(conn, guild_id: int, user_id: int, delta: int, reason: str, operator_id: int | None) -> int:
    """加減積分並寫一筆紀錄，回傳新的積分。扣到變負數會丟 ValueError，什麼都不改。"""
    begin_write(conn)
    current = get_balance(conn, guild_id, user_id)
    new_balance = current + delta
    if new_balance < 0:
        raise ValueError(f"餘額不足（目前 {current}，需要 {-delta}）")
    conn.execute(
        """
        INSERT INTO points_balance (guild_id, user_id, points) VALUES (?, ?, ?)
        ON CONFLICT(guild_id, user_id) DO UPDATE SET points = excluded.points
        """,
        (guild_id, user_id, new_balance),
    )
    conn.execute(
        """
        INSERT INTO points_log (guild_id, user_id, delta, balance_after, reason, operator_id, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (guild_id, user_id, delta, new_balance, reason, operator_id, _now_str()),
    )
    return new_balance


def get_rank(conn, guild_id: int, points: int) -> int:
    higher = conn.execute(
        "SELECT COUNT(*) FROM points_balance WHERE guild_id = ? AND points > ?",
        (guild_id, points),
    ).fetchone()[0]
    return higher + 1


def get_item(conn, guild_id: int, name: str):
    """回傳 (id, name, price, stock, description, role_id, active)；找不到回傳 None"""
    return conn.execute(
        """
        SELECT id, name, price, stock, description, role_id, active
        FROM points_shop WHERE guild_id = ? AND name = ?
        """,
        (guild_id, name),
    ).fetchone()


def redeem(conn, guild_id: int, user_id: int, item_name: str, quantity: int):
    """
    兌換：檢查品項、庫存與積分 → 扣積分、扣庫存、寫一筆兌換單。
    回傳 (兌換單編號, 花費, 兌換後積分, 品項的 role_id)。任何一項不符就丟 ValueError、什麼都不改。
    """
    begin_write(conn)
    item = get_item(conn, guild_id, item_name)
    if not item or not item[6]:
        raise ValueError("找不到這個兌換品項（可能已下架）")
    item_id, name, price, stock, _desc, role_id, _active = item
    if stock is not None and stock < quantity:
        raise ValueError(f"庫存不足（剩 {stock} 份）")
    cost = price * quantity
    new_balance = change_points(conn, guild_id, user_id, -cost, f"兌換 {name} ×{quantity}", user_id)
    if stock is not None:
        conn.execute("UPDATE points_shop SET stock = stock - ? WHERE id = ?", (quantity, item_id))
    cur = conn.execute(
        """
        INSERT INTO points_redemptions (guild_id, user_id, item_name, quantity, cost, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (guild_id, user_id, name, quantity, cost, _now_str()),
    )
    return cur.lastrowid, cost, new_balance, role_id


def settle_redemption(conn, guild_id: int, redemption_id: int, refund: bool, operator_id: int):
    """
    處理一張兌換單：發放完成，或退回（積分退還、有限庫存加回去）。
    回傳 (user_id, item_name, quantity, cost)。不是待處理的單丟 ValueError。
    """
    begin_write(conn)
    row = conn.execute(
        """
        SELECT user_id, item_name, quantity, cost, status
        FROM points_redemptions WHERE guild_id = ? AND id = ?
        """,
        (guild_id, redemption_id),
    ).fetchone()
    if not row:
        raise ValueError(f"找不到兌換單 #{redemption_id}")
    user_id, item_name, quantity, cost, status = row
    if status != "pending":
        raise ValueError(f"兌換單 #{redemption_id} 已經處理過了（{'已發放' if status == 'done' else '已退回'}）")
    if refund:
        change_points(conn, guild_id, user_id, cost, f"退回兌換單 #{redemption_id}（{item_name} ×{quantity}）", operator_id)
        conn.execute(
            "UPDATE points_shop SET stock = stock + ? WHERE guild_id = ? AND name = ? AND stock IS NOT NULL",
            (quantity, guild_id, item_name),
        )
    conn.execute(
        "UPDATE points_redemptions SET status = ?, handled_by = ?, handled_at = ? WHERE id = ?",
        ("refunded" if refund else "done", operator_id, _now_str(), redemption_id),
    )
    return user_id, item_name, quantity, cost


# 🔴 目前只給管理員：一般成員在 Discord 裡看不到任何積分指令，
#    要開放給所有成員時，把它改成 True 再重啟機器人（指令會重新同步）。
OPEN_TO_MEMBERS = False


def _member_command(func):
    """成員用的指令：還沒開放時，跟管理員指令一樣只有管理員看得到"""
    if OPEN_TO_MEMBERS:
        return func
    return app_commands.default_permissions(administrator=True)(func)


DEFAULT_NAME = "積分"


def get_currency(conn, guild_id: int) -> tuple[str, str]:
    row = conn.execute(
        "SELECT currency_name, symbol FROM points_settings WHERE guild_id = ?", (guild_id,)
    ).fetchone()
    name = row[0] if row and row[0] else DEFAULT_NAME
    unit = row[1] if row and row[1] else name
    return name, unit


def get_symbol(conn, guild_id: int) -> str:
    return get_currency(conn, guild_id)[1]


def _fmt_stock(stock) -> str:
    return "不限" if stock is None else f"{stock} 份"


def _build_add_points_embed(
    target_mention: str,
    amount: int,
    before: int,
    after: int,
    reason: str,
    handler_mention: str,
) -> discord.Embed:
    now_str = _now_dot_str()
    desc = (
        f"成員： {target_mention}\n"
        f"積分：`+{amount}`積分 （原本:{before}{RIGHT_ARROW_EMOJI}{after}）\n"
        f"原因：{reason}\n"
        f"獲得積分：+{amount}\n"
        f"經手人員： {handler_mention}\n"
        f"調整時間：{now_str}(UTC+8)"
    )
    return discord.Embed(
        description=desc,
        color=discord.Color.from_str(DEFAULT_EMBED_COLOR),
    )


def _build_remove_points_embed(
    target_mention: str,
    amount: int,
    before: int,
    after: int,
    reason: str,
    handler_mention: str,
) -> discord.Embed:
    now_str = _now_dot_str()
    desc = (
        f"成員： {target_mention}\n"
        f"積分：`-{amount}`積分（原本:{before}{RIGHT_ARROW_EMOJI}{after}）\n"
        f"原因：{reason}\n"
        f"減少積分：-{amount}\n"
        f"經手人員：{handler_mention}\n"
        f"調整時間：{now_str}(UTC+8)"
    )
    return discord.Embed(
        description=desc,
        color=discord.Color.from_str(DEFAULT_EMBED_COLOR),
    )


class AddReasonSelect(discord.ui.Select):
    def __init__(self, cog: "PointsCog", pending: dict):
        self.cog = cog
        self.pending = pending
        options = [discord.SelectOption(label=r, value=r) for r in DEFAULT_REASON_CHOICES[:25]]
        super().__init__(
            placeholder="請選擇加分原因...",
            min_values=1,
            max_values=1,
            options=options,
        )

    async def callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.pending["operator_id"]:
            await interaction.response.send_message(
                f"{WARN_EMOJI} 只有發起此加分調整的管理員可以選擇原因。",
                ephemeral=True,
            )
            return

        chosen_reason = self.values[0]
        await self.cog._execute_add_points(
            interaction=interaction,
            target=self.pending["target"],
            amount=self.pending["amount"],
            reason=chosen_reason,
            from_select=True,
        )


class AddReasonView(discord.ui.View):
    def __init__(self, cog: "PointsCog", pending: dict):
        super().__init__(timeout=120)
        self.add_item(AddReasonSelect(cog, pending))


class PointsCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        with get_conn() as conn:
            ensure_points_tables(conn)
            conn.commit()

    # ── 自動完成：品項名稱 ─────────────────────────────────────────

    async def _item_autocomplete(self, interaction: discord.Interaction, current: str):
        if not interaction.guild:
            return []
        with get_conn() as conn:
            rows = conn.execute(
                """
                SELECT name, price FROM points_shop
                WHERE guild_id = ? AND active = 1 AND name LIKE ?
                ORDER BY price LIMIT 25
                """,
                (interaction.guild.id, f"%{current}%"),
            ).fetchall()
            sym = get_symbol(conn, interaction.guild.id)
        return [app_commands.Choice(name=f"{n}（{p} {sym}）"[:100], value=n) for n, p in rows]

    # ── 所有人可用 ─────────────────────────────────────────────────

    @app_commands.command(name="積分", description="查詢自己或指定成員的積分與排名")
    @_member_command
    @app_commands.describe(成員="（可選）要查詢的伺服器成員（不填則查詢自己）")
    async def check_points(self, interaction: discord.Interaction, 成員: discord.Member = None):
        if not interaction.guild:
            return
        target = 成員 or interaction.user
        with get_conn() as conn:
            points = get_balance(conn, interaction.guild.id, target.id)
            rank = get_rank(conn, interaction.guild.id, points)
            cname, sym = get_currency(conn, interaction.guild.id)
        embed = discord.Embed(
            title=f"💠 {target.display_name} 的{cname}",
            color=discord.Color.from_str(DEFAULT_EMBED_COLOR),
        )
        if target.display_avatar:
            embed.set_thumbnail(url=target.display_avatar.url)
        embed.add_field(name=f"目前{cname}", value=f"**`{points}`** {sym}", inline=True)
        embed.add_field(name="伺服器排名", value=f"**`#{rank}`**", inline=True)
        embed.set_footer(text=f"查詢時間：{_now_str()} (UTC+8)")
        await interaction.response.send_message(embed=embed, ephemeral=not OPEN_TO_MEMBERS)

    @app_commands.command(name="積分排行", description="查看本伺服器積分排行榜前 15 名")
    @_member_command
    async def points_leaderboard(self, interaction: discord.Interaction):
        if not interaction.guild:
            return
        with get_conn() as conn:
            rows = conn.execute(
                """
                SELECT user_id, points FROM points_balance
                WHERE guild_id = ? AND points > 0
                ORDER BY points DESC LIMIT 15
                """,
                (interaction.guild.id,),
            ).fetchall()
            cname, sym = get_currency(conn, interaction.guild.id)
        if not rows:
            await interaction.response.send_message(f"❌ 目前還沒有任何成員有{cname}。", ephemeral=True)
            return
        medals = {1: "🥇", 2: "🥈", 3: "🥉"}
        lines = []
        for idx, (uid, pts) in enumerate(rows, start=1):
            prefix = medals.get(idx, f"`#{idx:02d}`")
            lines.append(f"{prefix} <@{uid}> — **`{pts}`** {sym}")
        embed = discord.Embed(
            title=f"🏆 {interaction.guild.name} · {cname}排行榜",
            description="\n".join(lines),
            color=discord.Color.from_str(DEFAULT_EMBED_COLOR),
        )
        embed.set_footer(text=f"統計時間：{_now_str()} (UTC+8)")
        await interaction.response.send_message(embed=embed, ephemeral=not OPEN_TO_MEMBERS)

    @app_commands.command(name="兌換商店", description="查看可以用積分兌換的品項")
    @_member_command
    async def view_shop(self, interaction: discord.Interaction):
        if not interaction.guild:
            return
        with get_conn() as conn:
            rows = conn.execute(
                """
                SELECT name, price, stock, description FROM points_shop
                WHERE guild_id = ? AND active = 1 ORDER BY price
                """,
                (interaction.guild.id,),
            ).fetchall()
            my_points = get_balance(conn, interaction.guild.id, interaction.user.id)
            sym = get_symbol(conn, interaction.guild.id)
        if not rows:
            await interaction.response.send_message(f"❌ 兌換商店目前沒有上架任何品項。", ephemeral=True)
            return
        embed = discord.Embed(
            title=f"🛍️ {interaction.guild.name} · 兌換商店",
            description=f"使用 `/兌換` 選擇品項即可兌換。\n\n你目前有 {my_points} {sym}",
            color=discord.Color.from_str(DEFAULT_EMBED_COLOR),
        )
        for name, price, stock, desc in rows[:25]:
            sold_out = stock is not None and stock <= 0
            value = f"**`{price}`** {sym} · 庫存：{'已售完' if sold_out else _fmt_stock(stock)}"
            if desc:
                value += f"\n⌌   {desc}"
            embed.add_field(name=name, value=value, inline=False)
        embed.set_footer(text=f"{_now_str()} (UTC+8)")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="兌換", description="用積分兌換商店裡的品項")
    @_member_command
    @app_commands.describe(品項="要兌換的品項", 數量="（可選）要兌換幾份，預設 1")
    async def redeem_item(self, interaction: discord.Interaction, 品項: str, 數量: app_commands.Range[int, 1, MAX_QUANTITY] = 1):
        if not interaction.guild:
            return
        try:
            with get_conn() as conn:
                ensure_points_tables(conn)
                rid, cost, new_balance, role_id = redeem(conn, interaction.guild.id, interaction.user.id, 品項, 數量)
                conn.commit()
                sym = get_symbol(conn, interaction.guild.id)
        except ValueError as e:
            await interaction.response.send_message(f"❌ 兌換失敗：{e}", ephemeral=True)
            return

        role_note = ""
        if role_id:
            role = interaction.guild.get_role(role_id)
            if role and isinstance(interaction.user, discord.Member):
                try:
                    await interaction.user.add_roles(role, reason=f"積分兌換單 #{rid}")
                    role_note = f"\n已自動給你 {role.mention} 身分組。"
                except discord.Forbidden:
                    role_note = "\n身分組沒能自動發放（機器人權限不足），管理員會幫你處理。"

        await interaction.response.send_message(
            f"✅ 已兌換 **{品項}** ×{數量}，花費 `{cost}` {sym}，剩下 `{new_balance}` {sym}。\n"
            f"兌換單編號：**#{rid}**，管理員發放後會處理完成。{role_note}",
            ephemeral=True,
        )
        await self._notify_admins(interaction, rid, 品項, 數量, cost, sym)

    @redeem_item.autocomplete("品項")
    async def _redeem_name_autocomplete(self, interaction: discord.Interaction, current: str):
        return await self._item_autocomplete(interaction, current)

    async def _notify_admins(self, interaction: discord.Interaction, rid: int, item: str, qty: int, cost: int, sym: str):
        with get_conn() as conn:
            row = conn.execute(
                "SELECT notify_channel_id FROM points_settings WHERE guild_id = ?",
                (interaction.guild.id,),
            ).fetchone()
        if not row or not row[0]:
            return
        channel = interaction.guild.get_channel(row[0])
        if not channel:
            return
        embed = discord.Embed(
            title=f"🧾 新的兌換單 #{rid}",
            description=(
                f"成員：{interaction.user.mention}\n"
                f"品項：**{item}** ×{qty}\n"
                f"花費：`{cost}` {sym}\n\n"
                f"發放後請用 `/兌換處理 編號:{rid}` 標記完成（或選擇退回）。"
            ),
            color=discord.Color.from_str(DEFAULT_EMBED_COLOR),
        )
        embed.set_footer(text=f"兌換時間：{_now_str()} (UTC+8)")
        try:
            await channel.send(embed=embed)
        except discord.HTTPException:
            pass

    # ── 管理員 ─────────────────────────────────────────────────────

    async def _execute_add_points(
        self,
        interaction: discord.Interaction,
        target: discord.Member,
        amount: int,
        reason: str,
        from_select: bool = False,
    ):
        try:
            with get_conn() as conn:
                ensure_points_tables(conn)
                begin_write(conn)
                before = get_balance(conn, interaction.guild.id, target.id)
                after = change_points(
                    conn,
                    interaction.guild.id,
                    target.id,
                    amount,
                    reason,
                    interaction.user.id,
                )
                conn.commit()
        except ValueError as e:
            if from_select:
                await interaction.response.edit_message(content=f"❌ 加分失敗：{e}", view=None)
            else:
                await interaction.response.send_message(f"❌ 加分失敗：{e}", ephemeral=True)
            return

        embed = _build_add_points_embed(
            target_mention=target.mention,
            amount=amount,
            before=before,
            after=after,
            reason=reason,
            handler_mention=interaction.user.mention,
        )

        if from_select:
            await interaction.response.edit_message(content=f"✅ 已完成加分", view=None)
            if interaction.channel:
                await interaction.channel.send(embed=embed)
        else:
            await interaction.response.send_message(embed=embed, ephemeral=False)

    @app_commands.command(name="加積分", description="增加成員積分並公開發送通知（管理員專用）")
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(
        成員="要增加積分的成員",
        數量="增加的積分數量",
        原因="（可選）直接填寫原因；留空則跳出原因選單",
    )
    @is_bot_admin()
    async def add_points(
        self,
        interaction: discord.Interaction,
        成員: discord.Member,
        數量: app_commands.Range[int, 1, MAX_AMOUNT],
        原因: str = None,
    ):
        if not interaction.guild:
            return
        if 成員.bot:
            await interaction.response.send_message(f"❌ 不能調整機器人的餘額。", ephemeral=True)
            return

        if 原因 and 原因.strip():
            await self._execute_add_points(
                interaction=interaction,
                target=成員,
                amount=數量,
                reason=原因.strip(),
                from_select=False,
            )
            return

        pending = {
            "operator_id": interaction.user.id,
            "target": 成員,
            "amount": 數量,
        }
        await interaction.response.send_message(
            "請選擇加分原因：",
            view=AddReasonView(self, pending),
            ephemeral=True,
        )

    @app_commands.command(name="扣積分", description="扣除成員積分並公開發送通知（管理員專用）")
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(
        成員="要扣除積分的成員",
        數量="扣除的積分數量",
        原因="扣除積分的原因",
    )
    @is_bot_admin()
    async def remove_points(
        self,
        interaction: discord.Interaction,
        成員: discord.Member,
        數量: app_commands.Range[int, 1, MAX_AMOUNT],
        原因: str,
    ):
        if not interaction.guild:
            return
        if 成員.bot:
            await interaction.response.send_message(f"❌ 不能調整機器人的餘額。", ephemeral=True)
            return

        clean_reason = 原因.strip()
        try:
            with get_conn() as conn:
                ensure_points_tables(conn)
                begin_write(conn)
                before = get_balance(conn, interaction.guild.id, 成員.id)
                after = change_points(
                    conn,
                    interaction.guild.id,
                    成員.id,
                    -數量,
                    clean_reason,
                    interaction.user.id,
                )
                conn.commit()
        except ValueError as e:
            await interaction.response.send_message(f"❌ 扣分失敗：{e}", ephemeral=True)
            return

        embed = _build_remove_points_embed(
            target_mention=成員.mention,
            amount=數量,
            before=before,
            after=after,
            reason=clean_reason,
            handler_mention=interaction.user.mention,
        )
        await interaction.response.send_message(embed=embed, ephemeral=False)

    @app_commands.command(name="積分紀錄", description="查看成員最近的積分變動紀錄（管理員專用）")
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(成員="要查詢紀錄的成員")
    @is_bot_admin()
    async def points_log(self, interaction: discord.Interaction, 成員: discord.Member):
        if not interaction.guild:
            return
        with get_conn() as conn:
            cname, _sym = get_currency(conn, interaction.guild.id)
            rows = conn.execute(
                """
                SELECT delta, balance_after, reason, operator_id, created_at FROM points_log
                WHERE guild_id = ? AND user_id = ? ORDER BY id DESC LIMIT 15
                """,
                (interaction.guild.id, 成員.id),
            ).fetchall()
        if not rows:
            await interaction.response.send_message(f"❌ {成員.mention} 還沒有任何{cname}紀錄。", ephemeral=True)
            return
        lines = []
        for delta, after, reason, op_id, created in rows:
            sign = f"+{delta}" if delta >= 0 else str(delta)
            op = f"<@{op_id}>" if op_id else "系統"
            lines.append(f"`{created}` **`{sign}`** → `{after}` · {reason or '（無原因）'} · {op}")
        embed = discord.Embed(
            title=f"📜 {成員.display_name} 的{cname}紀錄（最近 15 筆）",
            description="\n".join(lines),
            color=discord.Color.from_str(DEFAULT_EMBED_COLOR),
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="兌換品項", description="上架、修改或下架兌換商店的品項（管理員專用）")
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(
        操作方式="上架新品項、修改既有品項或下架",
        名稱="品項名稱",
        價格="（上架必填）需要多少積分",
        庫存="（可選）可兌換的份數，填 0 代表不限",
        說明="（可選）顯示在商店裡的說明",
        身分組="（可選）兌換後自動給的身分組",
    )
    @app_commands.choices(操作方式=[
        app_commands.Choice(name="🆕 上架", value="add"),
        app_commands.Choice(name="✏️ 修改", value="edit"),
        app_commands.Choice(name="🗑️ 下架", value="remove"),
    ])
    @is_bot_admin()
    async def manage_item(
        self,
        interaction: discord.Interaction,
        操作方式: app_commands.Choice[str],
        名稱: str,
        價格: app_commands.Range[int, 1, MAX_AMOUNT] = None,
        庫存: app_commands.Range[int, 0, 100_000] = None,
        說明: str = None,
        身分組: discord.Role = None,
    ):
        if not interaction.guild:
            return
        gid = interaction.guild.id
        name = 名稱.strip()[:50]
        if not name:
            await interaction.response.send_message(f"❌ 品項名稱不能是空的。", ephemeral=True)
            return
        with get_conn() as conn:
            ensure_points_tables(conn)
            item = get_item(conn, gid, name)
            sym = get_symbol(conn, gid)
            if 操作方式.value == "add":
                if item and item[6]:
                    await interaction.response.send_message(f"❌ 已經有 **{name}** 了，要改請用「修改」。", ephemeral=True)
                    return
                if 價格 is None:
                    await interaction.response.send_message(f"❌ 上架需要填價格。", ephemeral=True)
                    return
                stock = None if not 庫存 else 庫存
                conn.execute(
                    """
                    INSERT INTO points_shop (guild_id, name, price, stock, description, role_id, active)
                    VALUES (?, ?, ?, ?, ?, ?, 1)
                    ON CONFLICT(guild_id, name) DO UPDATE SET
                        price = excluded.price, stock = excluded.stock, description = excluded.description,
                        role_id = excluded.role_id, active = 1
                    """,
                    (gid, name, 價格, stock, 說明, 身分組.id if 身分組 else None),
                )
                msg = f"✅ 已上架 **{name}**：`{價格}` {sym} · 庫存 {_fmt_stock(stock)}"
            elif 操作方式.value == "edit":
                if not item or not item[6]:
                    await interaction.response.send_message(f"❌ 找不到上架中的 **{name}**。", ephemeral=True)
                    return
                if 價格 is not None:
                    conn.execute("UPDATE points_shop SET price = ? WHERE id = ?", (價格, item[0]))
                if 庫存 is not None:
                    conn.execute("UPDATE points_shop SET stock = ? WHERE id = ?", (None if 庫存 == 0 else 庫存, item[0]))
                if 說明 is not None:
                    conn.execute("UPDATE points_shop SET description = ? WHERE id = ?", (說明, item[0]))
                if 身分組 is not None:
                    conn.execute("UPDATE points_shop SET role_id = ? WHERE id = ?", (身分組.id, item[0]))
                msg = f"✅ 已修改 **{name}**。"
            else:
                if not item or not item[6]:
                    await interaction.response.send_message(f"❌ 找不到上架中的 **{name}**。", ephemeral=True)
                    return
                conn.execute("UPDATE points_shop SET active = 0 WHERE id = ?", (item[0],))
                msg = f"✅ 已下架 **{name}**（之前的兌換單不受影響）。"
            conn.commit()
        await interaction.response.send_message(msg, ephemeral=True)

    @manage_item.autocomplete("名稱")
    async def _manage_name_autocomplete(self, interaction: discord.Interaction, current: str):
        return await self._item_autocomplete(interaction, current)

    @app_commands.command(name="兌換處理", description="把兌換單標記為已發放，或退回積分（管理員專用）")
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(編號="兌換單編號（兌換通知上的 #數字）", 處理方式="發放完成或退回")
    @app_commands.choices(處理方式=[
        app_commands.Choice(name="✅ 已發放", value="done"),
        app_commands.Choice(name="↩️ 退回（積分還給成員）", value="refund"),
    ])
    @is_bot_admin()
    async def handle_redemption(self, interaction: discord.Interaction, 編號: int, 處理方式: app_commands.Choice[str]):
        if not interaction.guild:
            return
        refund = 處理方式.value == "refund"
        try:
            with get_conn() as conn:
                ensure_points_tables(conn)
                uid, item, qty, cost = settle_redemption(conn, interaction.guild.id, 編號, refund, interaction.user.id)
                conn.commit()
                sym = get_symbol(conn, interaction.guild.id)
        except ValueError as e:
            await interaction.response.send_message(f"❌ {e}", ephemeral=True)
            return
        if refund:
            text = f"✅ 兌換單 **#{編號}** 已退回：<@{uid}> 的 `{cost}` {sym} 已還回（{item} ×{qty}）。"
        else:
            text = f"✅ 兌換單 **#{編號}** 已標記發放：<@{uid}> 的 {item} ×{qty}。"
        await interaction.response.send_message(text)

    @app_commands.command(name="兌換紀錄", description="查看待處理或最近的兌換單（管理員專用）")
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(範圍="只看待處理，或看最近全部")
    @app_commands.choices(範圍=[
        app_commands.Choice(name="⏳ 待處理", value="pending"),
        app_commands.Choice(name="📜 最近全部", value="all"),
    ])
    @is_bot_admin()
    async def list_redemptions(self, interaction: discord.Interaction, 範圍: app_commands.Choice[str] = None):
        if not interaction.guild:
            return
        only_pending = 範圍 is None or 範圍.value == "pending"
        sql = """
            SELECT id, user_id, item_name, quantity, cost, status, created_at FROM points_redemptions
            WHERE guild_id = ? {cond} ORDER BY id DESC LIMIT 20
        """.format(cond="AND status = 'pending'" if only_pending else "")
        with get_conn() as conn:
            ensure_points_tables(conn)
            rows = conn.execute(sql, (interaction.guild.id,)).fetchall()
            sym = get_symbol(conn, interaction.guild.id)
        if not rows:
            await interaction.response.send_message(
                f"✅ 目前沒有待處理的兌換單。" if only_pending else f"❌ 還沒有任何兌換單。",
                ephemeral=True,
            )
            return
        status_text = {"pending": "⏳ 待處理", "done": "✅ 已發放", "refunded": "↩️ 已退回"}
        lines = [
            f"**#{rid}** <@{uid}> · {item} ×{qty} · `{cost}` {sym} · {status_text.get(st, st)} · `{created}`"
            for rid, uid, item, qty, cost, st, created in rows
        ]
        embed = discord.Embed(
            title="🧾 兌換單（待處理）" if only_pending else "🧾 兌換單（最近 20 筆）",
            description="\n".join(lines),
            color=discord.Color.from_str(DEFAULT_EMBED_COLOR),
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="兌換通知頻道", description="設定有人兌換時通知管理員的頻道（管理員專用）")
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(頻道="要發送兌換通知的頻道（不填則關閉通知）")
    @is_bot_admin()
    async def set_notify_channel(self, interaction: discord.Interaction, 頻道: discord.TextChannel = None):
        if not interaction.guild:
            return
        with get_conn() as conn:
            ensure_points_tables(conn)
            conn.execute(
                """
                INSERT INTO points_settings (guild_id, notify_channel_id) VALUES (?, ?)
                ON CONFLICT(guild_id) DO UPDATE SET notify_channel_id = excluded.notify_channel_id
                """,
                (interaction.guild.id, 頻道.id if 頻道 else None),
            )
            conn.commit()
        if 頻道:
            await interaction.response.send_message(f"✅ 之後有人兌換會通知到 {頻道.mention}。", ephemeral=True)
        else:
            await interaction.response.send_message(f"✅ 已關閉兌換通知。", ephemeral=True)

    @app_commands.command(name="貨幣設定", description="自訂貨幣的名稱與顯示符號（管理員專用）")
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(
        名稱="貨幣名稱，例如：海潮幣（不填則維持現在的名稱）",
        符號="（可選）數字後面顯示的符號或表情，例如：🐚（不填則直接顯示名稱）",
        恢復預設="（可選）選「是」把名稱與符號都改回「積分」",
    )
    @is_bot_admin()
    async def set_currency(
        self,
        interaction: discord.Interaction,
        名稱: app_commands.Range[str, 1, 20] = None,
        符號: app_commands.Range[str, 1, 60] = None,
        恢復預設: bool = False,
    ):
        if not interaction.guild:
            return
        gid = interaction.guild.id
        with get_conn() as conn:
            ensure_points_tables(conn)
            conn.execute("INSERT OR IGNORE INTO points_settings (guild_id) VALUES (?)", (gid,))
            if 恢復預設:
                conn.execute("UPDATE points_settings SET currency_name = NULL, symbol = NULL WHERE guild_id = ?", (gid,))
            else:
                if 名稱 is not None and 名稱.strip():
                    conn.execute("UPDATE points_settings SET currency_name = ? WHERE guild_id = ?", (名稱.strip(), gid))
                if 符號 is not None and 符號.strip():
                    conn.execute("UPDATE points_settings SET symbol = ? WHERE guild_id = ?", (符號.strip(), gid))
            conn.commit()
            cname, unit = get_currency(conn, gid)
        await interaction.response.send_message(
            f"✅ 貨幣名稱：**{cname}**，顯示範例：`100` {unit}", ephemeral=True
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(PointsCog(bot))

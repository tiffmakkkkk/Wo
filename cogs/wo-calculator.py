import ast
import math
import operator
import discord
from discord import app_commands
from discord.ext import commands
from database import DEFAULT_EMBED_COLOR

TICK_EMOJI = "<a:rivory_tick:1580161845518536824>"
CROSS_EMOJI = "<a:rivory_cross:1580161520191672433>"

_ALLOWED_OPERATORS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
}


def _safe_eval_expr(expr: str) -> float | int:
    cleaned = (
        expr.strip()
        .replace("＋", "+")
        .replace("－", "-")
        .replace("×", "*")
        .replace("＊", "*")
        .replace("÷", "/")
        .replace("／", "/")
        .replace("（", "(")
        .replace("）", ")")
    )
    if not cleaned or len(cleaned) > 120:
        raise ValueError("算式長度無效（需為 1 至 120 個字元）")

    try:
        node = ast.parse(cleaned, mode="eval").body
    except SyntaxError as exc:
        raise ValueError("算式格式不正確，請檢查數字與符號") from exc

    def _eval(n):
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)) and not isinstance(n.value, bool):
            val = float(n.value)
            if not math.isfinite(val):
                raise ValueError("數值超出有效範圍")
            return n.value
        if isinstance(n, ast.BinOp) and type(n.op) in _ALLOWED_OPERATORS:
            left = _eval(n.left)
            right = _eval(n.right)
            if type(n.op) in (ast.Div, ast.FloorDiv, ast.Mod) and right == 0:
                raise ZeroDivisionError("除數不能為 0")
            res = _ALLOWED_OPERATORS[type(n.op)](left, right)
            if not math.isfinite(res):
                raise OverflowError("計算結果超出數值範圍")
            return res
        if isinstance(n, ast.UnaryOp) and type(n.op) in _ALLOWED_OPERATORS:
            res = _ALLOWED_OPERATORS[type(n.op)](_eval(n.operand))
            if not math.isfinite(res):
                raise OverflowError("計算結果超出數值範圍")
            return res
        raise ValueError("僅支援數字與 + 加、- 減、* 乘、/ 除、//、% 運算")

    result = _eval(node)
    if not math.isfinite(float(result)):
        raise OverflowError("計算結果超出數值範圍")
    return result


def _format_number(val: float | int) -> str:
    if abs(float(val)) < 1e-12:
        return "0"
    if isinstance(val, float):
        if val.is_integer() and abs(val) < 1e15:
            return f"{int(val):,}"
        formatted = f"{round(val, 8):,}".rstrip("0").rstrip(".")
        return "0" if formatted in ("-0", "") else formatted
    return f"{val:,}"


class CalculatorCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="計算", description="進行四則運算（支援 + 加、- 減、* 乘、/ 除）")
    @app_commands.describe(
        算式="直接輸入四則算式（例如：125 + 375 * 2 或 (100 - 25) / 5）",
        第一個數字="（可選，若不用算式欄位）第一個數字",
        符號="（可選，若不用算式欄位）選擇 + 加、- 減、* 乘、/ 除",
        第二個數字="（可選，若不用算式欄位）第二個數字",
    )
    @app_commands.choices(
        符號=[
            app_commands.Choice(name="+ 加", value="+"),
            app_commands.Choice(name="- 減", value="-"),
            app_commands.Choice(name="* 乘", value="*"),
            app_commands.Choice(name="/ 除", value="/"),
        ]
    )
    async def calculate(
        self,
        interaction: discord.Interaction,
        算式: str = None,
        第一個數字: float = None,
        符號: app_commands.Choice[str] = None,
        第二個數字: float = None,
    ):
        if 算式 and 算式.strip():
            raw_expr = 算式.strip()
        elif 第一個數字 is not None and 符號 is not None and 第二個數字 is not None:
            raw_expr = f"{_format_number(第一個數字).replace(',', '')} {符號.value} {_format_number(第二個數字).replace(',', '')}"
        else:
            await interaction.response.send_message(
                f"{CROSS_EMOJI} 請輸入「`算式`」（例如 `12 + 34 * 2`），或完整填寫「`第一個數字` + `符號` + `第二個數字`」。",
                ephemeral=True,
            )
            return

        try:
            result = _safe_eval_expr(raw_expr)
        except ZeroDivisionError:
            await interaction.response.send_message(f"{CROSS_EMOJI} 計算錯誤：除數不能為 `0`。", ephemeral=True)
            return
        except (ValueError, OverflowError) as e:
            await interaction.response.send_message(f"{CROSS_EMOJI} 計算錯誤：{e}", ephemeral=True)
            return

        display_expr = raw_expr.replace("*", "×").replace("/", "÷")
        embed = discord.Embed(
            title="🧮 計算結果",
            description=f"算式：`{display_expr}`\n結果：**`{_format_number(result)}`**",
            color=discord.Color.from_str(DEFAULT_EMBED_COLOR),
        )
        await interaction.response.send_message(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(CalculatorCog(bot))
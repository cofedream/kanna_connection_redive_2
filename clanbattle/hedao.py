"""合刀伤害 / 补偿刀时长计算。

两名玩家合作击破一个 BOSS 时，后出的一刀能拿到多长的补偿刀，取决于
BOSS 还剩多少血、这一刀本身能打多少伤害。参考 HoshinoBot 的
pcrclanbattle/hedao.py，这里只做纯计算，不依赖 hoshino，方便单元测试。

约定：伤害与剩余血量使用同一单位（都按原始血量，或都按“万”）；公式本身
与单位无关。补偿刀时长与 clanbattle.model.estimate_carry_seconds 的合刀分支
是同一个公式：

    击杀用时 = 90 * 击杀前剩余血量 / 后出刀总伤害
    补偿刀时长 = (90 - 击杀用时) + 20 = 110 - 90 * 剩余血量 / 后出刀伤害

20 秒是击破 BOSS 的固定奖励；上限 90 秒。游戏内返秒取整数，所以这里也按
110 - floor(90 * 剩余血量 / 后出刀伤害) 输出整数秒。

只给 BOSS 血量时，反推 n 刀收尾满补所需的最低每刀伤害：
    x = ceil(90 * BOSS血量 / (90n - 69 - 0.00001))
0.00001 是参考计算器让 ceil 能取到 90 的偏移，与 pcr_calculator_plus 一致。
"""

import math
import re
from dataclasses import dataclass
from fractions import Fraction
from typing import Optional

BATTLE_SECONDS = 90
CARRY_BONUS_SECONDS = 20
MAX_CARRY_SECONDS = 90
FULL_CARRY_MAX_KNIVES = 4
EPSILON = 1e-9
DELTA = Fraction(1, 100000)

_AMOUNT_RE = re.compile(r"^([0-9]+(?:\.[0-9]+)?)([万wW]?)$")


class HedaoError(ValueError):
    """输入无法计算合刀收益。"""


@dataclass(frozen=True)
class HedaoOrder:
    """一种出刀顺序的计算结果。"""

    first: int  # 先出刀的编号（1/2）
    second: int  # 后出刀的编号（1/2）
    first_damage: float
    second_damage: float
    first_dealt: float
    second_dealt: float
    hp_after_first: float
    remaining_after_second: float
    first_overflow: float
    second_overflow: float
    carry_seconds: Optional[float]  # 后出刀击破时能拿到的补偿刀时长
    carry_capped: bool
    first_solo: bool  # 先出刀已经单独击破


@dataclass(frozen=True)
class HedaoResult:
    damage1: float
    damage2: float
    rest_hp: float
    killable: bool
    shortfall: float
    order_1: HedaoOrder  # 刀1先出
    order_2: HedaoOrder  # 刀2先出


def parse_amount(text: str) -> float:
    """把指令参数解析成数值，支持 50、50.5w、50万 和 12,000,000 等写法。"""
    token = text.strip().replace(",", "")
    match = _AMOUNT_RE.fullmatch(token)
    if not match:
        raise HedaoError(f"“{text}”不是有效的数字，请检查后重试")
    value = float(match.group(1))
    if match.group(2):
        value *= 10000
    if not math.isfinite(value):
        raise HedaoError(f"“{text}”超出可计算范围")
    return value


def estimate_carry_seconds(hp: float, raw_damage: float) -> int:
    """合刀返秒：110 - floor(90 * 击杀前血量 / 后出刀伤害)，上限 90 秒。

    与 clanbattle.model.estimate_carry_seconds 在 start_time == battle_time == 90
    时的合刀分支一致，只是这里的血量/伤害允许是浮点数。
    """
    elapsed = math.floor(round(BATTLE_SECONDS * hp / raw_damage, 9))
    return min(
        MAX_CARRY_SECONDS,
        BATTLE_SECONDS + CARRY_BONUS_SECONDS - elapsed,
    )


def _evaluate(
    first: int,
    second: int,
    first_damage: float,
    second_damage: float,
    rest_hp: float,
) -> HedaoOrder:
    first_dealt = min(first_damage, rest_hp)
    hp_after_first = max(rest_hp - first_dealt, 0.0)
    first_solo = hp_after_first <= EPSILON

    if first_solo:
        # 先出刀已经击破，后出刀没有出场机会。
        return HedaoOrder(
            first=first,
            second=second,
            first_damage=first_damage,
            second_damage=second_damage,
            first_dealt=first_dealt,
            second_dealt=0.0,
            hp_after_first=0.0,
            remaining_after_second=0.0,
            first_overflow=max(first_damage - first_dealt, 0.0),
            second_overflow=0.0,
            carry_seconds=None,
            carry_capped=False,
            first_solo=True,
        )

    second_dealt = min(second_damage, hp_after_first)
    remaining_after_second = max(hp_after_first - second_dealt, 0.0)
    kills = remaining_after_second <= EPSILON

    carry_seconds = None
    carry_capped = False
    if kills:
        # 后出刀击破：与监控播报的返秒使用同一个公式。
        carry_seconds = estimate_carry_seconds(hp_after_first, second_damage)
        carry_capped = carry_seconds >= MAX_CARRY_SECONDS

    return HedaoOrder(
        first=first,
        second=second,
        first_damage=first_damage,
        second_damage=second_damage,
        first_dealt=first_dealt,
        second_dealt=second_dealt,
        hp_after_first=hp_after_first,
        remaining_after_second=remaining_after_second,
        first_overflow=0.0,
        second_overflow=max(second_damage - second_dealt, 0.0),
        carry_seconds=carry_seconds,
        carry_capped=carry_capped,
        first_solo=False,
    )


def calculate_hedao(damage1: float, damage2: float, rest_hp: float) -> HedaoResult:
    """计算两种出刀顺序的伤害分配与补偿刀时长。"""
    if damage1 <= 0 or damage2 <= 0:
        raise HedaoError("两刀伤害都要大于 0")
    if rest_hp <= 0:
        raise HedaoError("BOSS 剩余血量要大于 0")

    total = damage1 + damage2
    killable = total + EPSILON >= rest_hp
    return HedaoResult(
        damage1=damage1,
        damage2=damage2,
        rest_hp=rest_hp,
        killable=killable,
        shortfall=max(rest_hp - total, 0.0),
        order_1=_evaluate(1, 2, damage1, damage2, rest_hp),
        order_2=_evaluate(2, 1, damage2, damage1, rest_hp),
    )


def full_carry_damage(boss_hp: float, knives: int) -> int:
    """n 刀收尾满补时，每刀所需的最低伤害。

    假设 n 刀每刀伤害都是 x，前 n-1 刀垫刀，第 n 刀收尾。与参考计算器
    一致，按 89 + DELTA 求解：
        89 + δ = 110 - 90 * (B - (n-1)x) / x
        x = 90B / (90n - 69 - δ)
    """
    if boss_hp <= 0:
        raise HedaoError("BOSS 血量要大于 0")
    if knives < 1:
        raise HedaoError("刀数至少为 1")
    denominator = Fraction(90 * knives - 69) - DELTA
    return math.ceil(Fraction(90) * Fraction(str(boss_hp)) / denominator)


def full_carry_after_first(boss_hp: float, first_damage: float) -> int:
    """已知一刀先出时，后出刀满补所需的最低伤害。"""
    remaining = Fraction(str(boss_hp)) - Fraction(str(first_damage))
    return math.ceil(Fraction(90) * remaining / (Fraction(21) - DELTA))


def full_carry_before_second(boss_hp: float, second_damage: float) -> int:
    """已知一刀后出时，先出刀满补所需的最低伤害。"""
    return math.ceil(
        Fraction(str(boss_hp))
        - Fraction(str(second_damage)) * (Fraction(21) - DELTA) / 90
    )


def solo_carry_seconds(boss_hp: float, damage: float) -> int:
    """已知一刀单独击破 BOSS 时能拿到的补偿秒数。"""
    value = (
        Fraction(110)
        - Fraction(90) * Fraction(str(boss_hp)) / Fraction(str(damage))
    )
    return min(MAX_CARRY_SECONDS, math.ceil(value))


def parse_hedao_args(args) -> HedaoResult:
    """按指令顺序解析三个参数：BOSS 血量、刀 1 伤害、刀 2 伤害。"""
    if len(args) != 3:
        raise HedaoError("请输入：合刀 BOSS血量 刀1伤害 刀2伤害")
    rest_hp, damage1, damage2 = (parse_amount(arg) for arg in args)
    return calculate_hedao(damage1, damage2, rest_hp)


def _trim(value: float, digits: int = 2) -> str:
    text = f"{value:.{digits}f}".rstrip("0").rstrip(".")
    return text or "0"


def format_amount(value: float) -> str:
    """整数万简写为 4w，其余按数值显示，避免长串 0。"""
    if value >= 10000 and value % 10000 == 0:
        return f"{int(value / 10000)}w"
    return _trim(value)


def format_seconds(value: float) -> str:
    return f"{_trim(value)}s"


def _order_text(order: HedaoOrder) -> str:
    first = format_amount(order.first_damage)
    second = format_amount(order.second_damage)
    if order.first_solo:
        return f"若[{first}]先出，直接击破，无需[{second}]出场"
    return (
        f"若[{first}]先出，[{second}]后出，"
        f"补偿{format_seconds(order.carry_seconds)}"
    )


def _recommend(result: HedaoResult) -> str:
    valid = [
        order
        for order in (result.order_1, result.order_2)
        if order.carry_seconds is not None
    ]
    if not valid:
        return "推荐：任意一刀都能直接击破，不需要合刀"
    if len(valid) == 1:
        order = valid[0]
        return (
            f"推荐：[{format_amount(order.first_damage)}]先出，"
            f"[{format_amount(order.second_damage)}]可获"
            f"{format_seconds(order.carry_seconds)}补偿"
        )

    first, second = valid
    if abs(first.carry_seconds - second.carry_seconds) <= EPSILON:
        return (
            "推荐：两种顺序均可，后出刀补偿"
            f"{format_seconds(first.carry_seconds)}"
        )
    better = first if first.carry_seconds > second.carry_seconds else second
    return (
        f"推荐：[{format_amount(better.first_damage)}]先出，"
        f"[{format_amount(better.second_damage)}]可获"
        f"{format_seconds(better.carry_seconds)}补偿"
    )


def format_hedao_reply(result: HedaoResult) -> str:
    lines = [
        f"boss血量={format_amount(result.rest_hp)}",
        f"对boss伤害={format_amount(result.damage1)} | "
        f"{format_amount(result.damage2)}",
    ]
    if not result.killable:
        lines.append(
            f"两刀合计{format_amount(result.damage1 + result.damage2)}，"
            f"还差{format_amount(result.shortfall)}，打不死"
        )
        return "\n".join(lines)

    lines.append(_order_text(result.order_1))
    lines.append(_order_text(result.order_2))
    lines.append(_recommend(result))
    return "\n".join(lines)


def format_full_carry_table(boss_hp: float) -> str:
    """只给 BOSS 血量时，列出 1～4 刀满补所需的最低每刀伤害。"""
    if boss_hp <= 0:
        raise HedaoError("BOSS 血量要大于 0")
    lines = [
        f"boss血量={format_amount(boss_hp)}",
        "刀数 / 满补所需伤害",
    ]
    for knives in range(1, FULL_CARRY_MAX_KNIVES + 1):
        lines.append(
            f"{knives}刀 \t {full_carry_damage(boss_hp, knives)}"
        )
    return "\n".join(lines)


def format_full_carry_pair(boss_hp: float, damage: float) -> str:
    """已知 BOSS 血量和一刀伤害时，算另一刀满补所需伤害。"""
    if boss_hp <= 0:
        raise HedaoError("BOSS 血量要大于 0")
    if damage <= 0:
        raise HedaoError("对 BOSS 伤害要大于 0")

    lines = [
        f"boss血量={format_amount(boss_hp)}",
        f"对boss伤害={format_amount(damage)}",
    ]
    if boss_hp > damage:
        after = full_carry_after_first(boss_hp, damage)
        before = full_carry_before_second(boss_hp, damage)
        if after >= boss_hp:
            lines.append(
                f"若{format_amount(damage)}先出，后出刀需{after}伤害"
                f"（高于boss血量）才能满补"
            )
        else:
            lines.append(
                f"若{format_amount(damage)}先出，后出刀需{after}伤害可满补"
            )
        lines.append(
            f"若{format_amount(damage)}后出，先出刀需{before}伤害可满补"
        )
    else:
        carry = solo_carry_seconds(boss_hp, damage)
        lines.append(f"补偿{carry}s")
        if carry < MAX_CARRY_SECONDS:
            pad = full_carry_before_second(boss_hp, damage)
            lines.append(f"垫入{pad}伤害可满补")
    return "\n".join(lines)


def parse_hedao_command(args) -> str:
    """合刀指令入口：1 参数查满补表，2 参数查另一刀，3 参数算两刀合刀。"""
    if len(args) == 1:
        return format_full_carry_table(parse_amount(args[0]))
    if len(args) == 2:
        return format_full_carry_pair(
            parse_amount(args[0]), parse_amount(args[1])
        )
    if len(args) == 3:
        return format_hedao_reply(parse_hedao_args(args))
    raise HedaoError("请输入：合刀 BOSS血量 [刀伤害] [刀1伤害 刀2伤害]")

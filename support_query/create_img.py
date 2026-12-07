from io import BytesIO
import itertools
from typing import List, Tuple, Union
from PIL import Image, ImageDraw, ImageFont
from dataclasses import dataclass

import httpx
from loguru import logger

from ..database.models import PlayerUnit, SupportUnit
from .support_cache import SLOT_COUNT, as_list, is_valid_position
from .support_slot import CACHE_SLOT_MODE, MODE_TITLES
from ..basedata import FilePath, FontPath

try:  # 画图逻辑要能在没有 bot 的环境里单测；真正缺依赖时在调用处报错
    from hoshino.modules.priconne.chara import fromid
except ImportError:  # pragma: no cover - 只在裸环境触发
    fromid = None

import math

font_cn_path = str(FontPath.pcr_font.value)
res_path = FilePath.img.value / "support_query"

IMAGE_WIDTH = 593
IMAGE_HEIGHT = 788

star_list = [
    Image.open(res_path / "16px-星星.png").convert("RGBA"),
    Image.open(res_path / "16px-星星6.png").convert("RGBA"),
    Image.open(res_path / "16px-星星蓝.png").convert("RGBA"),
    Image.open(res_path / "16px-星星无.png").convert("RGBA"),
]

ex_star_list = [
    Image.open(res_path / "ex_star_white.png").convert("RGBA"),
    Image.open(res_path / "ex_star_grey.png").convert("RGBA"),
    Image.open(res_path / "ex_star_blue.png").convert("RGBA"),
    Image.open(res_path / "ex_star_red.png").convert("RGBA"),
]


def get_ex_equip_max_star(equipment_id: int) -> int:
    rank = equipment_id % 1000 // 100
    return rank + 2 if rank < 3 else 5


@dataclass
class TextImageInfo:
    w: int
    h: int
    base_x: int
    base_y: int
    text: str


async def draw_star(
    im: Image.Image, battle_star: int, star: int, size: int, x: int, y: int
):
    start1 = star_list[0].resize((size, size), Image.LANCZOS)
    if star == 6:
        start2 = start1
        start3 = star_list[1].resize((size * 12 // 10, size * 12 // 10), Image.LANCZOS)
        im.paste(start3, (x + 6 * size, y - size // 10), mask=start3)
    elif battle_star:
        start2 = star_list[2].resize((size, size), Image.LANCZOS)
    else:
        start2 = star_list[3].resize((size, size), Image.LANCZOS)
        battle_star = star

    for i in range(1, 5 + 1):
        draw_star = start1 if i <= battle_star else start2
        im.paste(draw_star, (x + i * size, y), mask=draw_star)


async def draw_ex_equip_star(
    im: Image.Image, max_star: int, star: int, width: int, x: int, y: int
) -> Image.Image:
    height = width * 37 // 27
    for i in range(1, star + 1):
        draw_star = (
            ex_star_list[2].resize((width, height), Image.LANCZOS)
            if i <= 3
            else ex_star_list[3].resize((width, height), Image.LANCZOS)
        )
        im.paste(draw_star, (x + i * width, y), mask=draw_star)

    for i in range(star + 1, max_star + 1):
        draw_star = (
            ex_star_list[1].resize((width, height), Image.LANCZOS)
            if i <= 3
            else ex_star_list[0].resize((width, height), Image.LANCZOS)
        )
        im.paste(draw_star, (x + i * width, y), mask=draw_star)


async def get_ex_equipment_img(equipment_id, size) -> Image.Image:

    if not equipment_id:
        image = Image.open(res_path / "unknown.png")

    else:
        path = res_path / "ex_equipment" / f"{equipment_id}.png"
        if path.exists():
            image = Image.open(path)
        else:
            async with httpx.AsyncClient() as client:
                response = await client.get(
                    f"https://pcredivewiki.tw/static/images/equipment/icon_equipment_{equipment_id}.png"
                )
                response.raise_for_status()
                image = Image.open(BytesIO(response.content))
                image.save(path)

    return image.resize((size, size), Image.LANCZOS).convert("RGBA")


def _chara_fromid(*args, **kwargs):
    """角色头像/名字的唯一入口；没装 hoshino 时给出可读错误。"""
    if fromid is None:
        raise RuntimeError("缺少 hoshino 角色模块，无法渲染角色信息")
    return fromid(*args, **kwargs)


async def load_unit_icon(info: Union[PlayerUnit, SupportUnit], size: int) -> Image.Image:
    """角色头像；取不到就用本地占位图，绝不因为一张图把整条指令打断。

    ``hoshino.Chara.get_icon`` 在没有本地缓存时会去 redive.estertion.win 下载，
    超时（代理/网络不通）后它会回落到 ``icon_unit_100031.png``（未知角色占位），
    而这张图并不一定在 res 里——直接 open 就是 FileNotFoundError，把已经成功的
    换支援/查 box 整体判成失败。

    这里只兜住「画不出来」这一层：素材从哪来是 bot 那边的事（hoshino 的
    ``download_chara_icon``），插件不自己下载图片。
    """
    try:
        res = await _chara_fromid(info.unit_id).get_icon(info.rarity)
        image = Image.open(res.path).convert("RGBA")
    except Exception as e:
        logger.warning(f"角色 {getattr(info, 'unit_id', '?')} 头像不可用，改用占位图：{e}")
        image = Image.open(res_path / "unknown.png").convert("RGBA")
    return image.resize((size, size), Image.LANCZOS)


async def draw_unit_img(
    info: Union[PlayerUnit, SupportUnit],
    font: ImageFont.ImageFont,
    icon_size: int,
    font_color: Tuple[int, int, int, int],
) -> Image.Image:
    from ..util.tools import cut_str, get_font_size

    im = Image.open(res_path / "pcr_unit.png").convert("RGBA")

    icon = await load_unit_icon(info, icon_size)

    im.paste(icon, (220, 71), mask=icon)
    await draw_star(im, info.battle_rarity, info.rarity, 25, 195, 200)

    draw = ImageDraw.Draw(im)
    info.unique_level = str(info.unique_level) if info.unique_level != -1 else "未装备"
    if info.unique_level2 != -1:
        info.unique_level += f" / {info.unique_level2}"
    try:
        special_attribute = cut_str(f"{info.love_level}级", 20)
    except Exception:
        special_attribute = cut_str(info.special_attribute, 20)
    text = "好感加成：" + "\n                    ".join(special_attribute)
    for text_info in [
        TextImageInfo(*get_font_size(font, info.name), 320, 320, info.name),
        TextImageInfo(*get_font_size(font, str(info.level)), 320, 368, str(info.level)),
        TextImageInfo(*get_font_size(font, str(info.rank)), 320, 464, str(info.rank)),
        TextImageInfo(
            *get_font_size(font, info.unique_level), 320, 416, info.unique_level
        ),
        TextImageInfo(
            *get_font_size(font, str(info.union_burst)), 555, 320, str(info.union_burst)
        ),
        TextImageInfo(*get_font_size(font, str(info.ex)), 555, 464, str(info.ex)),
        TextImageInfo(
            *get_font_size(font, str(info.main_1)), 555, 368, str(info.main_1)
        ),
        TextImageInfo(
            *get_font_size(font, str(info.main_2)), 555, 416, str(info.main_2)
        ),
        TextImageInfo(0, 0, 72, 720, text),
    ]:
        draw.text(
            (text_info.base_x - text_info.w, text_info.base_y - text_info.h),
            text_info.text,
            font_color,
            font,
        )

    for index, equip in enumerate(
        [
            info.equip_1,
            info.equip_2,
            info.equip_3,
            info.equip_4,
            info.equip_5,
            info.equip_6,
        ]
    ):
        i = index % 2
        if equip.isdigit():
            await draw_star(im, 0, int(equip), 18, 95 + i * 370, 80 + 32 * (index - i))
        else:
            w, h = get_font_size(font, equip)
            draw.text(
                (190 + i * 383 - w, 95 + 32 * (index - i) - h), equip, font_color, font
            )

    for index, (equip_id, level) in enumerate(
        [
            (info.cb_ex_equip_1, info.cb_ex_equip_1_level),
            (info.cb_ex_equip_2, info.cb_ex_equip_2_level),
            (info.cb_ex_equip_3, info.cb_ex_equip_3_level),
        ]
    ):
        ex_icon = await get_ex_equipment_img(equip_id, 118)
        im.paste(ex_icon, (43 + 198 * index, 542), mask=ex_icon)
        if equip_id:
            await draw_ex_equip_star(
                im,
                get_ex_equip_max_star(equip_id),
                level,
                16,
                40 + 200 * index,
                630,
            )

    return im


async def generate_box_img(
    all_info: List[Union[PlayerUnit, SupportUnit]],
) -> Image.Image:

    num = len(all_info)
    IMAGE_COLUMN = math.isqrt(num)

    IMAGE_ROW = math.ceil(num / IMAGE_COLUMN)
    base = Image.new(
        "RGB", (IMAGE_COLUMN * IMAGE_WIDTH, IMAGE_ROW * IMAGE_HEIGHT), (0, 0, 0)
    )
    font = ImageFont.truetype(font_cn_path, 20)
    # (77, 76, 81, 255)
    img_list = [
        await draw_unit_img(info, font, 155, (0, 0, 0, 255)) for info in all_info
    ]
    for i, (y, x) in enumerate(
        itertools.product(range(1, IMAGE_ROW + 1), range(1, IMAGE_COLUMN + 1))
    ):
        if i >= num:
            break

        from_image = img_list[i]
        base.paste(from_image, ((x - 1) * IMAGE_WIDTH, (y - 1) * IMAGE_HEIGHT))
    return base




# ---------------------------------------------------------------------------
# 我的助战：六个支援位一列一个，自绘
# ---------------------------------------------------------------------------
# 以前是把头像/文字贴到游戏截图上（support.png + support_unit.png + frame.png），
# 还依赖 hoshino 的 gadget_* 素材画星级。机器人的 res 只要缺一层，整条指令就在
# 渲染阶段崩掉。现在完全自绘：只依赖字体和可选头像，缺头像用灰块占位。
#
# 布局按「支援位是列、属性是行」排：
#   列头：分组名 + 第几位，分组名直接用国服界面里的叫法
#         （地下城·追忆的战场 / 团队战·露娜之塔 / 关卡·活动），
#         这样图片标题和【上 X 支援】里的 X 是同一套词
#   行：  头像+名称+星级 / 等级+Rank / 专武 / EX（+技能）

#: 支援位 -> (分组名, 组内第几位)。一个分组两个坑位，六列只有三个标题。
#: 位序与游戏内一致：1/2 关卡·活动，3/4 地下城，5/6 团队战。
SLOT_GROUPS = {
    position: (MODE_TITLES[CACHE_SLOT_MODE[position]], (position - 1) % 2 + 1)
    for position in range(1, SLOT_COUNT + 1)
}

#: 画图顺序：国服「助战设定」页面从上到下就是 地下城 → 团队战 → 关卡。
#: 只影响列的位置，卡片本身仍按缓存位 1~6 生成（回写缓存、单测都用那一套）。
SLOT_DRAW_ORDER = (3, 4, 5, 6, 1, 2)

#: 三组支援位各用一个颜色，扫一眼就能分清哪几列属于同一组。
SLOT_GROUP_COLORS = {
    1: (86, 138, 88),
    2: (86, 138, 88),
    3: (78, 111, 168),
    4: (78, 111, 168),
    5: (168, 106, 78),
    6: (168, 106, 78),
}

_COL_W = 210
_COL_GAP = 10
_IMG_PAD = 16
_HEADER_H = 54
_COL_H = 284
_AVATAR_SIZE = 56

_CARD_BG = (255, 255, 255)
_CARD_BORDER = (227, 231, 236)
_CARD_TEXT = (55, 55, 55)
_CARD_MUTED = (145, 145, 145)
_CARD_STAR = (196, 152, 28)
_CARD_HEADER_SUB = (232, 238, 246)  # 列头第二行「第 1 位」的浅色


@dataclass
class SupportSlotCard:
    """一个支援位（表格的一列）；``unit`` 为空表示这个支援位没设置。"""

    position: int
    group: str
    slot: int
    name: str = ""
    star: str = ""
    level: str = ""
    rank: str = ""
    unique: str = "无"
    ex: str = "0/0/0"
    skills: str = ""
    unit: object = None

    @property
    def label(self) -> str:
        """一行标题，日志和测试用：``地下城·追忆的战场 第1位``。"""
        return f"{self.group} 第{self.slot}位"

    @property
    def filled(self) -> bool:
        return self.unit is not None

    def lines(self) -> List[str]:
        """列内固定顺序：等级/rank、专武、会战EX（技能可选）。"""
        lines = [
            f"等级 {self.level or '-'} / Rank {self.rank or '-'}",
            f"专武 {self.unique}",
            f"EX {self.ex}",
        ]
        if self.skills:
            lines.append(self.skills)
        return lines


def unit_display_name(unit) -> str:
    """角色名；查不到就用 id 兜底，绝不抛异常。"""
    unit_id = getattr(unit, "unit_id", None) or 0
    try:
        return _chara_fromid(unit_id).name
    except Exception:
        return f"角色{unit_id}" if unit_id else "未知角色"


def format_star(rarity) -> str:
    """星级显示；0/None 当作未知。"""
    try:
        rarity = int(rarity or 0)
    except (TypeError, ValueError):
        return "-"
    return f"★{rarity}" if rarity > 0 else "-"


def unique_level_text(value) -> str:
    """单把专武：``Lv30`` / ``无``。"""
    try:
        level = int(value)
    except (TypeError, ValueError):
        return "无"
    return f"Lv{level}" if level > 0 else "无"


def format_unique_line(unique_level, unique_level2=None) -> str:
    """专武一行：``Lv30 / 无``（专1 / 专2）。"""
    return f"{unique_level_text(unique_level)} / {unique_level_text(unique_level2)}"


def format_skills(union_burst, main_1, main_2, ex) -> str:
    """技能等级：UB / 1 技 / 2 技 / EX。"""
    def level_of(value):
        try:
            return int(value or 0)
        except (TypeError, ValueError):
            return 0

    levels = [level_of(x) for x in (union_burst, main_1, main_2, ex)]
    if not any(levels):
        return ""
    return "技能 " + "/".join(str(x) for x in levels)


def format_cb_ex_line(unit) -> str:
    """会战 EX 一行：三个坑位的强化星级，空位记 0，例如 ``0/5/5``。"""
    levels = []
    for index in range(1, 4):
        if getattr(unit, f"cb_ex_equip_{index}", None):
            levels.append(int(getattr(unit, f"cb_ex_equip_{index}_level", None) or 0))
        else:
            levels.append(0)
    return "/".join(str(level) for level in levels)


def build_support_cards(data, name_of=None) -> List[SupportSlotCard]:
    """支援缓存 -> 固定 6 列（1~6）。

    支援位非法（0/NULL/越界）忽略；同一支援位多条时取第一条。
    列序固定，不随数据库返回顺序变化。
    """
    name_of = name_of or unit_display_name
    by_slot = {}
    for item in as_list(data):
        position = getattr(item, "support_position", None)
        if not is_valid_position(position):
            continue
        by_slot.setdefault(int(position), item)

    cards = []
    for position in range(1, SLOT_COUNT + 1):
        unit = by_slot.get(position)
        group, slot = SLOT_GROUPS[position]
        card = SupportSlotCard(position, group, slot, unit=unit)
        if unit is not None:
            try:
                card.name = str(name_of(unit) or "")
            except Exception:
                card.name = ""
            card.name = card.name or unit_display_name(unit)
            card.star = format_star(getattr(unit, "rarity", 0))
            card.level = str(getattr(unit, "level", "") or "")
            card.rank = str(getattr(unit, "rank", "") or "")
            card.unique = format_unique_line(
                getattr(unit, "unique_level", None),
                getattr(unit, "unique_level2", None),
            )
            card.ex = format_cb_ex_line(unit)
            card.skills = format_skills(
                getattr(unit, "union_burst", None),
                getattr(unit, "main_1", None),
                getattr(unit, "main_2", None),
                getattr(unit, "ex", None),
            )
        cards.append(card)
    return cards


async def _avatar_thumb(unit, size: int = _AVATAR_SIZE) -> Image.Image:
    """头像；和 box 图走同一条兜底链路，取不到就用占位图。"""
    return await load_unit_icon(unit, size)


def _fit_text(text: str, font, max_width: float) -> str:
    """超宽文本截断加省略号，避免内容压到列边框上。"""
    if font.getlength(text) <= max_width:
        return text
    while text and font.getlength(text + "…") > max_width:
        text = text[:-1]
    return text + "…"


def _draw_centered(draw, x_center: float, y: float, text: str, font, fill) -> None:
    width = font.getlength(text)
    draw.text((x_center - width / 2, y), text, fill, font)


async def _draw_slot_column(im, card: SupportSlotCard, left: int, top: int, fonts) -> None:
    draw = ImageDraw.Draw(im)
    box = (left, top, left + _COL_W, top + _COL_H)
    draw.rounded_rectangle(
        box, radius=12, fill=_CARD_BG, outline=_CARD_BORDER, width=2
    )

    # 列头：上半圆角 + 下半直角；两行——分组名 + 第几位
    color = SLOT_GROUP_COLORS.get(card.position, (78, 111, 168))
    draw.rounded_rectangle(
        (left, top, left + _COL_W, top + _HEADER_H), radius=12, fill=color
    )
    draw.rectangle(
        (left, top + _HEADER_H - 12, left + _COL_W, top + _HEADER_H), fill=color
    )
    center_x = left + _COL_W / 2
    _draw_centered(
        draw,
        center_x,
        top + 8,
        _fit_text(card.group, fonts["group"], _COL_W - 16),
        fonts["group"],
        (255, 255, 255),
    )
    _draw_centered(
        draw,
        center_x,
        top + 31,
        f"第 {card.slot} 位",
        fonts["slot"],
        _CARD_HEADER_SUB,
    )

    if not card.filled:
        _draw_centered(
            draw,
            center_x,
            top + _HEADER_H + (_COL_H - _HEADER_H) // 2 - 12,
            "未设置",
            fonts["body"],
            _CARD_MUTED,
        )
        return

    avatar = await _avatar_thumb(card.unit)
    im.paste(
        avatar,
        (int(center_x - _AVATAR_SIZE / 2), top + _HEADER_H + 12),
        avatar,
    )

    # 名称 + 星级（居中一行）
    name_y = top + _HEADER_H + 12 + _AVATAR_SIZE + 8
    max_width = _COL_W - 24
    label = f"{card.name} {card.star}"
    label = _fit_text(label, fonts["name"], max_width)
    _draw_centered(draw, center_x, name_y, label, fonts["name"], _CARD_TEXT)

    # 属性行
    line_y = name_y + 34
    for index, line in enumerate(card.lines()):
        color_text = _CARD_MUTED if line.startswith("技能") else _CARD_TEXT
        font = fonts["small"] if line.startswith("技能") else fonts["body"]
        _draw_centered(
            draw,
            center_x,
            line_y,
            _fit_text(line, font, max_width),
            font,
            color_text,
        )
        line_y += 26


async def generate_support_cards_img(data, name_of=None) -> Image.Image:
    """``我的助战`` 的图片：六个支援位各一列，列内是角色的养成信息。"""
    by_position = {
        card.position: card for card in build_support_cards(data, name_of=name_of)
    }
    cards = [by_position[position] for position in SLOT_DRAW_ORDER]
    width = _IMG_PAD * 2 + len(cards) * _COL_W + (len(cards) - 1) * _COL_GAP
    height = _IMG_PAD * 2 + _COL_H
    im = Image.new("RGB", (width, height), (245, 247, 250))

    fonts = {
        "group": ImageFont.truetype(font_cn_path, 16),
        "slot": ImageFont.truetype(font_cn_path, 13),
        "name": ImageFont.truetype(font_cn_path, 20),
        "body": ImageFont.truetype(font_cn_path, 17),
        "small": ImageFont.truetype(font_cn_path, 16),
    }

    for index, card in enumerate(cards):
        left = _IMG_PAD + index * (_COL_W + _COL_GAP)
        await _draw_slot_column(im, card, left, _IMG_PAD, fonts)
    return im

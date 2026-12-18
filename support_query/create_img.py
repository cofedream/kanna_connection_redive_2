import itertools
from typing import List, Tuple, Union
from PIL import Image, ImageDraw, ImageFont
from dataclasses import dataclass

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

ex_star_list = [
    Image.open(res_path / "ex_star_white.png").convert("RGBA"),
    Image.open(res_path / "ex_star_grey.png").convert("RGBA"),
    Image.open(res_path / "ex_star_blue.png").convert("RGBA"),
    Image.open(res_path / "ex_star_red.png").convert("RGBA"),
]

star_list = [
    Image.open(res_path / "16px-星星.png").convert("RGBA"),
    Image.open(res_path / "16px-星星6.png").convert("RGBA"),
    Image.open(res_path / "16px-星星蓝.png").convert("RGBA"),
    Image.open(res_path / "16px-星星无.png").convert("RGBA"),
]

# 详情卡片改成和【我的助战】一样的自绘风格：不再依赖 pcr_unit.png 底图。
_UNIT_BG = (255, 255, 255)
_UNIT_BORDER = (227, 231, 236)
_UNIT_TEXT = (55, 55, 55)
_UNIT_MUTED = (145, 145, 145)
_UNIT_STAR = (196, 152, 28)
_UNIT_PANEL = (245, 247, 250)
_UNIT_GRID_BG = (240, 243, 247)
_EX_ICON_SIZE = 118
_EX_X = (40, 237, 435)


def get_ex_equip_max_star(equipment_id: int) -> int:
    rank = equipment_id % 1000 // 100
    return rank + 2 if rank < 3 else 5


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


_pcr_data_missing_warned = False


async def _get_pcr_data_service():
    """取 pcr-data 进程级服务；未安装时只提示一次，避免每张图刷屏。"""
    global _pcr_data_missing_warned
    try:
        from pcr_data import get_ready_service
    except Exception as e:
        if not _pcr_data_missing_warned:
            logger.warning(f"未安装 pcr-data，装备图标将使用占位图：{e}")
            _pcr_data_missing_warned = True
        return None
    try:
        return await get_ready_service()
    except Exception as e:
        logger.warning(f"初始化 pcr-data 失败，装备图标将使用占位图：{e}")
        return None


async def _fetch_ex_equip_icon(equipment_id: int):
    """从 pcr-data 插件取 Ex 装备图标；未安装或获取失败时返回 None。"""
    service = await _get_pcr_data_service()
    if service is None:
        return None
    try:
        return await service.get_ex_equip_icon(equipment_id)
    except Exception as e:
        logger.warning(f"从 pcr-data 获取 EX 装备 {equipment_id} 图标失败：{e}")
        return None


async def get_ex_equipment_img(equipment_id, size) -> Image.Image:
    image = None
    if equipment_id:
        image = await _fetch_ex_equip_icon(int(equipment_id))
        if image is None:
            # 兼容旧的本地图标缓存（仓库里已有的 16 张旧图标）；不再请求任何 wiki。
            legacy_path = res_path / "ex_equipment" / f"{equipment_id}.png"
            if legacy_path.exists():
                try:
                    image = Image.open(legacy_path)
                except Exception as e:
                    logger.warning(f"读取本地 EX 装备 {equipment_id} 图标失败：{e}")
    if image is None:
        image = Image.open(res_path / "unknown.png")

    return image.resize((size, size), Image.LANCZOS).convert("RGBA")


async def _fetch_equipment_icon(equipment_id: int):
    """从 pcr-data 插件取普通装备图标；未安装或获取失败时返回 None。"""
    service = await _get_pcr_data_service()
    if service is None:
        return None
    try:
        return await service.get_equipment_icon(equipment_id)
    except Exception as e:
        logger.warning(f"从 pcr-data 获取装备 {equipment_id} 图标失败：{e}")
        return None


async def get_equipment_img(equipment_id, size) -> Image.Image:
    image = None
    if equipment_id:
        image = await _fetch_equipment_icon(int(equipment_id))
    if image is None:
        image = Image.open(res_path / "unknown.png")
    return image.resize((size, size), Image.LANCZOS).convert("RGBA")


def _draw_equip_stars(im, star: int, size: int, x: int, y: int) -> None:
    """普通装备强化星级：5 颗星，前 star 颗金色，其余灰蓝空星。"""
    star = max(0, min(5, int(star)))
    filled = star_list[0].resize((size, size), Image.LANCZOS)
    empty = star_list[3].resize((size, size), Image.LANCZOS)
    for index in range(5):
        sprite = filled if index < star else empty
        im.paste(sprite, (x + index * size, y), mask=sprite)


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


def _wrap_text(text: str, font, max_width: float) -> List[str]:
    lines: List[str] = []
    for raw in str(text).splitlines() or [""]:
        line = ""
        for char in raw:
            if font.getlength(line + char) <= max_width:
                line += char
            else:
                if line:
                    lines.append(line)
                line = char
        lines.append(line)
    return lines


def _ex_pairs(info, prefix: str) -> List[Tuple[int, int]]:
    return [
        (
            int(getattr(info, f"{prefix}_{index}", 0) or 0),
            int(getattr(info, f"{prefix}_{index}_level", 0) or 0),
        )
        for index in range(1, 4)
    ]


async def _draw_ex_row(im, draw, title: str, slots, title_y: int, fonts) -> None:
    draw.text((32, title_y), title, _UNIT_MUTED, fonts["section"])
    icon_y = title_y + 26
    for index, (equip_id, level) in enumerate(slots):
        x = _EX_X[index]
        ex_icon = await get_ex_equipment_img(equip_id, _EX_ICON_SIZE)
        im.paste(ex_icon, (x, icon_y), mask=ex_icon)
        if not equip_id:
            continue
        max_star = get_ex_equip_max_star(equip_id)
        star_width = 16
        star_w = max_star * star_width
        star_x = x + (_EX_ICON_SIZE - star_w) // 2 - star_width
        await draw_ex_equip_star(
            im, max_star, level, star_width, star_x, icon_y + _EX_ICON_SIZE + 4
        )


async def draw_unit_img(
    info: Union[PlayerUnit, SupportUnit],
    font: ImageFont.ImageFont,
    icon_size: int,
    font_color: Tuple[int, int, int, int],
) -> Image.Image:
    """单个角色详情卡片：纯 PIL 自绘，不再套 ``pcr_unit.png`` 底图。"""
    im = Image.new("RGB", (IMAGE_WIDTH, IMAGE_HEIGHT), _UNIT_GRID_BG)
    draw = ImageDraw.Draw(im)
    draw.rounded_rectangle(
        (8, 8, IMAGE_WIDTH - 8, IMAGE_HEIGHT - 8),
        radius=16,
        fill=_UNIT_BG,
        outline=_UNIT_BORDER,
        width=2,
    )
    fonts = {
        "name": ImageFont.truetype(font_cn_path, 26),
        "star": ImageFont.truetype(font_cn_path, 20),
        "body": ImageFont.truetype(font_cn_path, 18),
        "small": ImageFont.truetype(font_cn_path, 14),
        "section": ImageFont.truetype(font_cn_path, 16),
        "equip_label": ImageFont.truetype(font_cn_path, 12),
        "equip_value": ImageFont.truetype(font_cn_path, 17),
        "love": ImageFont.truetype(font_cn_path, 15),
    }

    # 头部：头像 + 名称/星级 + 等级/Rank/专武/技能
    icon = await load_unit_icon(info, 128)
    im.paste(icon, (32, 30), icon)
    draw.rounded_rectangle((30, 28, 162, 160), radius=14, outline=_UNIT_BORDER, width=2)

    name = str(getattr(info, "name", "") or "")
    rarity = getattr(info, "rarity", 0) or 0
    level = getattr(info, "level", "") or "-"
    rank = getattr(info, "rank", "") or "-"
    unique = format_unique_line(
        getattr(info, "unique_level", None), getattr(info, "unique_level2", None)
    )
    skills = format_skills(
        getattr(info, "union_burst", None),
        getattr(info, "main_1", None),
        getattr(info, "main_2", None),
        getattr(info, "ex", None),
    )
    draw.text(
        (180, 30), _fit_text(name, fonts["name"], 370), _UNIT_TEXT, fonts["name"]
    )
    draw.text((180, 68), format_star(rarity), _UNIT_STAR, fonts["star"])
    draw.text(
        (180, 98), f"等级 {level} / Rank {rank}", _UNIT_TEXT, fonts["body"]
    )
    draw.text((180, 128), f"专武 {unique}", _UNIT_TEXT, fonts["body"])
    if skills:
        draw.text(
            (180, 156),
            _fit_text(skills, fonts["small"], 370),
            _UNIT_MUTED,
            fonts["small"],
        )

    # 普通装备 6 格：有装备 ID 就画图标（pcr-data），否则退回原来的强化文字
    draw.text((32, 178), "装备", _UNIT_MUTED, fonts["section"])
    equip_size, equip_gap, equip_start_x, equip_top = 70, 19, 39, 204
    for index in range(6):
        left = equip_start_x + index * (equip_size + equip_gap)
        draw.rounded_rectangle(
            (left, equip_top, left + equip_size, equip_top + equip_size),
            radius=10,
            fill=_UNIT_PANEL,
            outline=_UNIT_BORDER,
            width=1,
        )
        value = str(getattr(info, f"equip_{index + 1}", "") or "")
        equipment_id = int(getattr(info, f"equip_id_{index + 1}", 0) or 0)
        if value == "未装备" or (not equipment_id and not value):
            _draw_centered(
                draw,
                left + equip_size / 2,
                equip_top + 26,
                "未装备",
                fonts["equip_label"],
                _UNIT_MUTED,
            )
            continue
        if equipment_id:
            equip_icon = await get_equipment_img(equipment_id, equip_size - 8)
            im.paste(equip_icon, (left + 4, equip_top + 4), equip_icon)
        else:
            _draw_centered(
                draw,
                left + equip_size / 2,
                equip_top + 24,
                _fit_text(value, fonts["equip_value"], equip_size - 8),
                fonts["equip_value"],
                _UNIT_TEXT,
            )
        if value.isdigit():
            star_count = int(value)
            _draw_equip_stars(
                im,
                star_count,
                12,
                left + (equip_size - 60) // 2,
                equip_top + equip_size + 2,
            )

    # 通常 EX / 团队战 EX 各一排 3 个
    await _draw_ex_row(im, draw, "通常 EX 装备", _ex_pairs(info, "ex_equip"), 298, fonts)
    await _draw_ex_row(
        im, draw, "团队战 EX 装备", _ex_pairs(info, "cb_ex_equip"), 486, fonts
    )

    # 好感加成
    draw.text((32, 666), "好感加成", _UNIT_MUTED, fonts["section"])
    love_level = getattr(info, "love_level", None)
    if love_level is not None:
        love_text = f"{love_level}级"
    else:
        love_text = str(getattr(info, "special_attribute", "") or "-")
    for index, line in enumerate(_wrap_text(love_text, fonts["love"], 529)[:4]):
        draw.text((32, 690 + index * 19), line, _UNIT_TEXT, fonts["love"])

    return im


async def generate_box_img(
    all_info: List[Union[PlayerUnit, SupportUnit]],
) -> Image.Image:
    num = len(all_info)
    if not num:
        return Image.new("RGB", (IMAGE_WIDTH, IMAGE_HEIGHT), _UNIT_GRID_BG)
    IMAGE_COLUMN = max(1, math.isqrt(num))
    IMAGE_ROW = math.ceil(num / IMAGE_COLUMN)
    base = Image.new(
        "RGB",
        (IMAGE_COLUMN * IMAGE_WIDTH, IMAGE_ROW * IMAGE_HEIGHT),
        _UNIT_GRID_BG,
    )
    font = ImageFont.truetype(font_cn_path, 20)
    img_list = [
        await draw_unit_img(info, font, 128, _UNIT_TEXT) for info in all_info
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
_COL_H = 320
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
    ex_normal: str = "0/0/0"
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
            f"通常EX {self.ex_normal}",
            f"团队EX {self.ex}",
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


def format_ex_line(unit, prefix: str = "cb_ex_equip") -> str:
    """EX 一行：三个坑位的强化星级，空位记 0，例如 ``0/5/5``。"""
    levels = []
    for index in range(1, 4):
        if getattr(unit, f"{prefix}_{index}", None):
            levels.append(int(getattr(unit, f"{prefix}_{index}_level", None) or 0))
        else:
            levels.append(0)
    return "/".join(str(level) for level in levels)


def format_cb_ex_line(unit) -> str:
    """团队战 EX 一行：三个坑位的强化星级，空位记 0。"""
    return format_ex_line(unit, "cb_ex_equip")


def format_normal_ex_line(unit) -> str:
    """通常 EX 一行：三个坑位的强化星级，空位记 0。"""
    return format_ex_line(unit, "ex_equip")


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
            card.ex_normal = format_normal_ex_line(unit)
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

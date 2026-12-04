from typing import List, Optional
from PIL import Image, ImageDraw, ImageFont
import copy
from hoshino.modules.priconne import chara
from loguru import logger
from ..basedata import FilePath, FontPath


try:
    _im_player = Image.open(str(FilePath.img.value / "jjc" / "player.png"))
except Exception as e:
    logger.exception(e)

try:
    font = ImageFont.truetype(str(FontPath.pcr_font.value), 14)
    set_font = ImageFont.truetype(str(FontPath.pcr_font.value), 40)
except Exception as e:
    logger.exception(e)


async def generate_player_rank(
    name: str, unit_id: int, rank: int, pcr_id: int, win_num: Optional[int] = None
) -> Image.Image:
    img = _im_player.copy()
    draw = ImageDraw.Draw(img)

    win_num = "不适用" if win_num is None else str(win_num)
    draw.text((500, 15), name, font=set_font, fill="#4A515A")
    draw.text((280, 20), f"{rank}位", font=set_font, fill="white")
    draw.text((670, 75), str(pcr_id), font=set_font, fill="#4A515A")
    draw.text((850, 135), win_num, font=set_font, fill="#4A515A")
    img_unit = await chara.fromid(unit_id).render_icon(160)
    img.paste(img_unit, (17, 17))

    return img


async def general_img(images: List[Image.Image], vertical: bool = False) -> Image.Image:
    if vertical:
        # 竖直拼接
        max_width = max(img.size[0] for img in images)
        total_height = sum(img.size[1] for img in images)
        merged_image = Image.new("RGB", (max_width, total_height))
        x_offset = 0
        for img in images:
            merged_image.paste(img, (0, x_offset))
            x_offset += img.size[1]
    else:
        # 横向拼接
        max_height = max(img.size[1] for img in images)
        total_width = sum(img.size[0] for img in images)
        merged_image = Image.new("RGB", (total_width, max_height))
        y_offset = 0
        for img in images:
            merged_image.paste(img, (y_offset, 0))
            y_offset += img.size[0]

    return merged_image

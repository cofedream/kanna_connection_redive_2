import contextlib
import json
from datetime import datetime, timedelta, timezone
from typing import List, Optional, Tuple, Union

from hoshino.modules.priconne import chara
from hoshino.typing import CQEvent
from hoshino.util import filt_message
from nonebot import get_bot
from PIL import ImageFont
from ...multicq_send import group_send
from .chara_name import resolve_name


def get_qid(ev: CQEvent) -> Tuple[int, bool]:
    """消息里 @ 的目标 QQ；没有 @ 别人时就是发送者。

    ``@机器人`` 只是发指令的习惯，``@全体成员`` 也不是目标，都要跳过——
    否则 ``@bot 刷新box缓存`` 会拿机器人自己的 QQ 去找账号，回一句
    「没有绑定账号」，看起来像指令坏了。
    """
    self_id = str(ev.self_id)
    return next(
        (
            (int(m.data["qq"]), True)
            for m in ev.message
            if m.type == "at" and m.data["qq"] not in ("all", self_id)
        ),
        (ev.user_id, False),
    )


def at_others(ev: CQEvent) -> bool:
    """消息里是否 @ 了「别人」。

    ``@机器人`` 是群里发指令的常见习惯、``@全体成员`` 也不改变作用对象，
    这两种都不算；只有 @ 其他 QQ 才会把指令的目标换成别人。
    """
    self_id = str(ev.self_id)
    return any(
        m.type == "at" and m.data.get("qq") not in ("all", self_id)
        for m in ev.message
    )


def cut_str(obj: str, sec: int) -> str:
    """
    按步长分割字符串
    """
    return [obj[i : i + sec] for i in range(0, len(obj), sec)]


def pcr_date(timeStamp: int) -> datetime:
    now = datetime.fromtimestamp(timeStamp, tz=timezone(timedelta(hours=8)))
    if now.hour < 5:
        now -= timedelta(days=1)
    return now.replace(hour=5, minute=0, second=0, microsecond=0)  # 用5点做基准


def load_config(path: str) -> Union[list, dict]:
    try:
        with open(path, encoding="utf8") as f:
            return json.load(f)
    except Exception:
        return []


def write_config(path: str, config: dict):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(config, f, ensure_ascii=False)


async def anywhere_send(
    msg: str, group_id: int, self_id: Optional[int] = None
) -> bool:
    """尽力把消息发到群里，返回是否发送成功。

    调用方大多不关心返回值；重启补播这类需要「确认送达后再删登记」的场景会用到。
    """
    if not msg or not group_id:
        return False
    bot = get_bot()
    for _ in range(2):  # 试两遍
        with contextlib.suppress(Exception):
            if self_id:
                await bot.send_group_msg(
                    self_id=self_id, group_id=group_id, message=msg
                )
            else:
                await group_send(group_id, msg)
            return True
    return False


def name2id(name: str) -> Tuple[List[int], str]:
    """角色名 → id 列表；``msg`` 非空时调用方**不要动手**，直接回这句话。

    判定规则在 ``util/chara_name.py``。以前这里是「只要 parse_team 认出一个
    角色就算成功」，于是【上公会战支援 露易丝玛丽】会退化成单字角色「露」——
    ``露`` 本身就是合法别名，残留的 ``易丝玛丽`` 被静默丢弃，用户只看到一句
    「露 已挂上支援」。
    """
    return resolve_name(
        name,
        parse_team=chara.roster.parse_team,
        guess_id=chara.guess_id,
        id2name=lambda unit_id: chara.fromid(unit_id).name,
        sanitize=filt_message,
    )


def daoflag2str(flag: int) -> str:
    return "完整刀" if not flag else "尾刀" if flag == 1 else "补偿"


def get_font_size(font: ImageFont.ImageFont, text: str) -> Tuple[int, int]:
    bbox = font.getbbox(text)
    return bbox[2] - bbox[0], bbox[3] - bbox[1]

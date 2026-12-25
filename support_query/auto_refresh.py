"""共享登录会话仍在时，定时刷新 BOX / 助战缓存。

pcr-account 的**共享登录会话**按游戏角色保存在进程里，直到游戏每日重置。会话
有效期内再发请求只是一次普通 API 调用（采用共享会话），**不会重新登录**，也
就不会把正在游戏里的玩家顶下线。所以完全可以在会话存续期间把缓存刷掉，而不是
等用户手发【刷新box缓存】。

三条硬约束（定时任务一旦违反就会伤到玩家）：

1. **绝不主动登录**：没有有效共享会话就跳过（``account.live_session`` 读取
   ``service.shared_session``）。``service.query`` 在没有有效会话时会重新登录，
   那就是顶号。
2. **不并发写同一个账号**：每个 ``(user_id, viewer_id)`` 一把锁，避免和前台的
   【刷新box缓存】互相删除/覆盖。
3. **不做无用功**：同一账号一个周期内只刷一次；定时任务自己出异常只记日志，
   不把「其他账号也刷新」带崩。

刷新名单来自 kanna 自己的 BOX 缓存（``PlayerUnit`` 里出现过的 QQ），所以只影响
真正用过 BOX/助战功能的用户，不会因为机器人里绑了号就挨个上线。
"""

import asyncio
import time
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from loguru import logger

from pcr_account import SessionTakenOverError

from ..account import live_session
from ..database.dal import pcr_sqla
from .box_cache import save_player_units

#: 一个刷新周期（秒）。-- 由 setting.SupportQuerySetting 决定，这里只是兜底。
DEFAULT_INTERVAL = 30 * 60


@dataclass
class RefreshOutcome:
    """单个账号这一轮的刷新结果，便于日志与测试断言。"""

    user_id: int
    viewer_id: Optional[int] = None
    support_count: int = 0
    skipped: str = ""

    @property
    def refreshed(self) -> bool:
        return not self.skipped

    def describe(self) -> str:
        if self.refreshed:
            return f"{self.user_id}/{self.viewer_id} 支援位 {self.support_count}"
        return f"{self.user_id}/{self.viewer_id} 跳过（{self.skipped}）"


class BoxAutoRefresher:
    """按「有活会话」的账号刷新 BOX 缓存。

    依赖全部从构造函数注入，方便不启动 bot 直接测：``dal`` 可以是临时 sqlite，
    ``saver`` 可以是记录器，``clock`` 可以是假时钟。
    """

    def __init__(
        self,
        dal=None,
        *,
        interval: int = DEFAULT_INTERVAL,
        clock=time.time,
        saver=None,
    ):
        self._dal = dal
        self.interval = max(int(interval), 60)
        self._clock = clock
        self._saver = saver or save_player_units
        self._last: Dict[Tuple[int, Optional[int]], float] = {}
        self._locks: Dict[Tuple[int, Optional[int]], asyncio.Lock] = {}

    # ------------------------------------------------------------ 周期判定

    def due(self, user_id: int, viewer_id: Optional[int]) -> bool:
        last = self._last.get((user_id, viewer_id))
        return last is None or self._clock() - last >= self.interval

    def mark_refreshed(self, user_id: int, viewer_id: Optional[int]) -> None:
        self._last[(user_id, viewer_id)] = self._clock()

    # ------------------------------------------------------------ 主流程

    async def run_once(self, service) -> List[RefreshOutcome]:
        """刷一轮。返回每个账号的结果；异常不外抛，避免定时任务整体停摆。"""
        dal = self._dal or pcr_sqla
        outcomes: List[RefreshOutcome] = []
        try:
            owners = await dal.get_box_cache_owners()
        except Exception:
            logger.exception("定时刷新 BOX：读取缓存用户失败")
            return outcomes

        for user_id in owners:
            try:
                accounts = await service.list_accounts(user_id)
            except Exception:
                logger.exception(f"定时刷新 BOX：读取 {user_id} 的账号失败")
                continue
            for account in accounts:
                outcomes.append(await self.refresh_account(service, user_id, account))
        return outcomes

    async def refresh_account(self, service, user_id: int, account) -> RefreshOutcome:
        viewer_id = getattr(account, "viewer_id", None)
        outcome = RefreshOutcome(user_id, viewer_id)

        if viewer_id is None:
            outcome.skipped = "账号没有游戏ID"
            return outcome
        if live_session(service, account, now=self._clock()) is None:
            # 没有会话时 query() 会重新登录＝顶号，这是后台任务绝对不做的事
            outcome.skipped = "没有可用会话"
            return outcome
        if not self.due(user_id, viewer_id):
            outcome.skipped = "本轮已刷过"
            return outcome

        lock = self._locks.setdefault((user_id, viewer_id), asyncio.Lock())
        async with lock:
            # 拿锁期间可能被前台指令刚刷过，再确认一次
            if not self.due(user_id, viewer_id):
                outcome.skipped = "本轮已刷过"
                return outcome
            # 等锁期间会话可能刚好失效（每日重置/被顶），再确认一次：
            # query() 在无缓存时会重新登录，那一下就是顶号。
            if live_session(service, account, now=self._clock()) is None:
                outcome.skipped = "会话已失效"
                return outcome
            try:
                client = await service.query(account)
                index = await client.load_index()
                outcome.support_count = await self._saver(
                    index.unit_list,
                    index.user_chara_info,
                    index.user_ex_equip,
                    user_id,
                    index.user_info.user_name,
                    index.user_info.viewer_id,
                    friend_support_list=index.friend_support_units,
                    support_list=index.dispatch_units,
                    dal=self._dal,
                )
                self.mark_refreshed(user_id, viewer_id)
            except SessionTakenOverError:
                # 玩家自己登录了：按顶号处理，等下一次前台指令再登录
                outcome.skipped = "会话已被顶"
            except Exception as exc:
                outcome.skipped = f"刷新失败：{exc}"
                logger.exception(
                    f"定时刷新 BOX 失败：QQ {user_id} 账号 {viewer_id}"
                )
        return outcome


def summary_text(outcomes: List[RefreshOutcome]) -> str:
    """一轮刷新的日志摘要，没有实际刷新时返回空串。"""
    refreshed = [item for item in outcomes if item.refreshed]
    if not refreshed:
        return ""
    support_total = sum(item.support_count for item in refreshed)
    return (
        f"定时刷新 BOX：{len(refreshed)} 个账号，"
        f"共记录 {support_total} 个支援位"
    )

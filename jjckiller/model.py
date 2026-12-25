import asyncio
import math
import time
from dataclasses import dataclass
from typing import Dict, List, Optional

from hoshino.modules.priconne import chara
from hoshino.util import pic2b64
from loguru import logger
from nonebot import MessageSegment
from PIL import Image

from pcr_account import SessionTakenOverError
from pcr_client import (
    BaseClient,
    NeedReLoginError,
    SessionExpiredError,
    check_client,
)

from ..database.dal import pcr_sqla
from ..database.models import ArenaSetting
from ..errorclass import CancelledError
from ..util.runtime import run_group
from ..util.task_pool import PoolBase, PrioritizedQueryItemBase
from ..util.tools import anywhere_send
from .get_img import generate_player_rank

name_cache = {}


class Arena:
    def __init__(self, user_id: int) -> None:
        self.loop_num = 0
        self.error_count = 0
        self.loop_check = 0
        self.jjc_rank = 0
        self.grand_rank = 0
        self.jjc_group = 0
        self.grand_group = 0
        self.user_id = user_id
        self.account_name = ""
        self.monitor_name = ""  # 监控人显示名（官方机器人拿不到群名片时用）
        self.viewer_id = 0
        self.client = None
        # 下一次需要会话时用来重新向 pcr-account 查询/采用共享登录会话。
        self.account = None
        self.client_provider = None

    async def init(
        self,
        client: BaseClient,
        group_id: int,
        bot_id: int,
        platform: int,
        account_name: str = "",
        viewer_id: int = 0,
        *,
        account=None,
        client_provider=None,
    ):
        self.loop_num += 1
        self.battle_record = []
        self.client = client
        self.account = account
        self.client_provider = client_provider
        self.platform = platform
        self.group_id = group_id
        self.bot_id = bot_id
        self.account_name = account_name or self.account_name
        self.viewer_id = viewer_id or self.viewer_id
        await pcr_sqla.init_jjc_setting(ArenaSetting(user_id=self.user_id))
        self.setting = await pcr_sqla.get_jjc_setting(self.user_id)
        await self.refresh_jjc_info()
        await self.refresh_jjc_info(True)

    async def ensure_client(self) -> BaseClient:
        """下一次需要会话时采用/重新获取共享登录会话，必要时换用新客户端。

        跨过每日重置或别的插件发布新会话后，下一次轮询/查询先走这里：通过
        pcr-account 的查询路径采用有效共享会话，每日重置后安全重登。被顶号时
        抛 :class:`SessionTakenOverError`，交给退出路径按顶号处理。
        """
        provider = getattr(self, "client_provider", None)
        if provider is None:
            return self.client
        self.client = await provider(self.account)
        return self.client

    async def renew_session_on_error(self, exc_value) -> str:
        """监控出错时判断会话能否惰性恢复，还是已被顶号应退出。

        返回值含义与出刀监控一致：``"recovered"`` / ``"taken_over"`` /
        ``"alive"`` / ``"unavailable"``。
        """
        if getattr(self, "client_provider", None) is None:
            return "unavailable"
        if isinstance(exc_value, SessionTakenOverError):
            return "taken_over"
        session_error = isinstance(
            exc_value, (SessionExpiredError, NeedReLoginError)
        )
        if not session_error and getattr(
            getattr(self, "client", None), "session_invalid", False
        ):
            session_error = True
        try:
            await self.ensure_client()
        except SessionTakenOverError:
            return "taken_over"
        except Exception:
            return "alive"
        return "recovered" if session_error else "alive"

    async def notify(self, title: str, body: str):
        if self.group_id:
            group_body = (
                f"{body}[CQ:at,qq={self.user_id}]" if "排名" in title else body
            )
            await anywhere_send(group_body, self.group_id, self.bot_id)

    async def refresh_jjc_info(self, grand=False):
        if grand:
            grand_info = await self.client.grand_arena_info()
            self.grand_rank = grand_info.grand_arena_info.rank
            self.grand_group = grand_info.grand_arena_info.group
        else:
            jjc_info = await self.client.arena_info()
            self.jjc_rank = jjc_info.arena_info.rank
            self.jjc_group = jjc_info.arena_info.group

    async def jjc_query_id(self, rank: int, is_grand: bool = False) -> int:
        page = math.ceil(rank / 20)
        rank_list = (
            await self.client.grand_rank(page)
            if is_grand
            else await self.client.arena_rank(page)
        )
        return f"位于排名{rank}的玩家\n{await self.get_player_info(rank_list.ranking[rank - (page - 1) * 20 - 1].viewer_id)}"

    async def get_player_info(self, pcr_id: int):
        player = await self.client.profile_get(pcr_id)
        return f"{await chara.fromid(Arena.format_id(player.favorite_unit.id), player.favorite_unit.unit_rarity).get_icon_cqcode()}\n玩家姓名：{player.user_info.user_name}\nUID：{pcr_id}\n竞技场排名：{player.user_info.arena_rank}({player.user_info.arena_group})/{player.user_info.grand_arena_rank}({player.user_info.grand_arena_group})\n"

    async def jjc_query_page(
        self, page: int, is_grand: bool = False
    ) -> List[Image.Image]:
        rank_list = (
            await self.client.grand_rank(math.ceil(page / 2))
            if is_grand
            else await self.client.arena_rank(math.ceil(page / 2))
        ).ranking[(1 - page % 2) * 10 : (2 - page % 2) * 10]
        players = [
            await self.client.profile_get(player.viewer_id) for player in rank_list
        ]
        return [
            await generate_player_rank(
                player.user_info.user_name,
                Arena.format_id(player.favorite_unit.id),
                rank_list[i].rank,
                player.user_info.viewer_id,
                rank_list[i].winning_number if is_grand else None,
            )
            for i, player in enumerate(players)
            if player.favorite_unit
        ]

    async def jjc_query_simple(
        self, page: int, is_grand: bool = False
    ) -> List[Image.Image]:
        rank_list = (
            await self.client.grand_rank(page)
            if is_grand
            else await self.client.arena_rank(page)
        ).ranking
        return [
            f"{rank_list[i].rank}：{result.user_info.user_name}（{result.user_info.viewer_id}）"
            for i, player in enumerate(rank_list)
            if (result := await self.get_profile_by_cache(player.viewer_id))
        ]

    async def get_profile_by_cache(self, viewer_id: int):
        now = time.time()
        cache_key = (self.platform, viewer_id)
        if cache_key in name_cache:
            if now - name_cache[cache_key][1] < 3600:
                return name_cache[cache_key][0]
            del name_cache[cache_key]
        if result := await self.client.profile_get(viewer_id):
            name_cache[(self.platform, result.user_info.viewer_id)] = result, now
        return result

    @staticmethod
    def format_id(unit_id: int) -> int:
        return unit_id // 100 if unit_id > 100000 else 1000


@dataclass
class ArenaItem:
    arena_info: Arena
    loop_num: int


class PrioritizedQueryItem(PrioritizedQueryItemBase):
    data: ArenaItem


class ArenaPool(PoolBase):
    async def do_single(self, item: PrioritizedQueryItem):
        arena: Arena = item.data.arena_info
        loop_num: int = item.data.loop_num
        async with ArenaHandle(arena, loop_num):
            if loop_num != arena.loop_num:
                raise CancelledError

            # 惰性恢复：下一次需要会话时再取/采用共享会话并替换客户端。每日重置
            # 后在这里安全重登；已有别的插件发布有效会话时直接采用，不重复登录。
            ensure_client = getattr(arena, "ensure_client", None)
            if ensure_client is not None:
                await ensure_client()

            arena.loop_check = time.time()
            if arena.setting.jjc_notice:
                arena_info = await arena.client.arena_info()
                new_rank = arena_info.arena_info.rank
                if arena.jjc_rank and new_rank != arena.jjc_rank:
                    improved = new_rank < arena.jjc_rank
                    await arena.notify(
                        f"竞技场排名{'上升' if improved else '下降'}",
                        f"jjc: {arena.jjc_rank}->{new_rank} [{'△' if improved else '▽'}{abs(new_rank - arena.jjc_rank)}]",
                    )
                arena.jjc_rank = new_rank
            if arena.setting.grand_notice:
                grand_info = await arena.client.grand_arena_info()
                new_rank = grand_info.grand_arena_info.rank
                if arena.grand_rank and new_rank != arena.grand_rank:
                    improved = new_rank < arena.grand_rank
                    await arena.notify(
                        f"公主竞技场排名{'上升' if improved else '下降'}",
                        f"pjjc: {arena.grand_rank}->{new_rank} [{'△' if improved else '▽'}{abs(new_rank - arena.grand_rank)}]",
                    )
                arena.grand_rank = new_rank

            arena.error_count = 0
        asyncio.create_task(
            self.add_task(
                PrioritizedQueryItem(data=ArenaItem(arena, loop_num)),
                int(time.time() - arena.loop_check),
                True,
                f"竞技场{str(arena.user_id)}",
            )
        )


class ArenaHandle:
    def __init__(self, arena_info: Arena, loop_num: int) -> None:
        self.arena_info = arena_info
        self.loop_num = loop_num

    async def __aenter__(self):
        if self.arena_info.group_id:
            run_group[self.arena_info.group_id] = self.arena_info.bot_id
        self.arena_info.loop_check = time.time()
        return self

    async def __aexit__(self, exc_type, exc_value, traceback):
        if exc_type is None:
            return

        self.arena_info.loop_check = 0
        if self.arena_info.group_id in run_group:
            del run_group[self.arena_info.group_id]

        if self.loop_num != self.arena_info.loop_num:
            await self.arena_info.notify(
                "竞技场监控已关闭",
                f"#编号HN100{self.loop_num}监控已关闭",
            )
            return

        async def exit_taken_over():
            await self.arena_info.notify(
                "竞技场监控已退出",
                "当前账号被顶号，竞技场监控已退出",
            )

        recover = getattr(self.arena_info, "renew_session_on_error", None)
        if recover is not None:
            try:
                outcome = await recover(exc_value)
            except Exception:
                outcome = "alive"
            if outcome == "taken_over":
                await exit_taken_over()
                return
            if outcome == "recovered":
                # 每日重置/采用别的客户端发布的会话：换好客户端继续轮询，
                # 不算一次失败，也不播报被顶号。
                self.arena_info.error_count = 0
                self.arena_info.loop_check = time.time()
                if self.arena_info.group_id:
                    run_group[self.arena_info.group_id] = self.arena_info.bot_id
                return True
            if outcome == "unavailable" and not await check_client(
                self.arena_info.client
            ):
                await exit_taken_over()
                return
        elif not await check_client(self.arena_info.client):
            await exit_taken_over()
            return

        if self.arena_info.error_count > 3:
            self.arena_info.error_count = 0
            await self.arena_info.notify(
                "竞技场监控异常退出",
                f"超过最大重试次数，竞技场监控已退出：{exc_value}",
            )
            return

        logger.error(
            f"竞技场{self.arena_info.user_id}发生错误，{exc_value}: {traceback}"
        )
        self.arena_info.loop_check = time.time()
        self.arena_info.error_count += 1
        if self.arena_info.group_id:
            run_group[self.arena_info.group_id] = self.arena_info.bot_id
        return True


class AreanUsePool:
    def __init__(self) -> None:
        self.jjc_info: Dict[int, Arena] = {}
        self.jjc_info_group: Dict[int, Arena] = {}

    def generate_arena(self, qq_id: int, group_id: Optional[int] = None) -> Arena:
        if qq_id not in self.jjc_info:
            self.jjc_info[qq_id] = Arena(qq_id)
        if group_id is not None:
            if (
                group_id not in self.jjc_info_group
                or self.jjc_info_group[group_id].user_id != qq_id
            ):
                self.jjc_info_group[group_id] = self.jjc_info[qq_id]
            return self.jjc_info_group[group_id]
        return self.jjc_info[qq_id]

    def get_arena(self, qq_id: int, group_id: Optional[int] = None) -> Optional[Arena]:
        if qq_id in self.jjc_info and self.jjc_info[qq_id].loop_check:
            return self.jjc_info[qq_id]
        elif (
            group_id in self.jjc_info_group and self.jjc_info_group[group_id].loop_check
        ):
            return self.jjc_info_group[group_id]
        return None

    def get_owned_arena(self, qq_id: int, platform: Optional[int] = None) -> Optional[Arena]:
        arena = self.jjc_info.get(qq_id)
        if not arena or not arena.loop_check:
            return None
        if platform is not None and arena.platform != platform:
            return None
        return arena

    def active_arenas(self) -> List[Arena]:
        seen = set()
        result = []
        for arena in list(self.jjc_info.values()) + list(self.jjc_info_group.values()):
            marker = id(arena)
            if marker in seen or not arena.loop_check:
                continue
            seen.add(marker)
            result.append(arena)
        return result

    def delete_arena(
        self, qq_id: int, group_id: Optional[int] = None
    ) -> Optional[Arena]:
        if qq_id in self.jjc_info:
            del self.jjc_info[qq_id]
        if group_id in self.jjc_info_group:
            del self.jjc_info_group[group_id]


arena_manager = AreanUsePool()

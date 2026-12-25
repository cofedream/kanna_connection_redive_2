import asyncio
import contextlib
import time
from collections import Counter
from dataclasses import dataclass
from typing import Dict, List

from loguru import logger

from pcr_account import SessionTakenOverError
from pcr_client import (
    BaseClient,
    DetailHttpError,
    LoadIndexResponse,
    NeedReLoginError,
    SessionExpiredError,
    check_client,
)
from pcr_client.response import (
    BattleInfo,
    ClanBattleLogListResponse,
    ClanBattleTopResponse,
)

from ..basedata import ItemID, NoticeType, stage_dict
from ..database.dal import pcr_sqla
from ..database.models import RecordDao
from ..errorclass import CancelledError
from ..util.runtime import run_group
from ..util import monitor_registry
from ..util.task_pool import PoolBase, PrioritizedQueryItemBase
from ..util.tools import anywhere_send
from ..util.auto_boss import clan_boss_info
from .base import find_item, format_bignum, format_precent
from .damage_correction import DamageCorrectionTracker, history_key
from .entry_tracker import EntryTracker

from traceback import format_exc


def estimate_carry_seconds(hp, raw_damage, start_time, battle_time):
    """估算一次击破获得的返秒（持越し時間），无法确定时返回 None。

    数据来源：clan_battle/timeline_report + clan_battle/battle_log_list。
    - start_time(start_remain_time)：本刀开场剩余时间。整刀为 90，补偿刀为补偿时长
      （<90；满补 90s 的补偿刀同样是 90）。
    - battle_time：本刀实际用时。战斗内打死 BOSS 时 < start_time，打满/用完 = start_time。
    - raw_damage(record.total_damage)：本刀计入 BOSS 的伤害，已按 BOSS 剩余血量封顶
      （units 伤害之和才是含溢出的原始伤害）。
    - hp：击杀前 BOSS 剩余血量。

    现行规则（2021-07 后）：
    - 整刀击杀：返秒 = 击杀时剩余时间 + 20s = 110 - battle_time。
      此时 total_damage 已封顶到剩余血量，hp/raw == 1，下面公式自然退化为此结果。
    - 合刀结算（battle_time == 90，本刀模拟内未击杀）：返秒 = 90*(1-hp/raw) + 20s，
      即 110 - 90*hp/raw。
    - 补偿刀击杀（start_time < 90）：不产生新返秒。
    - 上限 90s；整数写法 110 - floor(x) 即 ceil(110 - x)。

    已知盲区：满补（90s）补偿刀的 start_time 与整刀相同，API 无法区分
    （battle_type 实测也不区分整刀/补偿刀），这里按整刀估价，接受误报。
    """
    if (not isinstance(hp, int) or not isinstance(raw_damage, int)
            or not 0 < hp <= raw_damage or start_time != 90
            or not isinstance(battle_time, int) or not 0 <= battle_time <= 90):
        return None
    # ceil(110 - elapsed * hp / damage), without floating-point rounding.
    return min(90, 110 - battle_time * hp // raw_damage)


class ClanBattle:
    def __init__(self, group_id: int) -> None:
        self.rank = 0  # 会战排名
        self.lap_num = 0  # 周目（会战周目，boss可能多一周目）
        self.loop_num = 0  # 循环编号
        self.error_count = 0  # 失败计数
        self.loop_check = 0  # 循环检查(时间戳)
        self.group_id = group_id
        self.notice_dao = []
        self.notice_tree = []
        self.notice_fighter = []
        self.notice_subscribe = []
        self.boss = [Boss(), Boss(), Boss(), Boss(), Boss()]
        self.clan_name = ""
        self.period = ""
        self.monitor_name = ""  # 监控人 QQ 昵称（官方机器人拿不到群名片时可能为空）
        self.account_name = ""  # 监控账号的游戏昵称（开监控登录时刷新）
        self.damage_correction = DamageCorrectionTracker()
        self.entry_lock = asyncio.Lock()
        self.entries = EntryTracker('')
        self.client = None
        # 下一次需要会话时用来重新向 pcr-account 查询/采用共享登录会话。
        self.account = None
        self.client_provider = None
        # 下一轮是否要抓战斗日志入库：监控（重）启动时要回填，入库失败时要重试，
        # 其余没有新刀的空转轮次直接跳过，省掉 battle_log_list 请求。
        self.record_pending = True
        # 本轮击破播报的返秒估算数据：key -> (start_remain_time, battle_time, 本刀计入伤害)。
        # 由 add_record 抓详细战报时填充，供 record_change 估返秒用。
        self.report_timings = {}

    async def init(
        self,
        client: BaseClient,
        user_id: int,
        bot_id: int,
        *,
        account=None,
        client_provider=None,
    ):
        self.loop_num += 1
        self.record_pending = True  # 重开监控时先补一轮战报入库
        self.client = client
        self.account = account
        self.client_provider = client_provider
        self.bot_id = bot_id
        self.user_id = user_id
        for _ in range(3):
            with contextlib.suppress(Exception):
                home_index = await self.client.home_index()
                self.clan_id = home_index.user_clan.clan_id
                self.coin = await self.get_coin()
                clan_battle_top = await self.get_clanbattle_top()
                break
        else:
            home_index = await self.client.home_index()
            self.clan_id = home_index.user_clan.clan_id
            self.coin = await self.get_coin()
            clan_battle_top = await self.get_clanbattle_top()

        self.clan_battle_id = clan_battle_top.clan_battle_id
        async with self.entry_lock:
            self.entries = EntryTracker(
                f'{self.clan_id}:{self.clan_battle_id}',
                await pcr_sqla.get_battle_entries(self.group_id),
            )
            for history in sorted(clan_battle_top.damage_history or [], key=lambda h: h.create_time):
                self.entries.settle(history)
            await pcr_sqla.save_battle_entries(self.group_id, self.entries.dump())
        self.clan_name = clan_battle_top.user_clan.clan_name
        self.lap_num = clan_battle_top.lap_num
        self.period = clan_boss_info.lap2stage(self.lap_num)
        self.refresh_latest_time(clan_battle_top)
        self.damage_correction.reset(clan_battle_top)
        self.members: Dict[int, str] = await self.all_member()
        # 落盘登记：进程重启后靠它补发「监控已退出」，否则监控静默消失。
        monitor_registry.register(
            monitor_registry.KIND_CLAN,
            self.group_id,
            bot_id=bot_id,
            user_id=user_id,
            loop_num=self.loop_num,
            account_name=self.account_name,
        )

    async def ensure_client(self) -> BaseClient:
        """下一次需要会话时采用/重新获取共享登录会话，必要时换用新客户端。

        监控只在启动时拿一次客户端；跨过每日重置或别的插件登录并发布了新会话
        后，下一次轮询先走这里：通过 pcr-account 的查询路径采用有效共享会话，
        每日重置后安全重登。被顶号时 ``pcr-account`` 抛
        :class:`SessionTakenOverError`，交给退出路径按顶号处理。
        """
        provider = getattr(self, "client_provider", None)
        if provider is None:
            return self.client
        self.client = await provider(self.account)
        return self.client

    async def renew_session_on_error(self, exc_value) -> str:
        """监控出错时判断会话能否惰性恢复，还是已被顶号应退出。

        返回：

        - ``"recovered"``：出错原因是会话过期（每日重置）或当前客户端已失效，
          且已经重新取得/采用可用的共享会话，换好客户端后继续轮询；
        - ``"taken_over"``：共享会话已被顶号失效，调用方应退出，不能自动重登；
        - ``"alive"``：会话没有恢复出替代客户端，但也不是顶号（例如网络错误、
          重登时网络失败），按普通错误重试并累计失败次数；
        - ``"unavailable"``：没有接入共享会话（台服/旧对象），由调用方沿用旧的
          探活逻辑判断。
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

    async def get_coin(self) -> int:
        load_index: LoadIndexResponse = await self.client.load_index()
        # 顺手刷新游戏昵称（玩家改名后绑定时写入的 account.name 会过期）
        user_info = load_index.user_info
        if user_info and user_info.user_name:
            self.account_name = user_info.user_name
        return find_item(load_index.item_list, ItemID.clanbattle_coin.value)

    async def get_clanbattle_top(self) -> ClanBattleTopResponse:
        try:
            return await self.client.clan_battle_top(self.clan_id, self.coin)
        except Exception:
            self.coin = await self.get_coin()  # 更新coin
            return await self.client.clan_battle_top(self.clan_id, self.coin)

    async def refresh_fighter_num(self, lap_num: int, order: int) -> int:
        boss = self.boss[order - 1]
        try:
            if boss.current_hp:
                reload_detail_info = await self.client.clan_battle_detail_info(
                    self.clan_id, self.clan_battle_id, lap_num, order
                )
                async with self.entry_lock:
                    added = self.entries.observe(order, lap_num, reload_detail_info.fighter_num, int(time.time()))
                    await pcr_sqla.save_battle_entries(self.group_id, self.entries.dump())
                    boss.fighter_num = len(self.entries.bosses.get(str(order), {}).get('entries', []))
                    return boss.fighter_num if added else 0
        except DetailHttpError as e:
            # 网关 5xx/网络抖动属于预期内的失败：本轮跳过，下一轮自动重试。
            # 只记一条简短 WARNING，避免 loguru 打出整条 asyncio 调用栈。
            logger.warning(f'读取或保存进刀计时失败（网络异常，本轮跳过）：{e}')
            return 0
        except Exception:
            # 非网络异常说明进刀计时逻辑或数据库可能真有 bug，保留 ERROR 和堆栈。
            logger.exception('读取或保存进刀计时失败')
            return 0
        return 0  # 0不播报，没改变不报，改变了是0也不报

    async def get_battle_log(self, page: int) -> ClanBattleLogListResponse:
        return await self.client.clan_battle_log(page, self.clan_battle_id)

    async def add_record(self, loop_num: int) -> bool:
        """抓取战斗日志并入库。

        返回 True 表示本轮已处理完（含"没有新战报"），False 表示失败，
        调用方通过 record_pending 在下一轮重试。
        """
        log_list: List[BattleInfo] = []
        dao_list = []
        try:
            # 故意不做轮内重试，失败了留给下一轮（record_pending）
            log_temp = await self.get_battle_log(1)  # 获取最大页数
            if not log_temp.battle_list:
                return True  # 数据空

            latest_time = await pcr_sqla.get_latest_time(self.group_id)
            existing_keys = await pcr_sqla.get_record_keys_at(self.group_id, latest_time)
            for page in range(log_temp.max_page, 0, -1):
                log = await self.get_battle_log(page)
                if not log.battle_list:
                    continue
                if log.battle_list[-1].battle_end_time < latest_time:
                    break
                log_list += log.battle_list[::-1]
            key_counts = Counter(
                (r.target_viewer_id, r.lap_num, r.order_num, r.battle_end_time)
                for r in log_list
            )
            self.damage_correction.invalidate_keys(
                {key for key, count in key_counts.items() if count > 1}
            )
            for record in log_list[::-1]:
                if loop_num != self.loop_num:
                    raise CancelledError
                time = record.battle_end_time
                key = (record.target_viewer_id, record.lap_num, record.order_num, time)
                if time >= latest_time and key not in existing_keys:
                    record_dao = await self.general_single_record(
                        record, time, allow_damage_correction=key_counts[key] == 1
                    )
                    dao_list.append(record_dao)
            if dao_list:
                await pcr_sqla.add_record(dao_list)
        except CancelledError:
            raise  # 监控被取消，交给 do_single / ClanbattleHandle 收尾
        except DetailHttpError as e:
            # 网关 5xx/网络抖动属于预期内的失败：下一轮自动重试，不刷整条调用栈。
            logger.warning(f'抓取出刀记录失败（网络异常，下轮重试）：{e}')
            return False
        except Exception:
            logger.exception('抓取出刀记录失败，下轮重试')
            return False
        return True

    async def general_single_record(
        self, record: BattleInfo, time: int, allow_damage_correction: bool = True
    ) -> RecordDao:
        pcrid = record.target_viewer_id
        time_line = await self.client.time_line_report(
            pcrid, self.clan_battle_id, record.battle_log_id
        )
        if allow_damage_correction:
            # 顺手缓存详细战报的时间信息，供 record_change 的击破播报估算返秒。
            # key 与 damage_correction.history_key 一致：
            # (pcrid, 周目, boss, battle_end_time == damage_history.create_time)。
            self.report_timings[(pcrid, record.lap_num, record.order_num, time)] = (
                time_line.start_remain_time, time_line.battle_time, record.total_damage,
            )
        temp_dict = {
            "group_id": self.group_id,
            "battle_log_id": time % 10000000,  # 这玩意居然会重复，受不了，直接取时间
            "name": record.user_name,
            "lap": record.lap_num,
            "boss": record.order_num,
            "damage": (
                self.damage_correction.record_damage(record)
                if allow_damage_correction else record.total_damage
            ),
            "time": time,
            "pcrid": pcrid,
            "remain_time": time_line.start_remain_time,
            "battle_time": time_line.battle_time,
            "flag": (
                1
                if time_line.battle_time < time_line.start_remain_time
                else (0.5 if time_line.start_remain_time < 90 else 0)
            ),
        }
        for i, unit in enumerate(record.units):
            temp_dict[f"unit{i+1}"] = unit.unit_id
            temp_dict[f"unit{i+1}_level"] = unit.unit_level
            temp_dict[f"unit{i+1}_damage"] = unit.damage
            temp_dict[f"unit{i+1}_rarity"] = unit.unit_rarity
            temp_dict[f"unit{i+1}_rank"] = unit.promotion_level
            temp_dict[f"unit{i+1}_unique_equip"] = (
                unit.unique_equip_slot[0].enhancement_level
                if unit.unique_equip_slot
                else 0
            )
        return RecordDao(**temp_dict)

    async def notice_text(self, order: int, lap: int, item: int) -> str:
        if not (info := await pcr_sqla.get_notice(item, self.group_id, order, lap)):
            return ""

        # 清除需通知成员
        await pcr_sqla.delete_notice(item, self.group_id, order, lap=lap)

        if item == NoticeType.apply.value:
            return ""

        notice_users = " ".join([f"[CQ:at,qq={notice.user_id}]" for notice in info])

        if item == NoticeType.subscribe.value:
            return f"{notice_users}\n你们预约的{order}王出现了"
        if item == NoticeType.tree.value:
            return "以下成员将自动下树：\n" + notice_users

    async def send_notice(self, types: List[int]):
        if NoticeType.subscribe.value in types:
            await anywhere_send(
                "\n".join(self.notice_subscribe), self.group_id, self.bot_id
            )
            self.notice_subscribe.clear()
        if NoticeType.fighter.value in types:
            await anywhere_send(
                "\n".join(self.notice_fighter), self.group_id, self.bot_id
            )
            self.notice_fighter.clear()
        if NoticeType.dao.value in types:
            await anywhere_send(
                "\n".join(self.notice_dao[::-1]), self.group_id, self.bot_id
            )
            self.notice_dao.clear()
        if NoticeType.tree.value in types:
            await anywhere_send("\n".join(self.notice_tree), self.group_id, self.bot_id)
            self.notice_tree.clear()

    async def refresh_boss(self, clan_battle_top: ClanBattleTopResponse) -> bool:
        change = False
        # 获取当前血量,当前王数
        for i, boss in enumerate(self.boss):
            current_boss = clan_battle_top.boss_info[i]
            # 通知预约
            if current_boss.current_hp and (
                subscribe_text := await self.notice_text(
                    current_boss.order_num,
                    current_boss.lap_num,
                    NoticeType.subscribe.value,
                )
            ):
                self.notice_subscribe.append(subscribe_text)
                # 查看当前出刀人数
            if (
                current_boss.current_hp != boss.current_hp
                or current_boss.lap_num != boss.lap_num
            ):
                change = True
                boss.refresh(current_boss.current_hp, current_boss.lap_num,
                             current_boss.order_num, current_boss.max_hp)
            if fighter_num := await self.refresh_fighter_num(
                current_boss.lap_num, current_boss.order_num
            ):
                self.notice_fighter.append(self.entries.describe(i + 1, int(time.time())))
        return change

    async def record_change(self, clan_battle_top: ClanBattleTopResponse):
        async with self.entry_lock:
            for history in sorted(clan_battle_top.damage_history or [], key=lambda h: h.create_time):
                self.entries.settle(history)
            await pcr_sqla.save_battle_entries(self.group_id, self.entries.dump())
            for order, boss in enumerate(self.boss, 1):
                boss.fighter_num = len(self.entries.bosses.get(str(order), {}).get('entries', []))
        histories = self.damage_correction.update(clan_battle_top)
        # 出刀详情入库（战报/催刀都依赖这张表）。这一步同时抓取
        # time_line_report 填好 report_timings，下面击破播报才能算返秒。
        # 没有新刀的空转轮次没必要每轮都翻战斗日志：只有出现新 history、
        # 上一轮入库失败（record_pending）或监控刚启动需要回填时才抓。
        if histories or self.record_pending:
            self.report_timings.clear()
            self.record_pending = not await self.add_record(self.loop_num)
        for history in histories:
            damage = self.damage_correction.history_damage(history)
            if history.kill:
                message = f"{history.name}对{history.lap_num}周目{history.order_num}王造成{damage}伤害并击破"
                key = history_key(history)
                # 补偿刀或数据缺失时 estimate_carry_seconds 返回 None，只播报伤害与击破。
                timing = self.report_timings.get(key)
                seconds = None
                if timing is not None:
                    start, elapsed, raw = timing
                    seconds = estimate_carry_seconds(
                        self.damage_correction.cap_for(key), max(raw, history.damage), start, elapsed,
                    )
                if seconds is not None:
                    message += f"，预计返秒{seconds}s"
                self.notice_dao.append(message + '。')
            else:
                self.notice_dao.append(
                    f"{history.name}对{history.lap_num}周目{history.order_num}王造成了{damage}点伤害。"
                )
            # 通知挂树，清空申请出刀
            if history.kill:
                if offtree_text := await self.notice_text(
                    history.order_num, 0, NoticeType.tree.value
                ):
                    self.notice_tree.append(offtree_text)
                await self.notice_text(history.order_num, 0, NoticeType.apply.value)

        self.refresh_latest_time(clan_battle_top)

    async def reconcile_damage(self):
        # A detailed report can become visible after top was fetched in the
        # previous iteration. Fix that already-saved row as well as new inserts.
        pending = dict(self.damage_correction.pending_caps)
        if pending:
            await pcr_sqla.correct_kill_damage(self.group_id, pending)
            for key, cap in pending.items():
                if self.damage_correction.pending_caps.get(key) == cap:
                    del self.damage_correction.pending_caps[key]

    async def all_member(self):
        clan = await self.client.clan_info(self.clan_id)
        return {player.viewer_id: player.name for player in clan.clan.members}

    def refresh_latest_time(self, clan_battle_top: ClanBattleTopResponse) -> int:
        self.latest_time = (
            clan_battle_top.damage_history[0].create_time
            if clan_battle_top.damage_history
            else 0
        )

    def general_boss(self) -> str:
        return (
            "当前进度："
            + f"{self.period}面{stage_dict[self.period]}阶段\n"
            + "\n".join(boss.boss_info() + ('\n' + detail if (detail := self.entries.describe(i, int(time.time()))) else '')
                        for i, boss in enumerate(self.boss, 1))
        )


class Boss:
    def __init__(self) -> None:
        self.stage = 0
        self.order = 0
        self.max_hp = 0
        self.lap_num = 0
        self.stage_num = 0
        self.current_hp = 0
        self.fighter_num = 0

    def refresh(self, current_hp, lap_num, order, max_hp):
        self.current_hp = current_hp
        self.lap_num = lap_num
        self.order = order
        self.max_hp = max_hp
        self.stage = clan_boss_info.lap2stage(lap_num)
        self.stage_num = stage_dict[self.stage]

    def boss_info(self):
        msg = f"{self.lap_num}周目{self.order}王: "
        if self.current_hp:
            msg += f"HP: {format_bignum(self.current_hp)}/{format_bignum(self.max_hp)} {format_precent(self.current_hp/self.max_hp)}"
        else:
            msg += "无法挑战"
        return msg


@dataclass
class ClanbattleItem:
    clan_info: ClanBattle
    loop_num: int


class PrioritizedQueryItem(PrioritizedQueryItemBase):
    data: ClanbattleItem


class ClanBattlePool(PoolBase):
    async def do_single(self, item: PrioritizedQueryItem):
        clan_info: ClanBattle = item.data.clan_info
        loop_num: int = item.data.loop_num
        async with ClanbattleHandle(clan_info, loop_num):
            if loop_num != clan_info.loop_num:
                raise CancelledError

            # 惰性恢复：下一次需要会话时再取/采用共享会话并替换客户端。每日重置
            # 后在这里安全重登；已有别的插件发布有效会话时直接采用，不重复登录。
            ensure_client = getattr(clan_info, "ensure_client", None)
            if ensure_client is not None:
                await ensure_client()

            clan_info.loop_check = time.time()
            # 刷新存活时间，重启后可以据此估算监控是在哪一刻断的。
            monitor_registry.heartbeat(
                monitor_registry.KIND_CLAN, clan_info.group_id, loop_num
            )

            # 初始化
            clan_battle_top = await clan_info.get_clanbattle_top()
            clan_info.lap_num = clan_battle_top.lap_num
            clan_info.rank = clan_battle_top.period_rank

            # 换面提醒
            if clan_battle_top.lap_num:  # 有时候网络不好这个就直接是none了
                if clan_info.period < (
                    temp := clan_boss_info.lap2stage(clan_battle_top.lap_num)
                ):
                    await anywhere_send(
                        f"会战阶段从{clan_info.period}面到了{temp}面，请注意轴的切换喵",
                        clan_info.group_id,
                        clan_info.bot_id,
                    )
                    clan_info.period = temp

                    # 刷新状态，提醒预约
            await clan_info.refresh_boss(clan_battle_top)
            await clan_info.send_notice(
                [NoticeType.subscribe.value, NoticeType.fighter.value]
            )

            # Damage histories can change even when a snapshot's HP does not.
            await clan_info.record_change(clan_battle_top)
            await clan_info.send_notice(
                [NoticeType.dao.value, NoticeType.tree.value]
            )
            await clan_info.reconcile_damage()
            clan_info.error_count = 0
        asyncio.create_task(
            self.add_task(
                PrioritizedQueryItem(data=ClanbattleItem(clan_info, loop_num)),
                int(time.time() - clan_info.loop_check),
                True,
                f"会战群{str(clan_info.group_id)}",
            )
        )


class ClanbattleHandle:
    def __init__(self, clan_info: ClanBattle, loop_num: int) -> None:
        self.clan_info = clan_info
        self.loop_num = loop_num

    async def __aenter__(self):
        run_group[self.clan_info.group_id] = self.clan_info.bot_id
        self.clan_info.loop_check = time.time()
        return self

    async def __aexit__(self, exc_type, exc_value, traceback):
        if exc_type is None:
            return

        self.clan_info.loop_check = 0
        if self.clan_info.group_id in run_group:
            del run_group[self.clan_info.group_id]

        # 停机时任务被 cancel：别把 CancelledError 当成可恢复错误吞掉（否则监控
        # 静默消失甚至卡住停机），登记留在盘上，由重启后的补播统一播报退出。
        if isinstance(exc_value, asyncio.CancelledError):
            return False

        if self.loop_num != self.clan_info.loop_num:
            monitor_registry.unregister(
                monitor_registry.KIND_CLAN, self.clan_info.group_id, self.loop_num
            )
            await anywhere_send(
                f"#编号HN000{self.loop_num}监控已关闭",
                self.clan_info.group_id,
                self.clan_info.bot_id,
            )
            return

        async def exit_taken_over():
            monitor_registry.unregister(
                monitor_registry.KIND_CLAN, self.clan_info.group_id, self.loop_num
            )
            await anywhere_send(
                "当前账号被顶号，出刀监控已退出",
                self.clan_info.group_id,
                self.clan_info.bot_id,
            )

        recover = getattr(self.clan_info, "renew_session_on_error", None)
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
                self.clan_info.error_count = 0
                self.clan_info.loop_check = time.time()
                run_group[self.clan_info.group_id] = self.clan_info.bot_id
                return True
            if outcome == "unavailable" and not await check_client(
                self.clan_info.client
            ):
                await exit_taken_over()
                return
        elif not await check_client(self.clan_info.client):
            await exit_taken_over()
            return

        if self.clan_info.error_count > 3:
            self.clan_info.error_count = 0
            monitor_registry.unregister(
                monitor_registry.KIND_CLAN, self.clan_info.group_id, self.loop_num
            )
            await anywhere_send(
                f"超过最大重试次数，出刀监控已退出,{exc_value}: {traceback}",
                self.clan_info.group_id,
                self.clan_info.bot_id,
            )
            return

        logger.error(
            f"公会战{self.clan_info.user_id}发生错误，{exc_value}: {traceback}"
        )
        print(format_exc())
        self.clan_info.loop_check = time.time()
        self.clan_info.error_count += 1
        run_group[self.clan_info.group_id] = self.clan_info.bot_id
        return True

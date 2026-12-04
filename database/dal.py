import time
from datetime import datetime, timedelta, timezone
from typing import List, Optional, Union

from sqlalchemy import asc, delete, desc, update
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.future import select
from sqlalchemy.orm import sessionmaker
from sqlmodel import SQLModel, func

from ..basedata import FilePath, NoticeType
from .models import (
    BattleEntryState,
    ArenaSetting,
    ClanBattleKPI,
    ClanBattleMember,
    DataBase,
    GrandDefenceCache,
    NoticeCache,
    PlayerUnit,
    RecordDao,
    SLDao,
    SupportUnit,
)


def pcr_date(timeStamp: int) -> datetime:
    now = datetime.fromtimestamp(timeStamp, tz=timezone(timedelta(hours=8)))
    if now.hour < 5:
        now -= timedelta(days=1)
    return now.replace(hour=5, minute=0, second=0, microsecond=0)  # 用5点做基准


class SQALA:
    async def get_battle_entries(self, group_id):
        async with self.async_session() as session:
            row = await session.get(BattleEntryState, group_id)
            return row.state if row else ''

    async def save_battle_entries(self, group_id, state):
        async with self.async_session() as session:
            async with session.begin():
                await session.merge(BattleEntryState(group_id=group_id, state=state))

    def __init__(self, url: str):
        self.url = f"sqlite+aiosqlite:///{url}"
        self.engine = create_async_engine(
            self.url,
            pool_recycle=1500,  # 连接回收时间
            pool_pre_ping=True,  # 使用前检查连接是否有效
            echo=False,  # 关闭 SQL 日志减少内存
        )
        self.async_session = sessionmaker(
            self.engine, expire_on_commit=False, class_=AsyncSession
        )

    async def refresh(self, table: SQLModel, day: int, group_id: Optional[int] = 0):
        async with self.async_session() as session:
            async with session.begin():
                date = pcr_date(datetime.now().timestamp())
                time = date - timedelta(days=day)
                sql = delete(table).where(table.time < time.timestamp())
                if group_id:
                    sql = sql.filter(table.group_id == group_id)
                await session.execute(sql)

    async def create_all(self):
        async with self.engine.begin() as conn:
            await conn.run_sync(DataBase.metadata.create_all)

    # 会战部分
    async def add_record(self, dao_list: List[RecordDao]):
        async with self.async_session() as session:
            async with session.begin():
                session.add_all(dao_list)

    async def correct_kill_damage(self, group_id: int, caps: dict):
        async with self.async_session() as session:
            async with session.begin():
                for (pcrid, lap, boss, timestamp), cap in caps.items():
                    result = await session.execute(
                        select(RecordDao).where(
                            RecordDao.group_id == group_id,
                            RecordDao.pcrid == pcrid,
                            RecordDao.lap == lap,
                            RecordDao.boss == boss,
                            RecordDao.time == timestamp,
                        )
                    )
                    records = result.scalars().all()
                    if len(records) == 1 and records[0].damage > cap:
                        records[0].damage = cap

    async def get_record_keys_at(self, group_id: int, timestamp: int) -> set:
        async with self.async_session() as session:
            result = await session.execute(
                select(RecordDao.pcrid, RecordDao.lap, RecordDao.boss, RecordDao.time).where(
                    RecordDao.group_id == group_id, RecordDao.time == timestamp
                )
            )
            return {tuple(row) for row in result.all()}

    async def get_history(self, id: int, group_id: int) -> RecordDao:
        async with self.async_session() as session:
            async with session.begin():
                result = await session.execute(
                    select(RecordDao).where(
                        RecordDao.battle_log_id == id, RecordDao.group_id == group_id
                    )
                )
                return result.scalars().one_or_none()

    async def get_latest_time(self, group_id: int) -> int:
        async with self.async_session() as session:
            async with session.begin():
                result = await session.execute(
                    select(func.max(RecordDao.time)).where(
                        RecordDao.group_id == group_id
                    )
                )
                return result.fetchone()[0] or 0

    async def get_player_records(
        self, pcrid: int, day: int, group_id: int
    ) -> List[RecordDao]:
        latest_time = await self.get_latest_time(group_id)
        async with self.async_session() as session:
            async with session.begin():
                date = pcr_date(latest_time)
                start_day = date - timedelta(days=day)
                result = await session.execute(
                    select(RecordDao)
                    .where(
                        RecordDao.time >= start_day.timestamp(),
                        RecordDao.time <= latest_time,
                        RecordDao.pcrid == pcrid,
                        RecordDao.group_id == group_id,
                    )
                    .order_by(asc(RecordDao.time))
                )
                return result.scalars().all()

    async def get_clan_day(self, group_id: int) -> int:
        latest_time = await self.get_latest_time(group_id)
        async with self.async_session() as session:
            async with session.begin():
                date = pcr_date(latest_time)
                start_day = date - timedelta(days=5)
                result = await session.execute(
                    select(func.min(RecordDao.time)).where(
                        RecordDao.time >= start_day.timestamp(),
                        RecordDao.time <= latest_time,
                        RecordDao.group_id == group_id,
                    )
                )
                time = result.fetchone()[0] or 0
                return ((latest_time - time) // (3600 * 24)) + 1

    async def get_max_dao(self, group_id: int) -> int:
        day = await self.get_clan_day(group_id)
        return day * 3

    async def get_all_records(self, group_id: int) -> List[RecordDao]:
        latest_time = await self.get_latest_time(group_id)
        async with self.async_session() as session:
            async with session.begin():
                date = pcr_date(latest_time)
                start_day = date - timedelta(days=5)
                result = await session.execute(
                    select(RecordDao).where(
                        RecordDao.time >= start_day.timestamp(),
                        RecordDao.time <= latest_time,
                        RecordDao.group_id == group_id,
                    )
                )
                return result.scalars().all()

    async def get_day_rcords(self, timestamp: int, group_id: int) -> List[RecordDao]:
        date = pcr_date(timestamp)
        tomorrow = date + timedelta(days=1)
        async with self.async_session() as session:
            async with session.begin():
                result = await session.execute(
                    select(RecordDao).where(
                        RecordDao.time >= date.timestamp(),
                        RecordDao.time <= tomorrow.timestamp(),
                        RecordDao.group_id == group_id,
                    )
                )
                return result.scalars().all()

    async def clanbattle_name2pcrid(self, group_id: int, name: str) -> List[int]:
        latest_time = await self.get_latest_time(group_id)
        date = pcr_date(latest_time)
        start_day = date - timedelta(days=5)
        async with self.async_session() as session:
            async with session.begin():
                result = await session.execute(
                    select(RecordDao.pcrid)
                    .where(
                        RecordDao.time >= start_day.timestamp(),
                        RecordDao.time <= latest_time,
                        RecordDao.name == name,
                        RecordDao.group_id == group_id,
                    )
                    .distinct()
                )
                return result.scalars().all()

    async def correct_dao(self, dao_id: int, flag: int, group_id: int):
        async with self.async_session() as session:
            async with session.begin():
                result = await session.execute(
                    select(RecordDao).where(
                        RecordDao.battle_log_id == dao_id,
                        RecordDao.group_id == group_id,
                    )
                )
                if result.scalar_one_or_none():
                    await session.execute(
                        update(RecordDao)
                        .where(
                            RecordDao.battle_log_id == dao_id,
                            RecordDao.group_id == group_id,
                        )
                        .values(flag=flag)
                    )
                    return True
        return False

    # 通知部分
    async def get_notice(
        self,
        item: int,
        group_id: int,
        boss: Optional[int] = None,
        lap: Optional[int] = None,
        user_id: Optional[int] = None,
    ) -> List[NoticeCache]:
        async with self.async_session() as session:
            async with session.begin():
                sql = select(NoticeCache).where(
                    NoticeCache.notice_type == item,
                    NoticeCache.group_id == group_id,
                    NoticeCache.time >= int(time.time()) - 24 * 3600,
                )
                if boss:
                    sql = sql.filter(NoticeCache.boss == boss)
                if lap:
                    sql = sql.filter(NoticeCache.lap <= lap)
                if user_id:
                    sql = sql.filter(NoticeCache.user_id == user_id)
                result = await session.execute(sql)
                return result.scalars().all()

    async def delete_notice(
        self,
        item: int,
        group_id: int,
        boss: Optional[int] = None,
        user_id: Optional[int] = None,
        lap: Optional[int] = None,
    ):
        async with self.async_session() as session:
            async with session.begin():
                sql = delete(NoticeCache).where(
                    NoticeCache.notice_type == item, NoticeCache.group_id == group_id
                )
                if boss:
                    sql = sql.filter(NoticeCache.boss == boss)
                if lap:
                    sql = sql.filter(NoticeCache.lap <= lap)
                if user_id:
                    sql = sql.filter(NoticeCache.user_id == user_id)
                await session.execute(sql)

    async def add_notice(self, notice: NoticeCache):
        async with self.async_session() as session:
            async with session.begin():
                notice.time = int(time.time())
                if notice.notice_type == NoticeType.subscribe.value:
                    if await self.get_notice(
                        notice.notice_type,
                        notice.group_id,
                        notice.boss,
                        user_id=notice.user_id,
                    ):
                        await session.execute(
                            update(NoticeCache)
                            .where(
                                NoticeCache.notice_type == notice.notice_type,
                                NoticeCache.group_id == notice.group_id,
                                NoticeCache.boss == notice.boss,
                                NoticeCache.user_id == notice.user_id,
                            )
                            .values(text=notice.text, lap=notice.lap)
                        )
                        return
                elif await self.get_notice(
                    notice.notice_type, notice.group_id, user_id=notice.user_id
                ):
                    await session.execute(
                        update(NoticeCache)
                        .where(
                            NoticeCache.notice_type == notice.notice_type,
                            NoticeCache.group_id == notice.group_id,
                            NoticeCache.user_id == notice.user_id,
                        )
                        .values(boss=notice.boss, text=notice.text, time=notice.time)
                    )
                    return

                await session.merge(notice)

    async def add_sl(self, sl: SLDao) -> bool:
        async with self.async_session() as session:
            async with session.begin():
                if await self.check_sl(sl.user_id, sl.group_id):
                    return False
                await session.merge(sl)
                return True

    async def check_sl(self, uid: int, group_id: int) -> bool:
        async with self.async_session() as session:
            async with session.begin():
                result = await session.execute(
                    select(SLDao).where(
                        SLDao.user_id == uid,
                        SLDao.group_id == group_id,
                        SLDao.time > pcr_date(datetime.now().timestamp()).timestamp(),
                    )
                )
                return bool(result.scalar_one_or_none())

    async def get_kpis(self, group_id: int) -> List[ClanBattleKPI]:
        async with self.async_session() as session:
            async with session.begin():
                result = await session.execute(
                    select(ClanBattleKPI).where(ClanBattleKPI.group_id == group_id)
                )
                return result.scalars().all()

    async def add_kpi_special(self, kpi: ClanBattleKPI):
        async with self.async_session() as session:
            async with session.begin():
                kpi.time = int(time.time())
                await session.merge(kpi)

    async def delete_kpi(self, group_id: int, pcrid: Optional[int] = None):
        async with self.async_session() as session:
            async with session.begin():
                sql = delete(ClanBattleKPI).where(ClanBattleKPI.group_id == group_id)
                if pcrid:
                    sql = sql.filter(ClanBattleKPI.pcrid == pcrid)
                await session.execute(sql)

    # BOX部分
    async def refresh_player_units(
        self, unit_list: List[PlayerUnit], user_id: int, pcrid: Optional[int] = None
    ):
        """刷新某个账号的 BOX 缓存。

        多账号后同一个 QQ 可能存着多个号的 BOX，用 pcrid 区分，只覆盖本次
        刷新账号的数据；不传 pcrid 时保持旧行为，覆盖该 QQ 全部缓存。
        """
        async with self.async_session() as session:
            async with session.begin():
                sql = delete(PlayerUnit).where(PlayerUnit.user_id == user_id)
                if pcrid is not None:
                    sql = sql.where(PlayerUnit.pcrid == pcrid)
                await session.execute(sql)
                session.add_all(unit_list)

    async def get_player_units(
        self, user_id: int, pcrid: Optional[int] = None
    ) -> List[PlayerUnit]:
        async with self.async_session() as session:
            async with session.begin():
                sql = select(PlayerUnit).where(PlayerUnit.user_id == user_id)
                if pcrid is not None:
                    sql = sql.where(PlayerUnit.pcrid == pcrid)
                result = await session.execute(sql)
                return result.scalars().all()

    async def get_player_support_units(
        self, user_id: int, pcrid: Optional[int] = None
    ) -> List[PlayerUnit]:
        """取某个 QQ 的支援位缓存。

        ``pcrid`` 只用来过滤，不参与“算不算有缓存”的判断：传进来却一行都
        没有时，调用方需要知道是「真的没缓存」还是「缓存属于另一个账号」。
        因此这里只负责过滤掉非支援位（0 / NULL），账号归属交给
        ``support_cache.pick_cached_support`` 判断。

        ``pcrid=None`` 表示不限定账号（老的跨账号行为），返回该 QQ 全部支援位。
        """
        async with self.async_session() as session:
            async with session.begin():
                sql = select(PlayerUnit).where(
                    PlayerUnit.user_id == user_id,
                    PlayerUnit.support_position.is_not(None),
                    PlayerUnit.support_position != 0,
                )
                if pcrid is not None:
                    sql = sql.where(PlayerUnit.pcrid == pcrid)
                result = await session.execute(sql)
                return result.scalars().all()

    async def get_player_support_units_any_account(
        self, user_id: int
    ) -> List[PlayerUnit]:
        """该 QQ 所有账号的支援位缓存，用于「默认账号没缓存」时回退展示。"""
        return await self.get_player_support_units(user_id, pcrid=None)

    async def get_box_cache_owners(self) -> List[int]:
        """有 BOX 缓存的 QQ 列表。

        定时刷新只按这份名单走：只有真正用过 BOX/助战的人才会被刷，
        不会因为机器人里绑了号就挨个上线。
        """
        async with self.async_session() as session:
            async with session.begin():
                result = await session.execute(select(PlayerUnit.user_id).distinct())
                return list(result.scalars().all())

    async def refresh_support_units(
        self, support_list: List[SupportUnit], group_id: int
    ):
        async with self.async_session() as session:
            async with session.begin():
                await session.execute(
                    delete(SupportUnit).where(SupportUnit.group_id == group_id)
                )
                session.add_all(support_list)

    async def get_support_units(self, group_id: int) -> List[SupportUnit]:
        async with self.async_session() as session:
            async with session.begin():
                result = await session.execute(
                    select(SupportUnit).where(SupportUnit.group_id == group_id)
                )
                return result.scalars().all()

    # 成员部分
    async def add_member(self, member: ClanBattleMember):
        async with self.async_session() as session:
            async with session.begin():
                await session.merge(member)

    async def delete_member(self, group_id: int, user_id: int):
        async with self.async_session() as session:
            async with session.begin():
                await session.execute(
                    delete(ClanBattleMember).where(
                        ClanBattleMember.user_id == user_id,
                        ClanBattleMember.group_id == group_id,
                    )
                )

    async def get_group_member(self, group_id: int) -> List[ClanBattleMember]:
        async with self.async_session() as session:
            async with session.begin():
                result = await session.execute(
                    select(ClanBattleMember).where(
                        ClanBattleMember.group_id == group_id
                    )
                )
                return result.scalars().all()

    async def get_member_group(self, user_id: int) -> List[ClanBattleMember]:
        async with self.async_session() as session:
            async with session.begin():
                result = await session.execute(
                    select(ClanBattleMember).where(ClanBattleMember.user_id == user_id)
                )
                return result.scalars().all()

    async def get_clan_member(
        self, group_id: int, user_id: int
    ) -> Optional[ClanBattleMember]:
        async with self.async_session() as session:
            async with session.begin():
                result = await session.execute(
                    select(ClanBattleMember).where(
                        ClanBattleMember.group_id == group_id,
                        ClanBattleMember.user_id == user_id,
                    )
                )
                return result.scalar_one_or_none()

    async def update_clan_member_role(
        self, group_id: int, user_id: int, priority: int, group_name: str
    ):
        async with self.async_session() as session:
            async with session.begin():
                await session.merge(
                    ClanBattleMember(
                        group_id=group_id,
                        user_id=user_id,
                        group_name=group_name,
                        priority=priority,
                    )
                )

    # 竞技场设置
    async def init_jjc_setting(self, user_setting: ArenaSetting):
        async with self.async_session() as session:
            async with session.begin():
                if not await self.get_jjc_setting(user_setting.user_id):
                    session.add(user_setting)

    async def get_jjc_setting(self, user_id: int) -> Union[ArenaSetting, None]:
        async with self.async_session() as session:
            async with session.begin():
                result = await session.execute(
                    select(ArenaSetting).where(ArenaSetting.user_id == user_id)
                )
                return result.scalar_one_or_none()

    async def update_jjc_setting(self, user_id: int, update_valuse: dict):
        async with self.async_session() as session:
            async with session.begin():
                await session.execute(
                    update(ArenaSetting)
                    .where(ArenaSetting.user_id == user_id)
                    .values(**update_valuse)
                )

    # 公主竞技场防守缓存

    async def add_grand_cache(self, historys: List[GrandDefenceCache]):
        if not historys:
            return
        async with self.async_session() as session:
            async with session.begin():
                for history in historys[::-1]:
                    await session.merge(history)

    async def query_grand_cache(self, pcrid: int, row: int) -> Union[int, None]:
        async with self.async_session() as session:
            async with session.begin():
                result = await session.execute(
                    select(GrandDefenceCache.defence)
                    .where(
                        GrandDefenceCache.pcrid == pcrid, GrandDefenceCache.row == row
                    )
                    .order_by(desc(GrandDefenceCache.vs_time))
                )
                return int(result) if (result := result.scalars().first()) else result

    async def cache_latest_time(self, user_id: int) -> int:
        async with self.async_session() as session:
            async with session.begin():
                result = await session.execute(
                    select(func.max(GrandDefenceCache.vs_time)).where(
                        GrandDefenceCache.user_id == user_id
                    )
                )
                return result.scalar_one_or_none() or 0

    async def get_all_clan_groups(self):
        async with self.async_session() as session:
            async with session.begin():
                result = await session.execute(
                    select(
                        ClanBattleMember.group_id,
                        func.max(ClanBattleMember.group_name),
                        func.count(ClanBattleMember.user_id),
                    ).group_by(ClanBattleMember.group_id)
                )
                return result.all()


pcr_sqla = SQALA(str(FilePath.data.value / "data.db"))

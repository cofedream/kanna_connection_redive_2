from enum import Enum
from pathlib import Path
from .basedata import FilePath


class ClientSetting(Enum):
    """
    有关client的设置
    clanbattle_semaphore：会战查询最大并发量
    jjc_semaphore：会战查询最大并发量
    """

    clanbattle_max = 66
    jjc_max = 33


class JJCSetting(Enum):
    """
    竞技场设置
    buff_path：缓存储存路径
    query_local：作业网查询方法
    """

    buff_path = Path(__file__).parent.parent / "priconne" / "arena" / "buffer"
    query_local = True


class SupportQuerySetting(Enum):
    """
    助战 / BOX 缓存设置
    auto_refresh：会话还在时是否定时刷新 BOX 缓存（只刷已登录会话，不会顶号）
    refresh_interval_minutes：定时刷新间隔，单位分钟
    """

    auto_refresh = True
    refresh_interval_minutes = 30


class BossData(Enum):
    """
    会战boss数据
    use_online：是否使用在线接口获取的boss数据（读取 info_path 缓存，缺失时用默认数据）
    info_path：在线boss数据缓存路径
    """

    use_online = True
    info_path = FilePath.data.value / "boss_info.json"

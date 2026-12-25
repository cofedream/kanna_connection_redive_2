"""监控共用的共享登录会话恢复逻辑（出刀监控与竞技场监控）。

两个长驻监控都需要同一套语义（见 pcr-account 的 GLOSSARY 与 ADR 0004）：

- 下一次需要会话时通过 pcr-account 的查询路径**采用**共享登录会话并替换客户端；
- 每日重置后下一次需要会话时按原流程登录恢复；顶号失效时退出，不自动重挂；
- **网络错误不重登**：只有真正的会话失效/重置恢复才重新获取会话，网络/普通
  错误按普通错误重试；
- 用户重新发监控指令（显式动作）时，先按原流程取会话，失败后允许**强制重登**
  一次再重新挂起。

这个模块只依赖 pcr-account / pcr-client 的公开类型，不 import Hoshino、数据库
或联网客户端，测试可以直接加载。
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Callable, Optional

from pcr_account import SessionTakenOverError
from pcr_client import NeedReLoginError, SessionExpiredError, check_client


class SessionRecovery(str, Enum):
    """监控出错后的会话恢复结论。

    - ``RECOVERED``：会话失效/重置后已经重新取得或采用了可用会话，换好客户端继续；
    - ``TAKEN_OVER``：会话已被顶号失效，监控应退出且不能自动重挂；
    - ``RETRY``：不是顶号，也没有恢复出替代客户端（例如网络错误、恢复时登录失败），
      按普通错误重试并累计失败次数；
    - ``UNAVAILABLE``：监控没有接入共享登录会话（台服/旧对象），交回旧的探活判断。
      旧的 ``"alive"`` 字符串现在叫 ``RETRY``：它从来不代表会话仍然在线。
    """

    RECOVERED = "recovered"
    TAKEN_OVER = "taken_over"
    RETRY = "retry"
    UNAVAILABLE = "unavailable"

    def __str__(self) -> str:
        return self.value


_LEGACY_OUTCOMES = {
    "recovered": SessionRecovery.RECOVERED,
    "taken_over": SessionRecovery.TAKEN_OVER,
    # 旧恢复函数用 "alive" 表示“按普通错误重试”；兼容旧 stub 的返回值。
    "alive": SessionRecovery.RETRY,
    "retry": SessionRecovery.RETRY,
    "unavailable": SessionRecovery.UNAVAILABLE,
}


def _coerce_outcome(value: Any) -> SessionRecovery:
    if isinstance(value, SessionRecovery):
        return value
    return _LEGACY_OUTCOMES.get(str(value), SessionRecovery.RETRY)


class MonitorSession:
    """监控对象（ClanBattle / Arena）共用的会话来源与恢复方法。"""

    account: Any = None
    client: Any = None
    client_provider: Optional[Callable] = None

    def bind_session_source(self, account, client_provider=None) -> None:
        """保存账号与下一次需要会话时使用的查询入口。"""
        self.account = account
        self.client_provider = client_provider

    async def ensure_client(self):
        """下一次需要会话时采用/重新获取共享登录会话，必要时换用新客户端。

        通过 pcr-account 的查询路径采用有效共享会话；每日重置后安全登录；被顶号
        时抛 :class:`SessionTakenOverError`，交给退出路径按顶号处理。
        """
        provider = getattr(self, "client_provider", None)
        if provider is None:
            return self.client
        self.client = await provider(self.account)
        return self.client

    async def renew_session_on_error(self, exc_value) -> SessionRecovery:
        """监控出错时判断会话能否惰性恢复，还是已被顶号应退出。

        只有真正的会话失效（``SessionExpiredError`` / ``NeedReLoginError`` / 客户端
        被标成 ``session_invalid``）才重新获取会话；网络错误及其他普通错误直接
        返回 ``RETRY``，不会触发 ``ensure_client`` 里的查询/登录。
        """
        if getattr(self, "client_provider", None) is None:
            return SessionRecovery.UNAVAILABLE
        if isinstance(exc_value, SessionTakenOverError):
            return SessionRecovery.TAKEN_OVER
        session_error = isinstance(
            exc_value, (SessionExpiredError, NeedReLoginError)
        )
        if not session_error and getattr(
            getattr(self, "client", None), "session_invalid", False
        ):
            session_error = True
        if not session_error:
            # 网络错误/普通业务错误：不重新获取会话，按普通错误重试。
            return SessionRecovery.RETRY
        try:
            await self.ensure_client()
        except SessionTakenOverError:
            return SessionRecovery.TAKEN_OVER
        except Exception:
            return SessionRecovery.RETRY
        return SessionRecovery.RECOVERED


async def ensure_monitor_session(monitor):
    """轮询入口：下一次需要会话前先采用/重新获取共享会话。"""
    ensure = getattr(monitor, "ensure_client", None)
    if ensure is None:
        return getattr(monitor, "client", None)
    return await ensure()


async def recover_monitor_session(monitor, exc_value) -> SessionRecovery:
    """处理监控轮询异常，返回恢复结论；保留旧 stub 的兼容边界。"""
    recover = getattr(monitor, "renew_session_on_error", None)
    if recover is not None:
        try:
            outcome = _coerce_outcome(await recover(exc_value))
        except Exception:
            return SessionRecovery.RETRY
        if outcome is not SessionRecovery.UNAVAILABLE:
            return outcome
    # 没有接入共享会话的旧对象/台服：沿用原来的探活判断。
    if not await check_client(getattr(monitor, "client", None)):
        return SessionRecovery.TAKEN_OVER
    return SessionRecovery.RETRY


async def start_monitor_session(account, *, init, provider):
    """启动监控：先按原流程拿会话；失败后显式**强制重登**一次再重试。

    ``init(client)`` 负责用拿到的客户端初始化监控并返回需要的结果。显式动作
    （用户重新发【出刀监控】/【竞技场监控】）允许在启动时顶号重登，但只重试
    这一次；启动完成后的中途会话丢失由轮询/退出策略处理。
    """
    try:
        return await init(await provider(account))
    except Exception:
        return await init(await provider(account, True))


__all__ = [
    "MonitorSession",
    "SessionRecovery",
    "ensure_monitor_session",
    "recover_monitor_session",
    "start_monitor_session",
]

"""出刀/竞技场监控的共享会话恢复、启动与退出回归测试。

不启动 bot、不连数据库与游戏服：只加载 ``monitor_session`` 恢复逻辑和监控
命令/退出路径，用假客户端、假账号与假会话提供者验证外部行为。
"""

import asyncio
import time
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch

from pcr_account import SessionTakenOverError
from pcr_client import ApiException, NeedReLoginError, SessionExpiredError

from _helpers import (
    ROOT,
    load_class,
    load_function,
    load_methods,
    load_module,
    registry_stub,
)

_monitor = load_module("kanna_monitor_session", ROOT / "monitor_session.py")
MonitorSession = _monitor.MonitorSession
SessionRecovery = _monitor.SessionRecovery
start_monitor_session = _monitor.start_monitor_session
ensure_monitor_session = _monitor.ensure_monitor_session
recover_monitor_session = _monitor.recover_monitor_session


def _monitor_class(path, name):
    """加载真实的监控类并保留对 MonitorSession 的继承。"""
    return load_class(
        path,
        name,
        {"MonitorSession": MonitorSession},
        methods=set(),
        keep_bases=True,
    )


CLAN_MONITOR = _monitor_class(ROOT / "clanbattle" / "model.py", "ClanBattle")
ARENA_MONITOR = _monitor_class(ROOT / "jjckiller" / "model.py", "Arena")


class MonitorSessionTests(unittest.IsolatedAsyncioTestCase):
    """监控在下一次需要会话时采用共享会话，并且只在真正的会话失效时恢复。"""

    def make_monitor(self, provider, cls=MonitorSession):
        monitor = cls.__new__(cls)
        monitor.client = NS(name="old")
        monitor.account = NS(viewer_id=111, platform=0)
        monitor.client_provider = provider
        monitor.error_count = 0
        return monitor

    async def test_ensure_client_replaces_client_with_provider_result(self):
        new_client = NS(name="published-by-autopcr")
        seen = []

        async def provider(account):
            seen.append(account)
            return new_client

        monitor = self.make_monitor(provider)
        result = await monitor.ensure_client()

        self.assertIs(result, new_client)
        self.assertIs(monitor.client, new_client)
        self.assertEqual(seen, [monitor.account])

    async def test_ensure_client_without_provider_keeps_old_client(self):
        old_client = NS(name="old")
        monitor = MonitorSession.__new__(MonitorSession)
        monitor.client = old_client
        monitor.account = None
        monitor.client_provider = None

        self.assertIs(await monitor.ensure_client(), old_client)
        self.assertIs(monitor.client, old_client)

    async def test_ensure_client_surfaces_takeover(self):
        async def provider(account):
            raise SessionTakenOverError()

        monitor = self.make_monitor(provider)
        old_client = monitor.client
        with self.assertRaises(SessionTakenOverError):
            await monitor.ensure_client()
        self.assertIs(monitor.client, old_client)

    async def test_daily_reset_error_is_recovered_by_swapping_client(self):
        new_client = NS(name="relogin-after-reset")

        async def provider(account):
            return new_client

        monitor = self.make_monitor(provider)
        outcome = await monitor.renew_session_on_error(SessionExpiredError())

        self.assertIs(outcome, SessionRecovery.RECOVERED)
        self.assertIs(monitor.client, new_client)

    async def test_need_relogin_error_is_recovered_by_swapping_client(self):
        new_client = NS(name="relogin-after-need-relogin")

        async def provider(account):
            return new_client

        monitor = self.make_monitor(provider)
        outcome = await monitor.renew_session_on_error(NeedReLoginError())

        self.assertIs(outcome, SessionRecovery.RECOVERED)
        self.assertIs(monitor.client, new_client)

    async def test_takeover_during_recovery_reports_taken_over(self):
        async def provider(account):
            raise SessionTakenOverError()

        monitor = self.make_monitor(provider)
        outcome = await monitor.renew_session_on_error(SessionExpiredError())

        self.assertIs(outcome, SessionRecovery.TAKEN_OVER)

    async def test_takeover_error_itself_does_not_call_provider_again(self):
        seen = []

        async def provider(account):
            seen.append(account)
            return NS(name="should-not-be-used")

        monitor = self.make_monitor(provider)
        outcome = await monitor.renew_session_on_error(SessionTakenOverError())

        self.assertIs(outcome, SessionRecovery.TAKEN_OVER)
        self.assertEqual(seen, [])

    async def test_network_error_is_retried_without_acquiring_session(self):
        """网络错误不重登：连会触发 query/登录的 provider 都不应调用。"""
        seen = []

        async def provider(account):
            seen.append(account)
            raise AssertionError("网络错误不应重新获取/登录会话")

        monitor = self.make_monitor(provider)
        outcome = await monitor.renew_session_on_error(RuntimeError("网络抖动"))

        self.assertIs(outcome, SessionRecovery.RETRY)
        self.assertEqual(seen, [])

    async def test_marked_invalid_client_with_unrelated_error_counts_as_session_error(self):
        new_client = NS(name="new")

        async def provider(account):
            return new_client

        monitor = self.make_monitor(provider)
        monitor.client.session_invalid = True

        outcome = await monitor.renew_session_on_error(RuntimeError("接口报错"))

        self.assertIs(outcome, SessionRecovery.RECOVERED)
        self.assertIs(monitor.client, new_client)

    async def test_recovery_failure_is_not_taken_over(self):
        async def provider(account):
            raise RuntimeError("登录网络异常")

        monitor = self.make_monitor(provider)
        outcome = await monitor.renew_session_on_error(SessionExpiredError())

        self.assertIs(outcome, SessionRecovery.RETRY)

    async def test_without_provider_keeps_legacy_behaviour(self):
        monitor = MonitorSession.__new__(MonitorSession)
        monitor.client = NS()
        monitor.account = None
        monitor.client_provider = None

        outcome = await monitor.renew_session_on_error(SessionExpiredError())

        self.assertIs(outcome, SessionRecovery.UNAVAILABLE)

    async def test_both_monitors_inherit_shared_session_recovery(self):
        """ClanBattle / Arena 实际继承并可用共享会话恢复方法。"""
        for cls in (CLAN_MONITOR, ARENA_MONITOR):
            with self.subTest(cls=cls.__name__):
                new_client = NS(name="adopted-from-shared")

                async def provider(account):
                    return new_client

                monitor = self.make_monitor(provider, cls=cls)
                outcome = await monitor.renew_session_on_error(SessionExpiredError())
                self.assertIs(outcome, SessionRecovery.RECOVERED)
                self.assertIs(monitor.client, new_client)


try:  # 需要 pcr-account 集成分支的共享登录会话接口
    from pcr_account import Account as PcrAccount
    from pcr_account import ClientSession as PcrClientSession
    from pcr_account import SharedSessions as PcrSharedSessions
    from pcr_account import session as pcr_session_module

    HAS_SHARED_SESSIONS = True
except Exception:  # pragma: no cover - 旧版 pcr-account 下跳过
    HAS_SHARED_SESSIONS = False


class _PcrStore:
    async def query_refresh(self, account):
        return None

    async def add_account(self, user_id, values):
        return None


class _PcrClient:
    """足够走完 ClientSession 采用共享会话分支的假客户端。"""

    def __init__(self, viewer_id=111):
        self.viewer_id = viewer_id
        self.headers = {}
        self.session_invalid = False
        self.login_calls = 0
        self.load_index_calls = 0
        self.shared_link = None

    def bind_shared_session(self, link):
        self.shared_link = link

    async def login(self):
        self.login_calls += 1

    async def load_index(self):
        self.load_index_calls += 1
        return NS(user_info=NS(viewer_id=self.viewer_id, user_name="玩家"))


@unittest.skipUnless(
    HAS_SHARED_SESSIONS,
    "需要 pcr-account 集成分支的共享登录会话接口 (PYTHONPATH 指向其 lib)",
)
class AdoptPublishedSharedSessionTests(unittest.IsolatedAsyncioTestCase):
    """真实 SharedSessions：别的客户端发布有效会话后监控直接采用，不重复登录。"""

    async def test_monitor_adopts_session_published_by_another_client(self):
        session = PcrClientSession(_PcrStore())
        shared = session.shared_sessions
        reset_at = int(time.time()) + 3600
        async with shared.login(shared.key(111, 0)) as lease:
            lease.publish(
                {
                    "SID": "sid-from-autopcr",
                    "REQUEST-ID": "req-from-autopcr",
                    "DEVICE-ID": "device",
                    "APP-VER": "9.9.9",
                    "MANIFEST-VER": "manifest",
                    "RES-KEY": "res-key",
                },
                viewer_id=111,
                expires_at=reset_at,
            )
        account = PcrAccount(
            user_id=100,
            platform=0,
            viewer_id=111,
            account="uid",
            password="key",
        )
        adopted = _PcrClient(viewer_id=111)

        async def provider(target, is_force=False):
            return await session.query(target, is_force)

        monitor = MonitorSession.__new__(MonitorSession)
        monitor.client = NS(name="old-monitor-client")
        monitor.account = account
        monitor.client_provider = provider

        with (
            patch.object(
                pcr_session_module, "pcrclient", return_value=adopted
            ) as factory,
            patch.object(pcr_session_module, "check_client", AsyncMock()) as check,
        ):
            client = await monitor.ensure_client()

        self.assertIs(client, adopted)
        factory.assert_called_once_with("uid", "key", 0)
        check.assert_not_awaited()
        self.assertEqual(adopted.login_calls, 0)
        self.assertEqual(adopted.headers["SID"], "sid-from-autopcr")
        self.assertEqual(adopted.viewer_id, 111)
        self.assertIsNotNone(adopted.shared_link)
        self.assertTrue(session.shared_session(account).is_valid())


def _load_clan_handle_namespace(*, registry, anywhere_send, run_group, logger):
    namespace = {
        "asyncio": asyncio,
        "time": time,
        "monitor_registry": registry,
        "anywhere_send": anywhere_send,
        "run_group": run_group,
        "logger": logger,
        "format_exc": lambda: "traceback",
        "print": lambda *args, **kwargs: None,
        "recover_monitor_session": recover_monitor_session,
        "SessionRecovery": SessionRecovery,
    }
    return namespace


def make_clan_handle(provider, *, old_client=None, error_count=0):
    registry = registry_stub()
    sent = []
    calls = []
    run_group = {}
    logger = NS(error=Mock(), exception=Mock())

    async def anywhere_send(message, group_id, bot_id=None):
        sent.append((message, group_id, bot_id))
        return True

    async def recorded_provider(account, is_force=False):
        calls.append((account, is_force))
        if is_force:
            raise AssertionError("监控恢复不应强制重登")
        return await provider(account)

    namespace = _load_clan_handle_namespace(
        registry=registry, anywhere_send=anywhere_send,
        run_group=run_group, logger=logger,
    )
    handle_cls = load_methods(
        ROOT / "clanbattle" / "model.py",
        "ClanbattleHandle",
        {"__aexit__"},
        namespace,
    )
    monitor = CLAN_MONITOR.__new__(CLAN_MONITOR)
    monitor.client = old_client if old_client is not None else NS(name="old")
    monitor.account = NS(viewer_id=111, platform=0)
    monitor.client_provider = recorded_provider
    monitor.group_id = 100
    monitor.bot_id = 11
    monitor.user_id = 22
    monitor.loop_num = 3
    monitor.loop_check = 1
    monitor.error_count = error_count
    handle = handle_cls.__new__(handle_cls)
    handle.clan_info = monitor
    handle.loop_num = 3
    return NS(
        handle=handle,
        monitor=monitor,
        registry=registry,
        sent=sent,
        calls=calls,
        run_group=run_group,
        logger=logger,
    )


class ClanHandleRecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_daily_reset_renews_client_and_keeps_monitoring(self):
        new_client = NS(name="relogin-after-reset")

        async def provider(account):
            return new_client

        ctx = make_clan_handle(provider)
        ctx.monitor.client.session_invalid = True

        result = await ctx.handle.__aexit__(
            SessionExpiredError, SessionExpiredError(), None
        )

        self.assertTrue(result, "每日重置恢复后应继续轮询")
        self.assertIs(ctx.monitor.client, new_client)
        self.assertEqual(ctx.monitor.error_count, 0)
        ctx.registry.unregister.assert_not_called()
        self.assertEqual(ctx.sent, [], "不应发送被顶号退出提示")
        self.assertEqual(ctx.calls, [(ctx.monitor.account, False)])
        self.assertEqual(ctx.run_group.get(100), 11)

    async def test_takeover_invalidated_session_exits_and_announces(self):
        async def provider(account):
            raise SessionTakenOverError()

        ctx = make_clan_handle(provider)
        old_client = ctx.monitor.client

        result = await ctx.handle.__aexit__(
            SessionExpiredError, SessionExpiredError(), None
        )

        self.assertFalse(result, "顶号后不能继续轮询")
        self.assertIs(ctx.monitor.client, old_client)
        ctx.registry.unregister.assert_called_once_with("clan", 100, 3)
        self.assertEqual(
            ctx.sent, [("当前账号被顶号，出刀监控已退出", 100, 11)]
        )

    async def test_takeover_error_at_poll_start_exits_without_relogin(self):
        async def provider(account):
            return NS(name="should-not-be-used")

        ctx = make_clan_handle(provider)

        result = await ctx.handle.__aexit__(
            SessionTakenOverError, SessionTakenOverError(), None
        )

        self.assertFalse(result)
        ctx.registry.unregister.assert_called_once_with("clan", 100, 3)
        self.assertEqual(
            ctx.sent, [("当前账号被顶号，出刀监控已退出", 100, 11)]
        )
        self.assertEqual(ctx.calls, [], "顶号直接退出，不应再尝试获取会话")

    async def test_network_error_retries_without_relogin(self):
        old_client = NS(name="old")

        async def provider(account):
            return old_client

        ctx = make_clan_handle(provider, old_client=old_client)

        result = await ctx.handle.__aexit__(
            RuntimeError, RuntimeError("boom"), None
        )

        self.assertTrue(result)
        self.assertEqual(ctx.monitor.error_count, 1)
        ctx.registry.unregister.assert_not_called()
        self.assertEqual(ctx.sent, [])
        ctx.logger.error.assert_called()
        self.assertEqual(ctx.calls, [], "网络错误恢复路径不得触发 query/登录")

    async def test_recovery_login_failure_is_regular_error_not_takeover(self):
        async def provider(account):
            raise RuntimeError("登录网络异常")

        ctx = make_clan_handle(provider)

        result = await ctx.handle.__aexit__(
            SessionExpiredError, SessionExpiredError(), None
        )

        self.assertTrue(result)
        self.assertEqual(ctx.monitor.error_count, 1)
        ctx.registry.unregister.assert_not_called()
        self.assertEqual(ctx.sent, [])


def make_arena_handle(provider, *, old_client=None, error_count=0):
    calls = []
    notifications = []
    run_group = {}
    logger = NS(error=Mock(), exception=Mock())

    async def recorded_provider(account, is_force=False):
        calls.append((account, is_force))
        if is_force:
            raise AssertionError("监控恢复不应强制重登")
        return await provider(account)

    handle_cls = load_methods(
        ROOT / "jjckiller" / "model.py",
        "ArenaHandle",
        {"__aexit__"},
        {
            "time": time,
            "run_group": run_group,
            "logger": logger,
            "recover_monitor_session": recover_monitor_session,
            "SessionRecovery": SessionRecovery,
        },
    )
    monitor = ARENA_MONITOR.__new__(ARENA_MONITOR)
    monitor.client = old_client if old_client is not None else NS(name="old")
    monitor.account = NS(viewer_id=111, platform=0)
    monitor.client_provider = recorded_provider
    monitor.user_id = 22
    monitor.group_id = 100
    monitor.bot_id = 11
    monitor.loop_num = 3
    monitor.loop_check = 1
    monitor.error_count = error_count

    async def notify(title, body):
        notifications.append((title, body))

    monitor.notify = notify
    handle = handle_cls.__new__(handle_cls)
    handle.arena_info = monitor
    handle.loop_num = 3
    return NS(
        handle=handle,
        monitor=monitor,
        calls=calls,
        notifications=notifications,
        run_group=run_group,
        logger=logger,
    )


class ArenaHandleRecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_daily_reset_renews_client_and_keeps_monitoring(self):
        new_client = NS(name="relogin-after-reset")

        async def provider(account):
            return new_client

        ctx = make_arena_handle(provider)
        ctx.monitor.client.session_invalid = True

        result = await ctx.handle.__aexit__(
            SessionExpiredError, SessionExpiredError(), None
        )

        self.assertTrue(result, "竞技场监控跨每日重置后应继续监控")
        self.assertIs(ctx.monitor.client, new_client)
        self.assertEqual(ctx.monitor.error_count, 0)
        self.assertEqual(ctx.notifications, [], "不应发送被顶号退出提示")
        self.assertEqual(ctx.calls, [(ctx.monitor.account, False)])
        self.assertEqual(ctx.run_group.get(100), 11)

    async def test_takeover_invalidated_session_exits_and_announces(self):
        async def provider(account):
            raise SessionTakenOverError()

        ctx = make_arena_handle(provider)
        old_client = ctx.monitor.client

        result = await ctx.handle.__aexit__(
            SessionExpiredError, SessionExpiredError(), None
        )

        self.assertFalse(result, "顶号后竞技场监控不能继续轮询")
        self.assertIs(ctx.monitor.client, old_client)
        self.assertEqual(
            ctx.notifications,
            [("竞技场监控已退出", "当前账号被顶号，竞技场监控已退出")],
        )

    async def test_takeover_error_at_poll_start_exits_without_relogin(self):
        async def provider(account):
            return NS(name="should-not-be-used")

        ctx = make_arena_handle(provider)

        result = await ctx.handle.__aexit__(
            SessionTakenOverError, SessionTakenOverError(), None
        )

        self.assertFalse(result)
        self.assertEqual(
            ctx.notifications,
            [("竞技场监控已退出", "当前账号被顶号，竞技场监控已退出")],
        )
        self.assertEqual(ctx.calls, [], "顶号直接退出，不应再尝试获取会话")

    async def test_network_error_retries_without_relogin(self):
        old_client = NS(name="old")

        async def provider(account):
            return old_client

        ctx = make_arena_handle(provider, old_client=old_client)

        result = await ctx.handle.__aexit__(
            RuntimeError, RuntimeError("boom"), None
        )

        self.assertTrue(result)
        self.assertEqual(ctx.monitor.error_count, 1)
        self.assertEqual(ctx.notifications, [])
        ctx.logger.error.assert_called()
        self.assertEqual(ctx.calls, [], "网络错误恢复路径不得触发 query/登录")

    async def test_recovery_login_failure_is_regular_error_not_takeover(self):
        async def provider(account):
            raise RuntimeError("登录网络异常")

        ctx = make_arena_handle(provider)

        result = await ctx.handle.__aexit__(
            SessionExpiredError, SessionExpiredError(), None
        )

        self.assertTrue(result)
        self.assertEqual(ctx.monitor.error_count, 1)
        self.assertEqual(ctx.notifications, [])


class ClanPollSessionTests(unittest.IsolatedAsyncioTestCase):
    async def test_next_poll_acquires_session_before_first_request(self):
        events = []

        async def noop(*args, **kwargs):
            return None

        async def ensure_client():
            events.append("ensure_client")

        async def get_top():
            events.append("get_clanbattle_top")
            return NS(lap_num=1, period_rank=1, boss_info=[], damage_history=[])

        class FakeHandle:
            def __init__(self, clan_info, loop_num):
                self.clan_info = clan_info
                self.loop_num = loop_num

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

        clan_info = NS(
            loop_num=1,
            group_id=100,
            bot_id=11,
            lap_num=0,
            period="B",
            rank=0,
            loop_check=0,
            error_count=0,
            ensure_client=ensure_client,
            get_clanbattle_top=get_top,
            refresh_boss=noop,
            send_notice=noop,
            record_change=noop,
            reconcile_damage=noop,
        )
        cls = load_methods(
            ROOT / "clanbattle" / "model.py",
            "ClanBattlePool",
            {"do_single"},
            {
                "ClanbattleHandle": FakeHandle,
                "CancelledError": type("CancelledError", (Exception,), {}),
                "monitor_registry": registry_stub(),
                "asyncio": asyncio,
                "time": time,
                "anywhere_send": noop,
                "clan_boss_info": NS(lap2stage=lambda lap: "B"),
                "NoticeType": NS(
                    subscribe=NS(value=0),
                    fighter=NS(value=4),
                    dao=NS(value=3),
                    tree=NS(value=1),
                ),
                "PrioritizedQueryItem": lambda data: NS(data=data),
                "ClanbattleItem": lambda clan_info, loop_num: NS(
                    clan_info=clan_info, loop_num=loop_num
                ),
                "ensure_monitor_session": ensure_monitor_session,
            },
        )
        pool = cls.__new__(cls)
        added = []

        async def add_task(item, *args, **kwargs):
            added.append(item)

        pool.add_task = add_task
        await pool.do_single(NS(data=NS(clan_info=clan_info, loop_num=1)))
        await asyncio.sleep(0)
        await asyncio.sleep(0)

        self.assertEqual(events, ["ensure_client", "get_clanbattle_top"])
        self.assertEqual(len(added), 1)


class ClanBattleTopCoinRetryTests(unittest.IsolatedAsyncioTestCase):
    async def test_top_coin_business_error_refreshes_coin_and_retries(self):
        calls = []
        top_class = load_methods(
            ROOT / "clanbattle" / "model.py",
            "ClanBattle",
            {"get_clanbattle_top"},
            {"ClanBattleTopResponse": object},
        )

        class Client:
            async def clan_battle_top(self, clan_id, coin):
                calls.append((clan_id, coin))
                if len(calls) == 1:
                    raise ApiException(
                        "发生了错误。\\n回到标题界面。", {}, 1, status=3
                    )
                return "top"

        monitor = top_class.__new__(top_class)
        monitor.clan_id = 7
        monitor.coin = 11
        monitor.client = Client()

        async def get_coin():
            return 42

        monitor.get_coin = get_coin

        result = await monitor.get_clanbattle_top()

        self.assertEqual(result, "top")
        self.assertEqual(calls, [(7, 11), (7, 42)])
        self.assertEqual(monitor.coin, 42)


class ArenaPollSessionTests(unittest.IsolatedAsyncioTestCase):
    async def test_next_poll_acquires_session_before_first_request(self):
        events = []

        async def noop(*args, **kwargs):
            return None

        async def ensure_client():
            events.append("ensure_client")

        async def arena_info():
            events.append("arena_info")
            return NS(arena_info=NS(rank=1))

        class FakeHandle:
            def __init__(self, arena, loop_num):
                self.arena = arena
                self.loop_num = loop_num

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

        arena = NS(
            loop_num=1,
            user_id=22,
            group_id=100,
            bot_id=11,
            loop_check=0,
            error_count=0,
            jjc_rank=0,
            grand_rank=0,
            setting=NS(jjc_notice=True, grand_notice=False),
            client=NS(arena_info=arena_info),
            ensure_client=ensure_client,
            notify=noop,
        )
        cls = load_methods(
            ROOT / "jjckiller" / "model.py",
            "ArenaPool",
            {"do_single"},
            {
                "ArenaHandle": FakeHandle,
                "CancelledError": type("CancelledError", (Exception,), {}),
                "asyncio": asyncio,
                "time": time,
                "PrioritizedQueryItem": lambda data: NS(data=data),
                "ArenaItem": lambda arena, loop_num: NS(
                    arena_info=arena, loop_num=loop_num
                ),
                "ensure_monitor_session": ensure_monitor_session,
            },
        )
        pool = cls.__new__(cls)
        added = []

        async def add_task(item, *args, **kwargs):
            added.append(item)

        pool.add_task = add_task
        await pool.do_single(NS(data=NS(arena_info=arena, loop_num=1)))
        await asyncio.sleep(0)
        await asyncio.sleep(0)

        self.assertEqual(events, ["ensure_client", "arena_info"])
        self.assertEqual(len(added), 1)


class ClanTakeoverPoolTests(unittest.IsolatedAsyncioTestCase):
    async def test_takeover_exit_does_not_reschedule_or_auto_revive(self):
        registry = registry_stub()
        sent = []
        run_group = {}

        async def anywhere_send(message, group_id, bot_id=None):
            sent.append((message, group_id, bot_id))
            return True

        async def provider(account):
            raise SessionTakenOverError()

        namespace = _load_clan_handle_namespace(
            registry=registry,
            anywhere_send=anywhere_send,
            run_group=run_group,
            logger=NS(error=Mock(), exception=Mock()),
        )
        namespace.update(
            {
                "CancelledError": type("CancelledError", (Exception,), {}),
                "clan_boss_info": NS(lap2stage=lambda lap: "B"),
                "NoticeType": NS(
                    subscribe=NS(value=0),
                    fighter=NS(value=4),
                    dao=NS(value=3),
                    tree=NS(value=1),
                ),
                "PrioritizedQueryItem": lambda data: NS(data=data),
                "ClanbattleItem": lambda clan_info, loop_num: NS(
                    clan_info=clan_info, loop_num=loop_num
                ),
                "ensure_monitor_session": ensure_monitor_session,
            }
        )
        clan_cls = load_class(
            ROOT / "clanbattle" / "model.py",
            "ClanBattle",
            {"MonitorSession": MonitorSession},
            methods=set(),
            keep_bases=True,
        )
        handle_cls = load_methods(
            ROOT / "clanbattle" / "model.py",
            "ClanbattleHandle",
            {"__init__", "__aenter__", "__aexit__"},
            namespace,
        )
        namespace["ClanbattleHandle"] = handle_cls
        pool_cls = load_methods(
            ROOT / "clanbattle" / "model.py",
            "ClanBattlePool",
            {"do_single"},
            namespace,
        )

        monitor = clan_cls.__new__(clan_cls)
        monitor.client = NS(name="old")
        monitor.account = NS(viewer_id=111, platform=0)
        monitor.client_provider = provider
        monitor.group_id = 100
        monitor.bot_id = 11
        monitor.user_id = 22
        monitor.loop_num = 1
        monitor.loop_check = 0
        monitor.error_count = 0

        pool = pool_cls.__new__(pool_cls)
        added = []

        async def add_task(item, *args, **kwargs):
            added.append(item)

        pool.add_task = add_task
        with self.assertRaises(SessionTakenOverError):
            await pool.do_single(NS(data=NS(clan_info=monitor, loop_num=1)))
        await asyncio.sleep(0)

        self.assertEqual(added, [], "顶号退出后不应重新挂起监控")
        registry.unregister.assert_called_once_with("clan", 100, 1)
        self.assertEqual(
            sent, [("当前账号被顶号，出刀监控已退出", 100, 11)]
        )


class ArenaInitSessionRefTests(unittest.IsolatedAsyncioTestCase):
    async def test_init_stores_account_and_provider_for_recovery(self):
        async def noop(*args, **kwargs):
            return None

        async def setting_for(user_id):
            return NS()

        cls = load_class(
            ROOT / "jjckiller" / "model.py",
            "Arena",
            {"MonitorSession": MonitorSession},
            methods={"init"},
            keep_bases=True,
        )
        namespace = {
            "time": time,
            "BaseClient": object,
            "ArenaSetting": lambda user_id: NS(user_id=user_id),
            "pcr_sqla": NS(
                init_jjc_setting=noop,
                get_jjc_setting=setting_for,
            ),
        }
        cls.init.__globals__.update(namespace)
        arena = cls.__new__(cls)
        arena.loop_num = 0
        arena.account_name = ""
        arena.viewer_id = 0
        arena.user_id = 22
        arena.refresh_jjc_info = noop
        account = NS(viewer_id=111, platform=0)

        async def provider(acc):
            return None

        await arena.init(
            NS(name="client"),
            100,
            11,
            0,
            "名字",
            111,
            account=account,
            client_provider=provider,
        )

        self.assertIs(arena.account, account)
        self.assertIs(arena.client_provider, provider)


class StartMonitorSessionTests(unittest.IsolatedAsyncioTestCase):
    async def test_first_attempt_success_does_not_force_relogin(self):
        calls = []
        client = NS(name="client")

        async def provider(account, is_force=False):
            calls.append(is_force)
            return client

        async def init(c):
            self.assertIs(c, client)
            return "started"

        result = await start_monitor_session(
            account=NS(viewer_id=111), init=init, provider=provider
        )
        self.assertEqual(result, "started")
        self.assertEqual(calls, [False])

    async def test_retries_with_force_relogin_after_takeover(self):
        calls = []
        first_client = NS(name="stale")
        force_client = NS(name="fresh")

        async def provider(account, is_force=False):
            calls.append(is_force)
            if not is_force:
                raise SessionTakenOverError()
            return force_client

        seen = []

        async def init(c):
            seen.append(c)
            return c

        result = await start_monitor_session(
            account=NS(viewer_id=111), init=init, provider=provider
        )
        self.assertIs(result, force_client)
        self.assertEqual(calls, [False, True])
        self.assertEqual(seen, [force_client])

    async def test_init_failure_also_retries_with_force(self):
        calls = []
        force_client = NS(name="fresh")

        async def provider(account, is_force=False):
            calls.append(is_force)
            return NS(name="stale") if not is_force else force_client

        attempts = {"n": 0}

        async def init(c):
            attempts["n"] += 1
            if attempts["n"] == 1:
                raise SessionTakenOverError()
            return c

        result = await start_monitor_session(
            account=NS(viewer_id=111), init=init, provider=provider
        )
        self.assertIs(result, force_client)
        self.assertEqual(calls, [False, True])


class JjcMonitorCommandTests(unittest.IsolatedAsyncioTestCase):
    """用户重新发【竞技场监控】时，顶号失效后要能强制重登并重新挂起。"""

    async def _run(self, *, first_error):
        calls = []
        force_client = NS(name="force-client")
        arena = NS(
            loop_num=1,
            account_name="",
            monitor_name="",
            init=AsyncMock(),
        )
        arena.init.side_effect = first_error

        async def provider(account, is_force=False):
            calls.append(is_force)
            if not is_force:
                raise SessionTakenOverError()
            return force_client

        async def list_accounts(user_id):
            return [NS(name="玩家")]

        async def send(ev, msg):
            sent.append(msg)

        sent = []
        added = []

        async def add_task(item, *args, **kwargs):
            added.append(item)

        async def check_client_ok(client):
            return NS(user_info=NS(user_name="游戏名"))

        def generate_arena(qq_id, group_id=None):
            return arena

        namespace = {
            "get_ready_service": AsyncMock(return_value=NS(list_accounts=list_accounts)),
            "monitor_session_source": lambda account: {"account": account},
            "arena_manager": NS(generate_arena=generate_arena),
            "start_monitor_session": start_monitor_session,
            "query": provider,
            "check_client": check_client_ok,
            "remember_member_name": lambda ev: "群名片",
            "arena_pool": NS(add_task=add_task),
            "PrioritizedQueryItem": lambda data: NS(data=data),
            "ArenaItem": lambda arena_info, loop_num: NS(
                arena_info=arena_info, loop_num=loop_num
            ),
            "run_group": {},
        }
        func = load_function(
            ROOT / "jjckiller" / "__init__.py", "jjc_monitor", namespace
        )
        account = NS(platform=0, name="玩家", viewer_id=111)
        ev = NS(
            group_id=100, self_id=11, raw_message="竞技场监控", user_id=1
        )
        bot = NS(send=send)
        await func(bot, ev, account, 1)
        return NS(
            calls=calls,
            arena=arena,
            sent=sent,
            added=added,
            force_client=force_client,
        )

    async def test_takeover_at_start_force_relogins_and_reschedules(self):
        result = await self._run(first_error=None)

        self.assertEqual(result.calls, [False, True])
        self.assertEqual(result.arena.init.await_count, 1)
        self.assertIs(result.arena.init.await_args.args[0], result.force_client)
        self.assertEqual(len(result.added), 1, "重启后应重新挂起竞技场监控")
        self.assertTrue(any("开始监控中" in m for m in result.sent))

    async def test_init_failure_takeover_force_relogins_and_reschedules(self):
        # 用真实的 start_monitor_session 走 provider 第一次拿到的客户端（会先
        # 抛 SessionTakenOverError），因此这里改为第一次 query 成功、init 失败。
        calls = []
        force_client = NS(name="force-client")
        stale_client = NS(name="stale-client")

        async def provider(account, is_force=False):
            calls.append(is_force)
            return force_client if is_force else stale_client

        arena = NS(loop_num=1, account_name="", monitor_name="", init=None)
        attempts = {"n": 0}

        async def init(client, *args, **kwargs):
            attempts["n"] += 1
            if attempts["n"] == 1:
                raise SessionTakenOverError()
            arena.started_client = client

        arena.init = init
        sent = []
        added = []

        async def send(ev, msg):
            sent.append(msg)

        async def list_accounts(user_id):
            return [NS(name="玩家")]

        async def add_task(item, *args, **kwargs):
            added.append(item)

        def generate_arena(qq_id, group_id=None):
            return arena

        async def check_client_ok(client):
            return NS(user_info=NS(user_name="游戏名"))

        namespace = {
            "get_ready_service": AsyncMock(return_value=NS(list_accounts=list_accounts)),
            "monitor_session_source": lambda account: {"account": account},
            "arena_manager": NS(generate_arena=generate_arena),
            "start_monitor_session": start_monitor_session,
            "query": provider,
            "check_client": check_client_ok,
            "remember_member_name": lambda ev: "群名片",
            "arena_pool": NS(add_task=add_task),
            "PrioritizedQueryItem": lambda data: NS(data=data),
            "ArenaItem": lambda arena_info, loop_num: NS(
                arena_info=arena_info, loop_num=loop_num
            ),
            "run_group": {},
        }
        func = load_function(
            ROOT / "jjckiller" / "__init__.py", "jjc_monitor", namespace
        )
        account = NS(platform=0, name="玩家", viewer_id=111)
        ev = NS(
            group_id=100, self_id=11, raw_message="竞技场监控", user_id=1
        )
        bot = NS(send=send)
        await func(bot, ev, account, 1)

        self.assertEqual(calls, [False, True])
        self.assertEqual(attempts["n"], 2)
        self.assertIs(arena.started_client, force_client)
        self.assertEqual(len(added), 1)
        self.assertTrue(any("开始监控中" in m for m in sent))


class ClanbattleMonitorCommandTests(unittest.IsolatedAsyncioTestCase):
    """出刀监控启动保持可用：顶号失效后重新发指令可强制重登并挂起。"""

    async def test_takeover_at_start_force_relogins_and_reschedules(self):
        calls = []
        force_client = NS(name="force-client")

        async def provider(account, is_force=False):
            calls.append(is_force)
            if not is_force:
                raise SessionTakenOverError()
            return force_client

        clan = NS(loop_num=1, account_name="", monitor_name="", init=AsyncMock())
        sent = []
        added = []

        async def send(ev, msg):
            sent.append(msg)

        async def list_accounts(user_id):
            return [NS(name="玩家")]

        async def add_task(item, *args, **kwargs):
            added.append(item)

        namespace = {
            "get_ready_service": AsyncMock(return_value=NS(list_accounts=list_accounts)),
            "resolve_monitor_account": lambda selector, accounts, account: (
                account,
                None,
            ),
            "clanbattle_info": {100: clan},
            "ClanBattle": lambda group_id: clan,
            "monitor_session_source": lambda account: {"account": account},
            "start_monitor_session": start_monitor_session,
            "query": provider,
            "remember_member_name": lambda ev: "群名片",
            "clanbattle_pool": NS(add_task=add_task),
            "PrioritizedQueryItem": lambda data: NS(data=data),
            "ClanbattleItem": lambda clan_info, loop_num: NS(
                clan_info=clan_info, loop_num=loop_num
            ),
        }
        func = load_function(
            ROOT / "clanbattle" / "__init__.py", "clanbattle_monitor", namespace
        )
        account = NS(platform=0, name="玩家", viewer_id=111)
        ev = NS(
            group_id=100,
            self_id=11,
            user_id=1,
            message=NS(extract_plain_text=lambda: ""),
        )
        bot = NS(send=send)

        await func(bot, ev, account, 1)

        self.assertEqual(calls, [False, True])
        self.assertEqual(clan.init.await_count, 1)
        self.assertIs(clan.init.await_args.args[0], force_client)
        self.assertEqual(len(added), 1)
        self.assertTrue(any("开始监控中" in m for m in sent))


if __name__ == "__main__":
    unittest.main()

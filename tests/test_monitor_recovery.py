"""出刀/竞技场监控的每日重置惰性恢复与顶号退出回归测试。

不启动 bot、不连数据库与游戏服：监控对象使用假客户端、假账号和假的会话
提供者，只执行真实的监控方法与退出路径。
"""

import ast
import asyncio
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock

from pcr_account import SessionTakenOverError
from pcr_client import NeedReLoginError, SessionExpiredError

ROOT = Path(__file__).resolve().parents[1]


def load_methods(path, class_name, methods, namespace):
    """只执行指认的类方法，避开 Hoshino 启动装饰器、网络客户端和数据库。"""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    cls = next(
        n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == class_name
    )
    cls.bases = []
    cls.body = [n for n in cls.body if getattr(n, "name", None) in methods]
    isolated = ast.Module(body=[cls], type_ignores=[])
    namespace["__name__"] = "test_monitor_recovery"
    exec(compile(isolated, str(path), "exec"), namespace)
    return namespace[class_name]


def registry_stub():
    return NS(
        KIND_CLAN="clan",
        register=Mock(),
        unregister=Mock(),
        heartbeat=Mock(),
    )


def _session_namespace():
    return {
        "BaseClient": object,
        "SessionTakenOverError": SessionTakenOverError,
        "SessionExpiredError": SessionExpiredError,
        "NeedReLoginError": NeedReLoginError,
    }


CLAN_SESSION = load_methods(
    ROOT / "clanbattle" / "model.py",
    "ClanBattle",
    {"ensure_client", "renew_session_on_error"},
    _session_namespace(),
)
ARENA_SESSION = load_methods(
    ROOT / "jjckiller" / "model.py",
    "Arena",
    {"ensure_client", "renew_session_on_error"},
    _session_namespace(),
)


class ClanSessionMethodTests(unittest.IsolatedAsyncioTestCase):
    """监控在下一次需要会话时重新获取/采用共享会话并替换客户端。"""

    def make_monitor(self, provider):
        monitor = CLAN_SESSION.__new__(CLAN_SESSION)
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
        monitor = CLAN_SESSION.__new__(CLAN_SESSION)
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

        self.assertEqual(outcome, "recovered")
        self.assertIs(monitor.client, new_client)

    async def test_takeover_during_recovery_reports_taken_over(self):
        async def provider(account):
            raise SessionTakenOverError()

        monitor = self.make_monitor(provider)
        outcome = await monitor.renew_session_on_error(SessionExpiredError())

        self.assertEqual(outcome, "taken_over")

    async def test_takeover_error_itself_does_not_call_provider_again(self):
        seen = []

        async def provider(account):
            seen.append(account)
            return NS(name="should-not-be-used")

        monitor = self.make_monitor(provider)
        outcome = await monitor.renew_session_on_error(SessionTakenOverError())

        self.assertEqual(outcome, "taken_over")
        self.assertEqual(seen, [])

    async def test_unrelated_error_stays_regular_error(self):
        async def provider(account):
            return monitor.client

        monitor = self.make_monitor(provider)
        outcome = await monitor.renew_session_on_error(RuntimeError("网络抖动"))

        self.assertEqual(outcome, "alive")

    async def test_marked_invalid_client_with_unrelated_error_counts_as_session_error(self):
        new_client = NS(name="new")
        monitor = self.make_monitor(lambda account: _async_value(new_client))
        monitor.client.session_invalid = True

        outcome = await monitor.renew_session_on_error(RuntimeError("接口报错"))

        self.assertEqual(outcome, "recovered")
        self.assertIs(monitor.client, new_client)

    async def test_recovery_failure_is_not_taken_over(self):
        async def provider(account):
            raise RuntimeError("登录网络异常")

        monitor = self.make_monitor(provider)
        outcome = await monitor.renew_session_on_error(SessionExpiredError())

        self.assertEqual(outcome, "alive")

    async def test_without_provider_keeps_legacy_behaviour(self):
        monitor = CLAN_SESSION.__new__(CLAN_SESSION)
        monitor.client = NS()
        monitor.account = None
        monitor.client_provider = None

        outcome = await monitor.renew_session_on_error(SessionExpiredError())

        self.assertEqual(outcome, "unavailable")

    async def test_adopting_other_client_session_does_not_login(self):
        """autopcr 已发布有效共享会话：直接采用，不触发登录。"""
        published = NS(name="shared-session-client")
        login_attempts = []
        queries = []

        async def provider(account, is_force=False):
            # 模拟 pcr-account 的查询路径：共享会话有效时直接返回采用它的
            # 客户端；只有需要重登（含强制重登）时才会计入 login_attempts。
            queries.append((account, is_force))
            if is_force:
                login_attempts.append(account)
                raise AssertionError("监控恢复不应强制重登")
            return published

        monitor = self.make_monitor(provider)
        await monitor.ensure_client()

        self.assertIs(monitor.client, published)
        self.assertEqual(login_attempts, [])
        self.assertEqual(queries, [(monitor.account, False)])


def make_clan_handle(provider, *, old_client=None, error_count=0, client_ok=True):
    registry = registry_stub()
    sent = []
    printed = []
    calls = []
    run_group = {}
    logger = NS(error=Mock(), exception=Mock())

    async def anywhere_send(message, group_id, bot_id=None):
        sent.append((message, group_id, bot_id))
        return True

    async def check_client(client):
        calls.append(("check_client", client))
        return client_ok

    async def recorded_provider(account):
        calls.append(("provider", account))
        return await provider(account)

    handle_cls = load_methods(
        ROOT / "clanbattle" / "model.py",
        "ClanbattleHandle",
        {"__aexit__"},
        {
            "asyncio": asyncio,
            "time": time,
            "monitor_registry": registry,
            "check_client": check_client,
            "anywhere_send": anywhere_send,
            "run_group": run_group,
            "logger": logger,
            "format_exc": lambda: "traceback",
            "print": printed.append,
        },
    )
    monitor = CLAN_SESSION.__new__(CLAN_SESSION)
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
        printed=printed,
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
        self.assertEqual(ctx.calls, [("provider", ctx.monitor.account)])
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

    async def test_unrelated_error_still_retries_with_error_count(self):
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


def make_arena_handle(provider, *, old_client=None, error_count=0, client_ok=True):
    calls = []
    notifications = []
    run_group = {}
    logger = NS(error=Mock(), exception=Mock())

    async def check_client(client):
        calls.append(("check_client", client))
        return client_ok

    async def recorded_provider(account):
        calls.append(("provider", account))
        return await provider(account)

    handle_cls = load_methods(
        ROOT / "jjckiller" / "model.py",
        "ArenaHandle",
        {"__aexit__"},
        {
            "asyncio": asyncio,
            "time": time,
            "run_group": run_group,
            "logger": logger,
            "check_client": check_client,
        },
    )
    monitor = ARENA_SESSION.__new__(ARENA_SESSION)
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
        self.assertEqual(ctx.calls, [("provider", ctx.monitor.account)])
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

    async def test_unrelated_error_still_retries_with_error_count(self):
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
        printed = []
        run_group = {}

        async def anywhere_send(message, group_id, bot_id=None):
            sent.append((message, group_id, bot_id))
            return True

        async def check_client(client):
            return True

        async def provider(account):
            raise SessionTakenOverError()

        namespace = {
            "asyncio": asyncio,
            "time": time,
            "monitor_registry": registry,
            "check_client": check_client,
            "anywhere_send": anywhere_send,
            "run_group": run_group,
            "logger": NS(error=Mock(), exception=Mock()),
            "format_exc": lambda: "traceback",
            "print": printed.append,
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
        }
        namespace.update(_session_namespace())
        clan_cls = load_methods(
            ROOT / "clanbattle" / "model.py",
            "ClanBattle",
            {"ensure_client", "renew_session_on_error"},
            namespace,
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

        cls = load_methods(
            ROOT / "jjckiller" / "model.py",
            "Arena",
            {"init"},
            {
                "time": time,
                "BaseClient": object,
                "ArenaSetting": lambda user_id: NS(user_id=user_id),
                "pcr_sqla": NS(
                    init_jjc_setting=noop,
                    get_jjc_setting=setting_for,
                ),
            },
        )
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


def _async_value(value):
    async def inner():
        return value

    return inner()


if __name__ == "__main__":
    unittest.main()

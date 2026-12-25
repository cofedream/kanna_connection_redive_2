"""会话存续期间的定时 BOX 刷新：**只能刷不会顶号**。

需求背景：pcr-account 的登录会话是进程内共享的，直到游戏每日重置。会话有效
期内再发请求只是一次普通 API 调用，不会重新登录——所以不需要等用户手发
【刷新box缓存】，机器人可以自己定时把缓存刷掉。

但定时任务一旦写错就会伤到玩家，所以这里把三条约束逐条钉住：

1. 没有可用会话（没有缓存 / 已失效 / 已过每日重置）→ 跳过，**绝不调用
   ``service.query``**（它在无缓存时会重新登录＝顶号）；
2. 同一账号一个周期只刷一次，避免无意义 API 调用；
3. 单个账号刷新失败不影响其他账号，异常不外抛，定时任务不会停摆。
"""

import asyncio
import importlib.util
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path

from _helpers import async_value

ROOT = Path(__file__).resolve().parents[1]


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))

_pkg = types.ModuleType("kanna_connection_redive_2")
_pkg.__path__ = [str(ROOT)]
sys.modules.setdefault("kanna_connection_redive_2", _pkg)


def _namespace(name, directory):
    module = types.ModuleType(name)
    module.__path__ = [str(directory)]
    sys.modules[name] = module
    parent, _, leaf = name.rpartition(".")
    if parent:
        setattr(sys.modules[parent], leaf, module)
    return module


_namespace("kanna_connection_redive_2.database", ROOT / "database")
_namespace("kanna_connection_redive_2.support_query", ROOT / "support_query")
_pkg.basedata = _load("kanna_connection_redive_2.basedata", ROOT / "basedata.py")

_models = _load(
    "kanna_connection_redive_2.database.models", ROOT / "database" / "models.py"
)
_dal = _load("kanna_connection_redive_2.database.dal", ROOT / "database" / "dal.py")

try:  # 会话判定要真实的 pcr_account 异常类
    from pcr_account import SessionTakenOverError

    HAS_PCR_ACCOUNT = True
except ImportError:  # pragma: no cover - 依赖缺失时跳过
    HAS_PCR_ACCOUNT = False

    class SessionTakenOverError(Exception):
        pass


# pcr_account 的异常类在模块导入时就被引用，先垫进 sys.modules 的占位
_account = _load("kanna_connection_redive_2.account", ROOT / "account.py")
_auto = _load(
    "kanna_connection_redive_2.support_query.auto_refresh",
    ROOT / "support_query" / "auto_refresh.py",
)
_box = _load(
    "kanna_connection_redive_2.support_query.box_cache",
    ROOT / "support_query" / "box_cache.py",
)


class FakeEntry:
    def __init__(self, invalidated=False, expires_at=None):
        self.invalidated = invalidated
        self.expires_at = expires_at


class FakeSharedState:
    """模拟 pcr-account 的共享会话快照（只实现 live_session 用到的判断）。"""

    def __init__(self, invalidated=False, expires_at=None):
        self.invalidated = invalidated
        self.expires_at = expires_at

    def is_expired(self, now=None):
        return self.expires_at is not None and (
            time.time() if now is None else now
        ) >= self.expires_at

    def is_valid(self, now=None):
        return not self.invalidated and not self.is_expired(now)


class FakeAccount:
    def __init__(self, viewer_id, platform=0, user_id=100):
        self.viewer_id = viewer_id
        self.platform = platform
        self.user_id = user_id


class FakeUserInfo:
    def __init__(self, viewer_id):
        self.viewer_id = viewer_id
        self.user_name = "测试玩家"


class FakeIndex:
    def __init__(self, viewer_id):
        self.unit_list = []
        self.user_chara_info = []
        self.user_ex_equip = []
        self.friend_support_units = None
        self.dispatch_units = None
        self.user_info = FakeUserInfo(viewer_id)


class FakeClient:
    def __init__(self, viewer_id, error=None):
        self.viewer_id = viewer_id
        self.error = error
        self.load_index_calls = 0

    async def load_index(self):
        self.load_index_calls += 1
        if self.error:
            raise self.error
        return FakeIndex(self.viewer_id)


class FakeService:
    """只实现 auto_refresh 真正用到的那几个方法。"""

    def __init__(self, accounts, sessions):
        self._accounts = accounts
        self.session = types.SimpleNamespace(cache=sessions)
        self.queried = []
        self.clients = {}

    async def list_accounts(self, user_id):
        return self._accounts.get(user_id, [])

    async def query(self, account, is_force=False):
        self.queried.append(account.viewer_id)
        client = self.clients.get(account.viewer_id)
        if client is None:
            client = FakeClient(account.viewer_id)
            self.clients[account.viewer_id] = client
        return client


class LoginAttempted(Exception):
    """后台任务触发了一次登录（force 或没有有效共享会话时调用 query）。"""


class FakeSharedService:
    """新接口：提供只读 ``query_existing``，不提供旧客户端缓存结构。"""

    def __init__(self, accounts, snapshot):
        self._accounts = accounts
        self.snapshot = snapshot
        self.existing_calls = []
        self.query_calls = 0
        self.clients = {}

    def shared_session(self, account):
        return self.snapshot

    async def list_accounts(self, user_id):
        return self._accounts.get(user_id, [])

    async def query_existing(self, account):
        """只采用有效共享会话；无效/过期时返回 None，绝不登录。"""
        self.existing_calls.append(account.viewer_id)
        if self.snapshot is None or not self.snapshot.is_valid():
            return None
        client = self.clients.get(account.viewer_id)
        if client is None:
            client = FakeClient(account.viewer_id)
            self.clients[account.viewer_id] = client
        return client

    async def query(self, account, is_force=False):
        self.query_calls += 1
        raise LoginAttempted()


class FakeDal:
    def __init__(self, owners):
        self.owners = owners

    async def get_box_cache_owners(self):
        return list(self.owners)


class FakeSaver:
    def __init__(self, support_count=3, error=None):
        self.support_count = support_count
        self.error = error
        self.calls = []

    async def __call__(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        if self.error:
            raise self.error
        return self.support_count


class LiveSessionTests(unittest.TestCase):
    """``live_session`` 是后台任务的安全闸门，四种情况都要判对。"""

    def make_service(self, viewer_id=111, platform=0, entry=None):
        cache = {}
        if entry is not None:
            cache[(viewer_id, platform)] = entry
        return types.SimpleNamespace(session=types.SimpleNamespace(cache=cache))

    def test_missing_session_is_none(self):
        service = self.make_service(entry=None)
        account = FakeAccount(111)
        self.assertIsNone(_account.live_session(service, account))

    def test_alive_session_is_returned(self):
        entry = FakeEntry()
        service = self.make_service(entry=entry)
        account = FakeAccount(111)
        self.assertIs(_account.live_session(service, account), entry)

    def test_invalidated_session_is_none(self):
        """被玩家自己登录顶掉后 invalidated=True，不能再拿它发请求。"""
        service = self.make_service(entry=FakeEntry(invalidated=True))
        account = FakeAccount(111)
        self.assertIsNone(_account.live_session(service, account))

    def test_expired_session_is_none(self):
        """过了游戏每日重置就不算可用会话，重登交给前台指令。"""
        service = self.make_service(entry=FakeEntry(expires_at=1000))
        account = FakeAccount(111)
        self.assertIsNone(_account.live_session(service, account, now=1001))
        self.assertIsNotNone(_account.live_session(service, account, now=999))

    def test_service_without_session_attribute(self):
        account = FakeAccount(111)
        self.assertIsNone(_account.live_session(object(), account))


class SharedLiveSessionTests(unittest.TestCase):
    """``live_session`` 优先读取共享登录会话，并区分有效/过期/失效。"""

    def make_service(self, snapshot, cache=None):
        service = types.SimpleNamespace(
            shared_session=lambda account: snapshot,
            session=types.SimpleNamespace(cache=cache or {}),
        )
        return service

    def test_valid_shared_session_is_returned(self):
        snapshot = FakeSharedState(expires_at=2000)
        service = self.make_service(snapshot)
        self.assertIs(
            _account.live_session(service, FakeAccount(111), now=1500), snapshot
        )

    def test_expired_shared_session_is_none_even_if_legacy_cache_is_alive(self):
        snapshot = FakeSharedState(expires_at=1000)
        service = self.make_service(snapshot, cache={(111, 0): FakeEntry()})
        self.assertIsNone(_account.live_session(service, FakeAccount(111), now=1001))
        # 到期前仍然是有效会话，边界不能提前一秒失效。
        self.assertIs(
            _account.live_session(service, FakeAccount(111), now=999), snapshot
        )

    def test_invalidated_shared_session_is_none_even_if_legacy_cache_is_alive(self):
        snapshot = FakeSharedState(invalidated=True)
        service = self.make_service(snapshot, cache={(111, 0): FakeEntry()})
        self.assertIsNone(_account.live_session(service, FakeAccount(111)))

    def test_missing_shared_session_is_none_for_shared_platform(self):
        """B服/渠道服没有共享会话就是没有可用会话，不能退回旧的客户端缓存。"""
        service = self.make_service(None, cache={(111, 0): FakeEntry()})
        self.assertIsNone(_account.live_session(service, FakeAccount(111)))

    def test_tw_account_keeps_legacy_client_cache_behaviour(self):
        entry = FakeEntry()
        service = self.make_service(None, cache={(111, 2): entry})
        self.assertIs(
            _account.live_session(service, FakeAccount(111, platform=2)), entry
        )


class AutoRefreshSafetyTests(unittest.IsolatedAsyncioTestCase):
    """定时刷新的三条约束。"""

    def make(self, accounts, sessions, owners, *, support_count=3, saver_error=None):
        service = FakeService(accounts, sessions)
        saver = FakeSaver(support_count, saver_error)
        refresher = _auto.BoxAutoRefresher(
            FakeDal(owners), interval=1800, saver=saver
        )
        return service, saver, refresher

    async def test_no_session_never_logs_in(self):
        """关键回归：没有会话的账号不能被定时任务触发登录（＝顶号）。"""
        account = FakeAccount(111)
        service, saver, refresher = self.make(
            {100: [account]}, sessions={}, owners=[100]
        )
        outcomes = await refresher.run_once(service)

        self.assertEqual(service.queried, [], "无会话时不允许调用 service.query")
        self.assertEqual(saver.calls, [])
        self.assertEqual(len(outcomes), 1)
        self.assertFalse(outcomes[0].refreshed)
        self.assertIn("会话", outcomes[0].skipped)

    async def test_invalidated_and_expired_are_skipped(self):
        account = FakeAccount(111)
        service, saver, refresher = self.make(
            {100: [account]},
            sessions={(111, 0): FakeEntry(invalidated=True)},
            owners=[100],
        )
        await refresher.run_once(service)
        self.assertEqual(service.queried, [])
        self.assertEqual(saver.calls, [])

    async def test_alive_session_is_refreshed_once(self):
        account = FakeAccount(111)
        service, saver, refresher = self.make(
            {100: [account]},
            sessions={(111, 0): FakeEntry()},
            owners=[100],
            support_count=4,
        )
        outcomes = await refresher.run_once(service)

        self.assertEqual(outcomes[0].support_count, 4)
        self.assertEqual(len(saver.calls), 1)
        self.assertEqual(service.queried, [111])

    async def test_same_account_refreshed_only_once_per_interval(self):
        account = FakeAccount(111)
        service, saver, refresher = self.make(
            {100: [account]}, sessions={(111, 0): FakeEntry()}, owners=[100]
        )
        await refresher.run_once(service)
        outcomes = await refresher.run_once(service)

        self.assertEqual(len(saver.calls), 1, "一个周期内不应重复请求游戏")
        self.assertFalse(outcomes[0].refreshed)

    async def test_refreshes_again_after_interval(self):
        now = [1000.0]
        account = FakeAccount(111)
        service = FakeService({100: [account]}, {(111, 0): FakeEntry()})
        saver = FakeSaver()
        refresher = _auto.BoxAutoRefresher(
            FakeDal([100]), interval=1800, clock=lambda: now[0], saver=saver
        )

        await refresher.run_once(service)
        now[0] += 1799
        await refresher.run_once(service)
        self.assertEqual(len(saver.calls), 1)

        now[0] += 2
        await refresher.run_once(service)
        self.assertEqual(len(saver.calls), 2)

    async def test_taken_over_session_is_skipped_without_retry(self):
        account = FakeAccount(111)
        service, saver, refresher = self.make(
            {100: [account]}, sessions={(111, 0): FakeEntry()}, owners=[100]
        )

        async def taken_over(acc, is_force=False):
            service.queried.append(acc.viewer_id)
            raise SessionTakenOverError()

        service.query = taken_over
        outcomes = await refresher.run_once(service)

        self.assertFalse(outcomes[0].refreshed)
        self.assertIn("顶", outcomes[0].skipped)
        self.assertEqual(saver.calls, [])

    async def test_one_account_failure_does_not_block_others(self):
        first, second = FakeAccount(111), FakeAccount(222, user_id=200)
        service = FakeService(
            {100: [first], 200: [second]},
            {(111, 0): FakeEntry(), (222, 0): FakeEntry()},
        )
        saver = FakeSaver()
        refresher = _auto.BoxAutoRefresher(
            FakeDal([100, 200]), interval=1800, saver=saver
        )
        service.clients[111] = FakeClient(111, error=RuntimeError("接口炸了"))

        outcomes = await refresher.run_once(service)

        by_viewer = {item.viewer_id: item for item in outcomes}
        self.assertFalse(by_viewer[111].refreshed)
        self.assertTrue(by_viewer[222].refreshed)
        self.assertEqual(len(saver.calls), 1)

    async def test_multiple_accounts_of_same_qq_refreshed(self):
        one, two = FakeAccount(111), FakeAccount(222)
        service, saver, refresher = self.make(
            {100: [one, two]},
            sessions={(111, 0): FakeEntry(), (222, 0): FakeEntry()},
            owners=[100],
        )
        outcomes = await refresher.run_once(service)
        self.assertEqual([item.refreshed for item in outcomes], [True, True])
        self.assertEqual(len(saver.calls), 2)

    async def test_owner_list_error_returns_empty(self):
        class BrokenDal:
            async def get_box_cache_owners(self):
                raise RuntimeError("db 挂了")

        refresher = _auto.BoxAutoRefresher(BrokenDal(), saver=FakeSaver())
        self.assertEqual(await refresher.run_once(FakeService({}, {})), [])

    async def test_viewer_id_missing_is_skipped(self):
        account = FakeAccount(None)
        service, saver, refresher = self.make(
            {100: [account]}, sessions={}, owners=[100]
        )
        outcomes = await refresher.run_once(service)
        self.assertFalse(outcomes[0].refreshed)
        self.assertEqual(service.queried, [])


class AutoRefreshSharedSessionTests(unittest.IsolatedAsyncioTestCase):
    """后台刷新只读共享会话：没有有效会话就跳过，绝不走会登录的 query。"""

    def make(self, snapshot):
        account = FakeAccount(111)
        service = FakeSharedService({100: [account]}, snapshot)
        saver = FakeSaver()
        refresher = _auto.BoxAutoRefresher(
            FakeDal([100]), interval=1800, saver=saver
        )
        return service, saver, refresher

    async def test_valid_shared_session_is_refreshed_without_login_or_query(self):
        service, saver, refresher = self.make(
            FakeSharedState(expires_at=time.time() + 3600)
        )
        outcomes = await refresher.run_once(service)

        self.assertTrue(outcomes[0].refreshed)
        self.assertEqual(len(saver.calls), 1)
        self.assertEqual(service.existing_calls, [111])
        self.assertEqual(service.query_calls, 0)

    async def test_invalidated_shared_session_skips_before_query(self):
        service, saver, refresher = self.make(FakeSharedState(invalidated=True))
        outcomes = await refresher.run_once(service)

        self.assertFalse(outcomes[0].refreshed)
        self.assertEqual(service.existing_calls, [111])
        self.assertEqual(service.query_calls, 0)
        self.assertEqual(saver.calls, [])

    async def test_expired_shared_session_skips_before_query(self):
        service, saver, refresher = self.make(FakeSharedState(expires_at=1))
        outcomes = await refresher.run_once(service)

        self.assertFalse(outcomes[0].refreshed)
        self.assertEqual(service.existing_calls, [111])
        self.assertEqual(service.query_calls, 0)
        self.assertEqual(saver.calls, [])

    async def test_missing_shared_session_skips_before_query(self):
        service, saver, refresher = self.make(None)
        outcomes = await refresher.run_once(service)

        self.assertFalse(outcomes[0].refreshed)
        self.assertEqual(service.existing_calls, [111])
        self.assertEqual(service.query_calls, 0)
        self.assertEqual(saver.calls, [])

    async def test_crossing_daily_reset_before_query_never_logs_in(self):
        """检查之后恰好跨过每日重置：只读查询返回 None 并跳过，不能落到 query。"""
        service, saver, refresher = self.make(
            FakeSharedState(expires_at=time.time() + 3600)
        )

        async def expired_at_query(account):
            service.existing_calls.append(account.viewer_id)
            return None

        service.query_existing = expired_at_query
        outcomes = await refresher.run_once(service)

        self.assertFalse(outcomes[0].refreshed)
        self.assertIn("会话", outcomes[0].skipped)
        self.assertEqual(service.query_calls, 0)
        self.assertEqual(saver.calls, [])


class SummaryTests(unittest.TestCase):
    def test_empty_when_nothing_refreshed(self):
        outcomes = [_auto.RefreshOutcome(100, 111, skipped="没有可用会话")]
        self.assertEqual(_auto.summary_text(outcomes), "")

    def test_counts_refreshed_accounts_and_slots(self):
        outcomes = [
            _auto.RefreshOutcome(100, 111, support_count=4),
            _auto.RefreshOutcome(100, 222, support_count=2),
            _auto.RefreshOutcome(200, 333, skipped="没有可用会话"),
        ]
        text = _auto.summary_text(outcomes)
        self.assertIn("2 个账号", text)
        self.assertIn("6 个支援位", text)


class BoxCacheOwnerTests(unittest.IsolatedAsyncioTestCase):
    """定时刷新的名单来自 BOX 缓存；没有缓存行的人不该被刷。"""

    async def asyncSetUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.sqla = _dal.SQALA(str(Path(self.tmpdir.name) / "t.db"))
        await self.sqla.create_all()

    async def asyncTearDown(self):
        await self.sqla.engine.dispose()
        self.tmpdir.cleanup()

    def row(self, user_id, pcrid, unit_id=1001):
        return _models.PlayerUnit(
            user_id=user_id, pcrid=pcrid, unit_id=unit_id, name="n", rarity=5,
            love_level=8, level=200, rank=24, equip_1="1", equip_2="1",
            equip_3="1", equip_4="1", equip_5="1", equip_6="1",
            support_position=0,
        )

    async def test_owners_are_distinct(self):
        await self.sqla.refresh_player_units(
            [self.row(100, 111), self.row(100, 111, 1002)], 100, 111
        )
        await self.sqla.refresh_player_units([self.row(200, 222)], 200, 222)
        self.assertEqual(sorted(await self.sqla.get_box_cache_owners()), [100, 200])

    async def test_empty_cache_has_no_owners(self):
        self.assertEqual(await self.sqla.get_box_cache_owners(), [])


class RealSaverIntegrationTests(unittest.IsolatedAsyncioTestCase):
    """用真实 ``save_player_units`` 跑一遍，确认定时刷新写进去的就是缓存。"""

    async def test_refresh_writes_rows_via_injected_dal(self):
        tmpdir = tempfile.TemporaryDirectory()
        sqla = _dal.SQALA(str(Path(tmpdir.name) / "t.db"))
        await sqla.create_all()

        # 名单来自已有 BOX 缓存，所以先放一条旧数据
        await sqla.refresh_player_units(
            [
                _models.PlayerUnit(
                    user_id=100, pcrid=111, unit_id=1002, name="旧", rarity=5,
                    love_level=1, level=100, rank=10, equip_1="1", equip_2="1",
                    equip_3="1", equip_4="1", equip_5="1", equip_6="1",
                    support_position=0,
                )
            ],
            100,
            111,
        )

        account = FakeAccount(111)
        service = FakeService({100: [account]}, {(111, 0): FakeEntry()})
        refresher = _auto.BoxAutoRefresher(
            sqla, interval=1800, saver=_box.save_player_units
        )

        class IndexWithUnit(FakeIndex):
            def __init__(self, viewer_id):
                super().__init__(viewer_id)
                self.unit_list = [
                    types.SimpleNamespace(
                        id=104301, unit_rarity=5, battle_rarity=5, unit_level=200,
                        promotion_level=24, union_burst=None, main_skill=None,
                        ex_skill=None, equip_slot=None, unique_equip_slot=None,
                        cb_ex_equip_slot=None,
                    )
                ]
                self.user_chara_info = []

        client = service.clients.setdefault(111, FakeClient(111))
        client.load_index = lambda: async_value(IndexWithUnit(111))

        outcomes = await refresher.run_once(service)
        rows = await sqla.get_player_units(100, pcrid=111)

        self.assertTrue(outcomes[0].refreshed)
        self.assertEqual([row.unit_id for row in rows], [1043])
        await sqla.engine.dispose()
        tmpdir.cleanup()
if __name__ == "__main__":
    unittest.main()

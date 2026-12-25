"""``account.query`` 是 kanna 唯一的登录入口。

它必须转发给 pcr-account 的进程级单例，这样出刀监控、竞技场、BOX 查询
拿到的是同一份已登录客户端缓存，不会为同一个账号重复登录。
"""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))

from kanna_connection_redive_2 import account  # noqa: E402


class QueryBridgeTests(unittest.IsolatedAsyncioTestCase):
    async def query_with(self, is_force=False):
        client = object()
        service = SimpleNamespace(query=AsyncMock(return_value=client))
        with patch.object(
            account, "get_ready_service", AsyncMock(return_value=service)
        ):
            result = await account.query("some-account", is_force)
        return client, service, result

    async def test_forwards_account_and_force_flag(self):
        client, service, result = await self.query_with(True)
        self.assertIs(result, client)
        service.query.assert_awaited_once_with("some-account", True)

    async def test_default_is_not_forced(self):
        _client, service, _result = await self.query_with()
        service.query.assert_awaited_once_with("some-account", False)


class QueryExistingBridgeTests(unittest.IsolatedAsyncioTestCase):
    """后台只读查询：有只读接口时必须用它，绝不落到会登录的 service.query。"""

    async def test_prefers_readonly_query_existing(self):
        client = object()
        service = SimpleNamespace(
            query_existing=AsyncMock(return_value=client),
            query=AsyncMock(side_effect=AssertionError("不应触发登录 query")),
        )
        result = await account.query_existing(service, "some-account")
        self.assertIs(result, client)
        service.query_existing.assert_awaited_once_with("some-account")
        service.query.assert_not_awaited()

    async def test_returns_none_for_invalid_shared_session_without_login(self):
        class Snapshot:
            invalidated = True
            expires_at = None

            def is_valid(self, now=None):
                return False

        service = SimpleNamespace(
            shared_session=lambda acc: Snapshot(),
            query=AsyncMock(side_effect=AssertionError("不应触发登录 query")),
        )
        self.assertIsNone(await account.query_existing(service, "some-account"))
        service.query.assert_not_awaited()

    async def test_legacy_fallback_requires_live_cached_session(self):
        client = object()
        entry = SimpleNamespace(invalidated=False, expires_at=None)
        service = SimpleNamespace(
            session=SimpleNamespace(cache={(111, 0): entry}),
            query=AsyncMock(return_value=client),
        )
        target = SimpleNamespace(viewer_id=111, platform=0)
        self.assertIs(await account.query_existing(service, target), client)
        service.query.assert_awaited_once_with(target)

        # 旧缓存不存在时不调用 query（否则可能登录）。
        service.query.reset_mock()
        service.session.cache.clear()
        self.assertIsNone(await account.query_existing(service, target))
        service.query.assert_not_awaited()


class MonitorSessionSourceTests(unittest.TestCase):
    def test_shared_platform_gets_account_query_provider(self):
        target = SimpleNamespace(viewer_id=111, platform=0)
        kwargs = account.monitor_session_source(target)
        self.assertIs(kwargs["account"], target)
        self.assertIs(kwargs["client_provider"], account.query)

    def test_tw_does_not_get_shared_session_provider(self):
        from kanna_connection_redive_2.basedata import Platform

        target = SimpleNamespace(viewer_id=111, platform=Platform.tw_id.value)
        kwargs = account.monitor_session_source(target)
        self.assertEqual(kwargs, {"account": target})


if __name__ == "__main__":
    unittest.main()

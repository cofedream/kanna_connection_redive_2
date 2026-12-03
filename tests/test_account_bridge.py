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


if __name__ == "__main__":
    unittest.main()

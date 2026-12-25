"""kanna 测试共用辅助：只执行指定的源码片段，避开 Hoshino 启动与联网。

监控与账号相关的测试不启动 bot、不连数据库/游戏服；这里集中放测试 helper，
避免每个测试文件各自复制 ``load_methods`` / ``registry_stub`` / ``_async_value``。
"""

from __future__ import annotations

import ast
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]


def load_class(path, class_name, namespace, *, methods=None, keep_bases=False):
    """只执行 ``path`` 中指定类的源码。

    ``methods`` 为 ``None`` 时保留类里全部方法；给集合时只保留同名方法。
    ``keep_bases=False`` 会去掉基类（旧测试隔离 Hoshino 依赖的做法）；
    ``True`` 时保留基类，用来验证类确实继承了共享会话恢复逻辑。
    """
    path = Path(path)
    tree = ast.parse(path.read_text(encoding="utf-8"))
    cls = next(
        node
        for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name == class_name
    )
    if not keep_bases:
        cls.bases = []
    if methods is not None:
        cls.body = [
            node
            for node in cls.body
            if getattr(node, "name", None) in methods
        ]
        if not cls.body:
            cls.body = [ast.Pass()]
    isolated = ast.Module(body=[cls], type_ignores=[])
    namespace.setdefault("__name__", "kanna_test_helper")
    ast.fix_missing_locations(isolated)
    exec(compile(isolated, str(path), "exec"), namespace)
    return namespace[class_name]


def load_methods(path, class_name, methods, namespace):
    """旧接口：只执行指定类里的指定方法（去掉基类）。"""
    return load_class(path, class_name, namespace, methods=methods)


def load_function(path, func_name, namespace):
    """只执行 ``path`` 中的同步/异步函数，去掉装饰器（指令处理器用）。"""
    path = Path(path)
    tree = ast.parse(path.read_text(encoding="utf-8"))
    func = next(
        node
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name == func_name
    )
    func.decorator_list = []
    isolated = ast.Module(body=[func], type_ignores=[])
    namespace.setdefault("__name__", "kanna_test_helper")
    ast.fix_missing_locations(isolated)
    exec(compile(isolated, str(path), "exec"), namespace)
    return namespace[func_name]


def load_module(name, path):
    """按文件路径加载一个不依赖 Hoshino 的模块（例如 monitor_session.py）。"""
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def registry_stub():
    return SimpleNamespace(
        KIND_CLAN="clan",
        register=Mock(),
        unregister=Mock(),
        heartbeat=Mock(),
    )


def async_value(value):
    async def inner():
        return value

    return inner()

"""监控运行状态：``group_id -> bot self_id`` 的内存缓存。

不依赖 bot 框架，``clanbattle`` / ``jjckiller`` 的模型层和 ``monitor.py`` 的
维护指令共用这一份状态。
"""

from typing import Dict

run_group: Dict[int, int] = {}

"""kanna 自己的控制流异常。

协议、登录、过码相关的异常已经统一由 ``pcr_client`` 提供（例如
``pcr_client.DetailHttpError``）。这里只保留监控循环用的 ``CancelledError``，
避免同名的两套异常互相 catch 不到。
"""


class CancelledError(Exception):
    pass

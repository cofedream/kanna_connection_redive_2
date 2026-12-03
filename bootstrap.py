"""kanna 业务库建表。

账号表已经迁移到 pcr-account，这里只创建 kanna 自己的会战、BOX、成员等表。
这个钩子按模块名排在 clanbattle 之前，保证 ``refresh_record`` 启动时不会撞到空库。
"""

from nonebot import on_startup

from .database.dal import pcr_sqla


@on_startup
async def init_database():
    await pcr_sqla.create_all()

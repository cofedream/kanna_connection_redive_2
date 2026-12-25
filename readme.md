# 你只需要出刀2（KCRR 环奈连结R Relink）

## 📋 功能更新

相比 [第一版](https://github.com/SonderXiaoming/kanna_connection_redive)，KCRR 在功能上进行了大幅度的更新和优化，主要包括：

- 🎯 公会深域查询
- 🛡️ 挂会战支援
- 👥 更好的权限管理
- ⚔️ 竞技场杀手（详见下面说明）
- ✨ 更加优雅的代码结构
- 🚀 更快的性能以及高并发支持
- 🌍 三服支持（B服、渠道服、台服）

## ⚠️ 严重警告

**本插件过于方便、优雅、简单，可能会危及公会战、竞技场、"管理困难"、"BOX不对"等经久不衰的重要功能。本人建议各大公会将本插件列为 `禁用` 插件。**

## 📖 项目信息

**项目地址**：[kanna_connection_redive_2](https://github.com/SonderXiaoming/kanna_connection_redive_2)

---

## 🔗 账号与登录：依赖 pcr-account

账号绑定、默认账号、B 站帐密续期和游戏登录会话已经抽成独立插件
[pcr-account](https://github.com/cofedream/pcr-account)。kanna 不再重复实现这些指令；
出刀监控、竞技场、BOX/助战查询都通过它的进程级单例拿同一个已登录客户端，
不会为同一个账号重复登录。

安装（在 HoshinoBot 的 venv 里，用仓库地址并按 tag 固定版本，不要写本地相对路径）：

```bash
cd /path/to/HoshinoBot
.venv/bin/pip install \
  "pcr-account @ git+https://github.com/cofedream/pcr-account.git@v0.3.2"
```

`requirements.txt` 里同样固定在 `v0.3.2`；升级时把 tag 改成新版本再重新执行 `pip install`。

> **共享登录会话需要 pcr-account 0.3.1 及以上**：出刀/竞技场监控的每日重置惰性恢复、
> 采用其他插件发布的会话、`support_query` 的只读刷新（`account.query_existing`
> → `service.query_existing`）都需要包含共享登录会话接口的 pcr-account。
> `requirements.txt` 已固定 `v0.3.2`；在旧版 0.2.0 上代码会安全回退到旧路径
> （`live_session` 读旧客户端缓存、监控通过 `account.query` 走 0.2.0 自己的缓存/重登
> 与退出逻辑、后台刷新只复用旧有效缓存或旧接口），不会崩溃，但没有共享会话与
> 跨插件顶号保护；完整功能请升级到 v0.3.1。

本地需要改 pcr-account 时再用 editable 覆盖（指向同一个 checkout，避免两份单例）：

```bash
.venv/bin/pip install -e /path/to/pcr-account
```

然后把 **两个** 插件都加进 `MODULES_ON`：

```python
MODULES_ON = {
    # ...
    'pcr-account',
    'kanna_connection_redive_2',
}
```

`pcr-account` 的插件目录可以 clone/symlink 成 `hoshino/modules/pcr-account`。
kanna 在 import 阶段就会 `from pcr_account import ...`，所以 **必须 pip 安装**：
pcr-account 0.2.0 的插件壳不再把 `lib/` 注入 `sys.path`，壳和 kanna 都只 import
venv 里按 tag 安装好的那一份。

### 数据目录与旧账号迁移

- 账号库默认在 `~/.pcr_account`；多个插件共享时必须在部署环境统一设置
  `PCR_ACCOUNT_DATA_DIR`（例如指向 `pcr-account/data`，pcr-account 0.2.0 的插件壳
  不再在 import 时自动注入该变量）；
- kanna 的业务库仍然是 `kanna_connection_redive_2/resource/data/data.db`
  （会战记录、BOX、助战等），两边不要混用；
- 升级时让 pcr-account 在首次启动时导入 kanna 旧库里的 `account` / `refreshaccount`：

  ```bash
  export PCR_ACCOUNT_DATA_DIR=/path/to/HoshinoBot/hoshino/modules/pcr-account/data
  export PCR_ACCOUNT_LEGACY_DB=/path/to/HoshinoBot/hoshino/modules/kanna_connection_redive_2/resource/data/data.db
  ```

  也可以在 pcr-account 的 `data/token.json` 里写
  `"legacy_db": ".../resource/data/data.db"`。导入只在 `pcr_account.db` 为空时
  执行一次，旧库只读，重复启动不会重复导入。
- 过码 token（`lulu_token` / `ellye_token` / `lulu_public` / `captcha_wait`）现在由
  pcr-account 的 `data/token.json` 读取；把原来 kanna `resource/data/token.json`
  的内容搬过去即可。

---

## 🔧 账号绑定指南

> **提示**：以下说明中的"+" 表示空格。这些指令由 pcr-account 插件提供，
> kanna 不再重复注册；用法和以前一致。

### 绑定指令

同一个 QQ 可以绑定多个账号，同一个服务器（比如两个 B 服号）也可以绑多个。
在绑定指令末尾加「默认」可以把这次绑定的账号设为默认账号；第一个绑定的账号会自动成为默认账号。

```
加机器人好友后，使用对应命令绑定账号：

【绑定账号 账号 密码】B站帐密方式，access_key 过期可自动续期
【B绑定账号 uid access_key】B服非帐密方式，凭据过期后需重新提取并重新绑定
【渠绑定账号 login_id token】
【台绑定账号 short_udid udid_viewer_id】

在任意绑定指令末尾加「默认」表示把它设为默认账号，例如：
【B绑定账号 uid access_key 默认】
```

### 查看、切换默认与解绑

```
【查看绑定账号】查看当前 QQ 已绑定的所有账号，带 [默认] 的是默认账号
【切换默认账号 序号】把【查看绑定账号】里的某个账号设为默认账号
【解绑账号 服务器或序号】立即删除绑定的账号

服务器可填：B服 / 渠道服 / 台服（也认 渠道、台、qu、tw 等写法）
例如：解绑账号 B服（该服务器只有一个账号时）
      解绑账号 2（按【查看绑定账号】的序号解绑）
      解绑账号 B服 2（解绑该服务器的第 2 个账号）
```

机器人各项指令（出刀监控、竞技场监控、刷新 BOX、刷新助战等）默认使用带 `[默认]` 标记的账号。
切换默认账号后，BOX 缓存仍按账号分别保存，需要重新发送【刷新box缓存】才能更新到新账号的数据；助战缓存（`SupportUnit`）则按**群**保存，每次【刷新助战缓存】会用当前账号看到的公会助战整份替换，换号或换公会后同样要重刷一次。

出刀监控可以临时指定账号，而且不会改变默认账号：

```
【出刀监控】使用默认账号
【出刀监控 2】使用【查看绑定账号】列表里的第 2 个账号
【出刀监控 B服】该服务器只有一个账号时，也可以直接写服务器名
```

解绑会同时清理该账号保存的 B 站帐密续期信息（如果还有其他 QQ 账号共用同一份帐密则会保留），
之后需要重新绑定才能继续使用。如果解绑的是默认账号，会自动把列表里的第一个账号设为新的默认账号。
如果该账号正在用于出刀/竞技场监控，解绑不会自动停止监控，请先手动关闭监控。以上指令私聊机器人和群里发送都可以，但账号信息建议私聊查看。

### 相关工具

- [pcr_login_helper](https://github.com/SonderXiaoming/pcr_login_helper) - 账号提取器（支持B服/渠道服/台服，可提取B服的 uid 和 access_key）
- ⚠️ 台服未经测试，理论上应该也可以，欢迎 PR

---

## 📊 功能详解

> 除特别说明外，本插件指令只在群内生效（Hoshino 的 Service 触发器不处理私聊）；
> 账号绑定/解绑/切换默认账号由 pcr-account 提供，私聊、群聊均可。

 <details><summary><font size=5 >1. 自动报刀</font></summary>

**监控与状态**<br>
【出刀监控 + （序号/服务器）】机器人登录账号，监视出刀情况并记录；不填用默认账号，如【出刀监控 2】【出刀监控 B服】（不支持 @ 别人）<br>
【取消出刀监控】手动退出监控（监控人或管理）<br>
【状态】查看当前进度、监控状态与各王申请<br>
【自动报刀帮助】查看本分类全部指令<br>
<br>
**战报**<br>
【催刀】栞栞谁没出满三刀<br>
【当前战报】本期会战出刀情况<br>
【我的战报 + 游戏名称或游戏ID】栞栞个人出刀情况（重名时请改用ID）<br>
【今日战报 + 游戏名称或游戏ID】栞栞今日个人出刀情况<br>
【昨日战报 + 游戏名称或游戏ID】栞栞昨日个人出刀情况<br>
【今日出刀】/【昨日出刀】今日/昨日全公会出刀情况<br>
【出刀详情 + 出刀编号】栞栞你这刀怎么出的（出刀编号可以通过查看个人战报获得）<br>
<br>
**合刀**<br>
【合刀 + BOSS血量】 查1～4刀满补所需伤害，如【合刀 40000】<br>
【合刀 + BOSS血量 + 刀伤害】 查另一刀满补所需伤害，如【合刀 40955w 27808w】<br>
【合刀 + BOSS血量 + 刀1伤害 + 刀2伤害】 计算两刀合刀的补偿刀时长，如【合刀 46700 36900 40000】<br>
血量与伤害请使用同一单位，支持 50 / 50w / 50万 等写法<br>
<br>
**预约 / 树上 / 申请**<br>
【预约表】栞栞谁预约了<br>
【预约 + 数字 + （周目）+ （留言）】预约boss，周目和留言可不写，默认当前周目；留言不能带空格<br>
【取消预约 + 数字】（本人或管理）取消自己的预约<br>
【清空预约 + 数字】（仅管理）清空该王的全部预约<br>
【查树】栞栞树上有几个人<br>
【上树/挂树 + 数字 + （留言）】失误了，挂树<br>
【下树】寄，掉刀了<br>
【申请出刀 + 数字 + （留言）】申请打boss，boss死亡自动清空<br>
【取消申请】（本人或管理）取消自己的申请<br>
【清空申请】（仅管理）清空该王的全部申请<br>
<br>
**SL**<br>
【sl】/【sl1～sl5】记录SL；当前只有一条进刀时自动结束该刀计时，多条进刀时须用 sl1～sl5 指定王<br>
【sl?】栞栞今天有没有用过sl<br>
<br>
**修正 / 重置**<br>
【修正出刀 + 出刀编号 + （完整刀|尾刀|补偿）】修正错误的刀型记录（编号来自个人战报）<br>
【启用肃正协议】清空本群全部出刀数据（危险！！！）<br>
<br>
⚠️ 机器人因重启/崩溃中断出刀监控时，重启后会自动在对应群补发一条「监控已退出」提醒（含监控编号与监控账号），请重新发送【出刀监控】开启。<br>
⚠️ 【出刀监控】只给发送者本人开监控：不再支持通过 @ 别人 来替他人上号（会把人顶下线）；需要监控别人的号请让本人来发。<br>
⚠️ 以上指令只在群里生效（本插件不处理私聊消息）。【启用肃正协议】【修正出刀】当前未做权限校验，任何群员都能执行，请不要在不可信的群开放。</details>

 <details><summary><font size=5 >2. BOX查询(可查会战助战)</font></summary>
【查box帮助】查看本分类帮助 <br>
【刷新box缓存】会顶号，请注意，机器人自动上号记录你的box与支援位 <br>
【box查询+角色名字】（只查自己，角色名输入【所有】则都查）<br>
【公会box查询+角色名字】查询自己游戏内公会成员的box，不支持输入【所有】（需先绑号，只显示刷新过缓存的人）<br>
【刷新助战缓存】会顶号，请注意，机器人自动上号记录公会助战（同时刷新你自己的助战缓存，【我的助战】会立刻跟着更新） <br>
【精准助战+角色名字】（别名【精确助战】；角色名输入【所有】则都查）<br>
【上/挂 + X支援（或 X助战） + 角色名字】换自己的助战，不支持 @ 别人 <br>
　X 可为：地下城（追忆）/ 团队战（公会战 / 会战 / 公会 / 工会战 / 工会）/ 露娜之塔（露娜塔）/ 关卡（活动），和【我的助战】图片的列头一致，如【上公会战支援 环奈】【挂地下城助战 环奈】<br>
　支援/助战后面可加 1 或 2 指定坑位，如【上公会战支援2 环奈】；不写数字时先填空位，两个都满了会下掉**挂得最久**的那个（挂了不足 30 分钟的支援不能结束，指定到这种坑位会被拒绝并提示还要等多久）<br>
　角色名必须能**整串**认出来：写错一个字或带多余后缀（如「露易斯玛丽」「露易丝玛莉(新年)」）会被判定为无法识别并列出行不通的原因，不会再拿前缀角色（如「露」）去顶支援位 <br>
【我的助战】 查看自己的助战（不要带参数；没有缓存时会提示先刷新，登录会话在线时每 30 分钟自动刷新） <br>
【公会深域查询】 查询自己游戏内公会成员的深域进度，输出与【当前战报】同款表格图（需先绑号）<br>
　表头为 排名 / 昵称 / 骑士等级 / 火深域～暗深域，深域格子写成「阶段-层」，按骑士等级降序排名 <br>
⚠️ 本分类指令只操作发送者自己的账号：不再支持通过 @ 别人 来查/改他人的 BOX 与助战（避免误改支援、顶号下线）；需要帮别人操作请让本人来发。 <br>
</details>

 <details><summary><font size=5 >3. 竞技场杀手</font></summary>
【竞技场杀手帮助】查看本分类帮助 <br>
【竞技场监控】监视自己的排名变化（需绑号，不支持 @ 别人） <br>
【#竞技场监控】同上，但注册为群监控，群内其他人无需再挂即可使用下面的查询 <br>
【竞技场状态】查看竞技场监控状态 <br>
【竞技场杀手 + (开启|关闭) + 竞技场】开启/关闭竞技场提醒，默认全开 <br>
【竞技场杀手 + (开启|关闭) + 公主竞技场】开启/关闭公主竞技场提醒，默认全开 <br>
【取消竞技场监控】（监控人或管理）手动退出自己的监控 <br>
【#取消竞技场监控】（监控人或管理）手动退出群监控 <br>
【#竞技场排行榜+数字】群监控版，数字1～5，每页10名，输出图片 <br>
【竞技场排行榜+数字】个人/群监控版，数字1～3，输出文字列表 <br>
【公主竞技场排行榜+数字】同上，公主竞技场 <br>
【竞技场查ID+排名】查询该排名玩家的信息（输入排名数字，不是UID） <br>
【公主竞技场查ID+排名】同上，公主竞技场 <br>
以上查询类指令都要求先开启【竞技场监控】，或本群已有【#竞技场监控】 <br>
⚠️ 本分类只操作发送者自己的账号：不再支持通过 @ 别人 来替他人开监控（那会拿别人的账号上号，把人顶下线）；需要监控别人的号请让本人来发。 <br>
</details>

 <details><summary><font size=5 >4. 监控维护（仅超管私聊）</font></summary>
【缓存运行群】把当前监控运行群写入文件 <br>
【提醒掉线】向缓存的运行群发送掉线提醒 <br>
这两条只接受超管私聊，群里发送无效；kanna 的其他指令只在群里生效。<br>
</details>
---

## 🖼️ BOX 查询效果展示

![f83157d3b7fe674cd6043c7cb57f24c6_720](https://github.com/user-attachments/assets/f89e4270-a4d4-4ad8-85c8-47c3730cc548)

---

## 📦 安装教程

### 前置依赖

- [pcr-account](https://github.com/cofedream/pcr-account)：账号库、B 站帐密续期与游戏登录，
  **必须 pip 安装并在 `MODULES_ON` 里启用**；
- [pcr-data](https://github.com/cofedream/pcr-data)：游戏数据库、资源清单与图标缓存
  （box 详情的 Ex 装备图标走它的 `DataService.get_ex_equip_icon`，不再请求 wiki），
  **必须 pip 安装**；需要用【更新pcr资源】【查看pcr资源】时把插件壳也加进 `MODULES_ON`；
- [multicq_send](https://github.com/SonderXiaoming/multicq_send)、
  [convert2img](https://github.com/SonderXiaoming/convert2img)：**无需加载**，kanna 直接 import。
  `convert2img` 需为**已兼容 Pillow 10+** 的版本（内部不再直接调 `font.getsize`，
  否则【当前战报】【我的战报】【出刀详情】等表格图会报
  `AttributeError: 'FreeTypeFont' object has no attribute 'getsize'`）。

要求 Python >= 3.10。

### 安装步骤

1. **拉取项目**

   在 `HoshinoBot/hoshino/modules` 目录下执行：

   ```bash
   git clone https://github.com/SonderXiaoming/kanna_connection_redive_2
   git clone https://github.com/cofedream/pcr-account
   git clone https://github.com/cofedream/pcr-data
   ```

2. **安装 pcr-account 与 pcr-data**

   在 HoshinoBot 的 venv 里安装（用仓库地址并按 tag 固定版本，不要写本地相对路径）：

   ```bash
   cd /path/to/HoshinoBot
   .venv/bin/pip install \
     "pcr-account @ git+https://github.com/cofedream/pcr-account.git@v0.3.2" \
     "pcr-data @ git+https://github.com/cofedream/pcr-data.git@v0.1.0"
   ```

   本地开发 pcr-account / pcr-data 时改用
   `pip install -e /path/to/pcr-account`、`pip install -e /path/to/pcr-data`。
   首次部署后发一次【更新pcr资源】（或运行 `python -m pcr_data download`）
   把数据库、角色图标和 Ex 装备图标缓存到本地。

3. **配置模块**

   编辑 `HoshinoBot/hoshino/config/__bot__.py` 文件，在 `MODULES_ON` 中添加：

   ```python
   'pcr-account',
   'pcr-data',
   'kanna_connection_redive_2',
   ```

4. **迁移旧账号（仅升级时）**

   设置 `PCR_ACCOUNT_LEGACY_DB` 指向原来的 `kanna_connection_redive_2/resource/data/data.db`，
   pcr-account 首次启动会把 `account` / `refreshaccount` 两张表导入新库。详见上面
   「数据目录与旧账号迁移」。

5. **重启服务**

   重启 HoshinoBot。启动日志里应该能看到 pcr-account 的建表/导入信息；没有账号时
   发送【绑定账号帮助】会由 pcr-account 回复。

---

## 🧪 开发与测试

kanna 自己的测试不启动 bot、不联网：

```bash
cd /path/to/kanna_connection_redive_2

python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt

python -m unittest discover -s tests -v
# 或者：python -m pytest -q
```

`requirements.txt` 里的 pcr-account 用仓库地址；本地要同时改 kanna 和 pcr-account 时，
在同一个 venv 里用 editable 覆盖：

```bash
pip install -e /path/to/pcr-account
```

测试覆盖账号/BOX 缓存、合刀计算、监控登记等纯逻辑；涉及账号的集成测试请直接复用
pcr-account 仓库的测试，不要在 kanna 里再测一遍绑定/解绑。

图片相关测试（`test_my_support_command.py` 里的详情卡 /【我的助战】渲染用例）会把
渲染结果写到 `tests/output/`（已 gitignore），跑完测试可以直接打开对应 PNG 查看效果；
测试用的图标素材放在 `tests/fixtures/`，不参与运行时加载。

---

## 📝 更新日志

| 版本  | 说明     |
| ----- | -------- |
| 1.0.0 | 好的开始 |
| 未发布 | 升级 pcr-account 到 v0.3.2：`clan_battle/top` 行会币业务错误日志降为 WARNING，不再刷成 ERROR |
| 未发布 | 修复击破 boss 后行会币变化导致 `clan_battle/top` 的 status 3 被误判为顶号、出刀监控退出的问题（依赖 pcr-account v0.3.1） |
| 未发布 | 出刀/竞技场监控接入 pcr-account 共享登录会话（需要 pcr-account v0.3.1）：每日重置后惰性恢复、顶号退出不自动重挂、support_query 后台刷新只读不主动登录 |
| 未发布 | 【box查询】【精准助战】【公会box查询】详情图改为与【我的助战】同款自绘卡片，不再依赖 `pcr_unit.png` 底图；同时解析并展示「通常 EX」与「团队战 EX」两排各 3 件（含强化星级），【我的助战】列内也分两行显示；旧库启动时自动补列，需重新【刷新box缓存】/【刷新助战缓存】一次才能看到通常 EX |
| 未发布 | Ex 装备图标改从 pcr-data 插件获取（`pcr_data.get_ready_service().get_ex_equip_icon()`），移除 pcredivewiki 下载逻辑；未安装/获取失败时使用占位图 |
| 未发布 | 运行时不再从仓库内 `resource/img/support_query/ex_equipment/` 读旧图标缓存，图标统一由 pcr-data 提供；原来的旧 EX 图标移到 `tests/fixtures/` 作为渲染测试素材（另补 4 张普通装备图标），不再放在运行时资源目录 |
| 未发布 | 【box查询】等详情图的普通装备从「强化数字」改为装备图标：解析 `equip_slot.id` 存入 `equip_id_1..6`（旧库启动自动补列），通过 pcr-data 的 `get_equipment_icon()` 取图标并在下方保留强化星级；旧缓存或没有装备 ID 的数据仍退回原来的文字显示，需重新【刷新box缓存】一次才能看到图标 |
| 未发布 | 账号、绑定指令与游戏登录迁移到 pcr-account；kanna 只保留会战/竞技场/BOX 等业务表与监控状态 |
| 未发布 | README 与帮助文本对齐实现：补齐 清空申请、帮助/超管维护指令；修正排行榜上限、查ID参数、已移除的 boss状态 等描述 |
| 未发布 | 移除会战KPI：删除【会战KPI】【kpi调整】【清空kpi】【删除kpi】四条指令及 kpi 模块、ClanBattleKPI 模型与数据访问方法；等效出刀与补正不再提供（旧库中的 clanbattlekpi 表保留未删） |
| 未发布 | 助战/BOX 分类不再接受 @ 别人：上/挂支援、刷新缓存、box 查询、我的助战等指令一律只作用于发送者本人，避免误改他人支援与顶号 |
| 未发布 | 移除【导出原始box】：不再把本人的 BOX 缓存写成 JSON 发到群文件（全群可下载，属个人数据外露） |
| 未发布 | 修复助战指令的静默失败：刷新助战缓存出错/公会为空不再「发了没反应」或清空本群缓存，缺角色名、无缓存时给出提示，深域查询单成员异常不再拖垮整条指令 |
| 未发布 | 监控类指令不再接受 @ 别人：【出刀监控】【竞技场监控】【#竞技场监控】只给发送者本人开监控，避免替他人上号顶号下线 |
| 未发布 | 修复 Pillow 10+ 下表格图全线崩溃：`convert2img` 用 `font.getsize` 量文字，该方法 Pillow 10 起被删除，【当前战报】【我的战报】【出刀详情】及深域表格都会抛 `AttributeError`；修复在 `convert2img` 内部（`getsize` 优先、否则 `getlength`+`getmetrics`），kanna 改为给表格传自带 SourceHanSansCN 字体（`pcrcnfont` 缺字，如「栞」会画成方框） |
| 未发布 | 【公会深域查询】输出改成与【当前战报】同款表格图片：列按 排名/昵称/骑士等级/火～暗深域 排列，深域格子写成「阶段-层」，按骑士等级降序排名；接口出错、公会为空时给提示而不是静默，单个成员读不到只把他标成「读取失败」并继续出图 |
| 未发布 | 【公会box查询】数据源改为与【公会深域查询】一致：按发送者账号所在游戏公会的成员匹配本地 BOX 缓存，不再依赖本群公会绑定（需先绑号）；同号多份缓存按角色去重，回复里附「公会 N 人，其中 M 人有缓存」 |
| 未发布 | 移除「成员管理」分类：【成员管理帮助】【绑定本群公会】【删除本群公会绑定】【退出公会】【账号权限变更】五条指令与 member 模块、ClanBattleMember 模型及其数据访问方法一并删除（公会box 已改为按游戏内公会成员匹配，不再需要本群绑定）；旧库中的 clanbattlemember 表保留未删 |
| 未发布 | 修复角色名被截成单字（如【上公会战支援 露易丝玛丽】挂成「露」）：`name2id` 以前把 `parse_team` 的「最长前缀命中」当成功、静默丢弃残留字符；改为残留非空即判定识别失败并提示「您是要 X 吗」，可改写前缀角色的指令一律不再执行（规则在 `util/chara_name.py`）；同时 `上/挂 X支援` 接受口语写法 `X助战` |
| 未发布 | 【上/挂 X支援】支持指定坑位：【上公会战支援2 环奈】只动第 2 位（数字紧跟支援/助战），占着的人挂满 30 分钟就先结束再上，不足 30 分钟则拒绝并提示还要等几分钟；不写数字时保持原逻辑（先填空位，两个都满才下掉挂得最久的），回话里带上具体坑位（规则在 `support_query/support_slot.py`） |
| 未发布 | 修复头像下载失败导致【上/挂 X支援】误报「更换失败」：redive.estertion.win 超时后 hoshino 会回落到并不存在的 `icon_unit_100031.png`，`FileNotFoundError` 一路冒到 `change_support_unit`，其实支援早就挂上了；现在头像取不到就用 `resource/img/support_query/unknown.png` 占位（`create_img.load_unit_icon`），确认图仍失败也只在回话后面补一句，不再把已经成功的操作说成「更换失败」 |
| 未发布 | 【刷新助战缓存】顺带刷新本人的 BOX / 支援位缓存（复用同一次 `load_index`，不会多上一次号）：以前刷完它去看【我的助战】还是老图，因为【我的助战】读的是 `playerunit` 表，原先只有【刷新box缓存】会写，回话也改成「刷新成功（含你自己的 N 个支援位）」 |
| 未发布 | 【上/挂 X支援】成功后顺手把缓存里对应的那一行支援位改掉（`dal.set_support_position`），原来占着这一位的角色清成非支援位；这样【我的助战】立刻是新的，不用等下一次【刷新box缓存】 |

---

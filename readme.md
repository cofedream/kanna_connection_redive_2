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

安装（在 HoshinoBot 的 venv 里，用仓库地址，不要写本地相对路径）：

```bash
cd /path/to/HoshinoBot
.venv/bin/pip install \
  "pcr-account @ git+https://github.com/cofedream/pcr-account.git@main"
```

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
kanna 在 import 阶段就会 `from pcr_account import ...`，所以 **必须 pip 安装**，
不能只依赖 pcr-account 插件壳在 import 时注入 `sys.path`（插件按名字排序，
kanna 会先加载）。

### 数据目录与旧账号迁移

- 账号库默认在 `pcr-account/data/pcr_account.db`，可以用 `PCR_ACCOUNT_DATA_DIR` 覆盖；
- kanna 的业务库仍然是 `kanna_connection_redive_2/resource/data/data.db`
  （会战记录、BOX、助战、成员等），两边不要混用；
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

机器人各项指令（出刀监控、竞技场监控、刷新 BOX、刷新助战、导出图书馆等）默认使用带 `[默认]` 标记的账号。
切换默认账号后，BOX／助战缓存仍按账号分别保存，需要重新发送【刷新box缓存】【刷新助战缓存】才会更新到新账号的数据。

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

 <details><summary><font size=5 >1. 自动报刀</font></summary>
【出刀监控 + （序号）】机器人登录账号，监视出刀情况并记录；不填序号用默认账号，如【出刀监控 2】<br>
【催刀】栞栞谁没出满三刀<br>
【当前战报】本期会战出刀情况<br>
【我的战报 + 游戏名称】 栞栞个人出刀情况<br>
【今日战报 + 游戏名称】 栞栞今日个人出刀情况<br>
【昨日战报 + 游戏名称】 栞栞昨日个人出刀情况<br>
【出刀详情 + 出刀编号】 栞栞你这刀怎么出的（出刀编号可以通过查看个人战报获得）<br>
【合刀 + BOSS血量】 查1～4刀满补所需伤害，如【合刀 40000】<br>
【合刀 + BOSS血量 + 刀伤害】 查另一刀满补所需伤害，如【合刀 40955w 27808w】<br>
【合刀 + BOSS血量 + 刀1伤害 + 刀2伤害】 计算两刀合刀的补偿刀时长，如【合刀 46700 36900 40000】<br>
【今日出刀】今日出刀情况<br>
【昨日出刀】昨日出刀情况<br>
【启用肃正协议】数据出现异常使用即可清空所有数据（危险！！！）<br>
【修正出刀 + 出刀编号 + （完整刀|尾刀|补偿）】修正错误的刀数记录<br>
【状态】查看当前进度<br>
【boss状态】看看boss里面有几个人<br>
【预约表】栞栞谁预约了<br>
【预约 + 数字 + （周目）+ （留言） 】预约boss, 周目和留言可不写，默认当前周目<br>
【取消预约 + （数字）】取消预约<br>
【清空预约 + （数字）】（仅）管理，清空预约<br>
【查树】栞栞树上有几个人<br>
【下树】寄，掉刀了<br>
【挂树 + 数字】失误了, 寄<br>
【sl】记录sl<br>
【sl?】栞栞今天有没有用过sl<br>
【申请出刀 + 数字 + （留言） 】 申请打boss，boss死亡自动清空<br>
【取消申请】 模拟10次挂10次，老子不打了<br>
⚠️ 机器人因重启/崩溃中断出刀监控时，重启后会自动在对应群补发一条「监控已退出」提醒（含监控编号与监控账号），请重新发送【出刀监控】开启。</details>

 <details><summary><font size=5 >2. BOX查询(可查会战助战)</font></summary>
【刷新box缓存】会顶号，请注意，机器人自动上号记录你的box <br>
【box查询+角色名字】（@别人可以查别人，角色名输入【所有】则都查）<br>
【公会box查询+角色名字】查询绑定公会的玩家的box，不支持输入所有（卡不死你）<br>
【刷新助战缓存】会顶号，请注意，机器人自动上号记录公会助战 <br>
【精确助战+角色名字】（角色名输入【所有】则都查）<br>
【上公会战支援 + 角色名字】换助战，可以at别人 <br>
【上地下城支援 + 角色名字】换助战，可以at别人 <br>
【上关卡支援 + 角色名字】换助战，可以at别人 <br>
【我的助战】 查看自己的助战（登录会话在线时每 30 分钟自动刷新；不在线时看最后一次缓存） <br>
【公会深域查询】 查询公会成员的深域进度 <br>
【导出图书馆 + 目标rank + 角色名字】 将你的box导出到兰德索尔图书馆，并且进行目标rank规划。<br>
rank为小数点，小数点后仅只支持03456。可以叠加中间空格隔开，示例，"导出图书馆 19.6 千爱瑠油腻华哥 18.0 小仓唯美美炸弹人" <br>
</details>

 <details><summary><font size=5 >3. 竞技场杀手</font></summary>
【竞技场监控】：监视排名变化，自动给出复仇阵容 <br>
【#竞技场监控】：同上，但是这个给群里挂，其余人无需再挂即可使用下面功能 <br>
【竞技场状态】：查看竞技场监控状态 <br>
【竞技场杀手 + (开启|关闭) + 竞技场】：开启竞技场提醒，默认全开 <br>
【竞技场杀手 + (开启|关闭) + 公主竞技场】：开启公主竞技场提醒，默认全开 <br>
【取消竞技场监控】：手动退出，对应【竞技场监控】   <br>
【#取消竞技场监控】：手动退出，对应【#竞技场监控】 <br>
【竞技场清次数+数字】：最大5，仅查询 <br>
【公主竞技场清次数】：最大5，仅查询，如果有之前打过的记录，则显示之前打过的防守 <br>
【竞技场排行榜+数字】：最大5，查询10名的排行榜，如1为1-10，2为11-20 <br>
【公主竞技场排行榜+数字】：最大5，同上 <br>
【竞技场查防守+数字】：迅速查作业 <br>
【公主竞技场查防守+数字】：如果有之前打过的记录，则显示之前打过的防守 <br>
【竞技场查ID+排名】：查询对应玩家信息 <br>
【公主竞技场查ID+排名】：查询对应玩家信息 <br>
！！！请注意，ID必须大写 <br>
</details>
 <details><summary><font size=5 >4. 成员管理</font></summary>
 【绑定本群公会】将自己绑定在这个群 <br>
【删除本群公会绑定】将自己踢出公会（管理可以at别人实现踢人效果/输入qq） <br>
【退出公会+群号】将自己踢出公会，用于自己不在公会 <br>
【账号权限变更+数字】0：默认，只允许本人。1：允许管理，2：任何人（对所有绑定账号生效） <br>
</details>
---

## 🖼️ BOX 查询效果展示

![f83157d3b7fe674cd6043c7cb57f24c6_720](https://github.com/user-attachments/assets/f89e4270-a4d4-4ad8-85c8-47c3730cc548)

---

## 📦 安装教程

### 前置依赖

- [pcr-account](https://github.com/cofedream/pcr-account)：账号库、B 站帐密续期与游戏登录，
  **必须 pip 安装并在 `MODULES_ON` 里启用**；
- [multicq_send](https://github.com/SonderXiaoming/multicq_send)、
  [convert2img](https://github.com/SonderXiaoming/convert2img)：**无需加载**，kanna 直接 import。

要求 Python >= 3.10。

### 安装步骤

1. **拉取项目**

   在 `HoshinoBot/hoshino/modules` 目录下执行：

   ```bash
   git clone https://github.com/SonderXiaoming/kanna_connection_redive_2
   git clone https://github.com/cofedream/pcr-account
   ```

2. **安装 pcr-account**

   在 HoshinoBot 的 venv 里安装（用仓库地址，不要写本地相对路径）：

   ```bash
   cd /path/to/HoshinoBot
   .venv/bin/pip install \
     "pcr-account @ git+https://github.com/cofedream/pcr-account.git@main"
   ```

   本地开发 pcr-account 时改用 `pip install -e /path/to/pcr-account`。

3. **配置模块**

   编辑 `HoshinoBot/hoshino/config/__bot__.py` 文件，在 `MODULES_ON` 中添加：

   ```python
   'pcr-account',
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

---

## 📝 更新日志

| 版本  | 说明     |
| ----- | -------- |
| 1.0.0 | 好的开始 |
| 未发布 | 账号、绑定指令与游戏登录迁移到 pcr-account；kanna 只保留会战/竞技场/BOX/成员等业务表与监控状态 |

---

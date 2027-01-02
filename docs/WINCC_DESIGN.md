# WinCC 监控：设计与接口约定

> 用户 2026-12-26：采集机（64 位，OPC DA + OPC UA，开机自启）经 UDP **只发不收**地把数据送到办公网的 MICA 服务器，保存在本机，网页上看工艺流程图、列表、曲线，报表发飞书。两台不同的 WinCC（来源 A、B），先做 500 个点。
> 隔离只靠程序和防火墙，**没有单向网闸**。所以：采集端不开监听端口（只有备用的转发模式在生产网开一个，见下）、不接受任何命令、没有写值接口；接收端核对来源 IP，数据加密并校验。
> **仓库是公开的：真实位号、IP、密钥不进仓库**，测试和示例一律用编的（`DEMO_…`、`192.0.2.x`）。

## 1. 组成

```
WinCC A ─┐ OPC DA / OPC UA（只读）
WinCC B ─┴→ MicaCollector（采集机，Windows 服务，x64）
                │  UDP V4 加密，只发不收；本机另存一份，可手动补发
                ▼
        WorkRecordWincc（MICA 服务器上的接收服务，Python，与网页进程分开）
                │  PostgreSQL 同一个库的 wincc 结构（schema）
                ▼
        网页 /api/wincc/* → /wincc-app/（纯 HTML 页面，嵌在 MICA 里，也能单独全屏打开）
```

- 采集端在 `collector/`（C#，.NET 10，`win-x64` 自带运行环境，不用装 .NET）。
- 接收服务和网页共用 `backend/` 代码和 `.venv`，入口 `backend/run_wincc.py`。更新系统时会停几分钟，靠采集端的重复发送补上。
- 配置表（来源、点名、画面、现场核对、报表、事件）在 `public`，走 Alembic，随 MICA 备份；**历史数据在 `wincc` 结构里，不走 Alembic，不进每日整库备份**（`pg_dump --exclude-schema=wincc`），另备分钟 / 小时汇总，只留最近 2 份。

**备用：操作员站采集，采集机转发**（用户 2026-12-28，采集机读不到 WinCC 时才用）：

```
WinCC 服务器 → 操作员站（MicaCollector，可用 win-x86 版） → 采集机（MicaCollector 的转发模式） → MICA
```

- 采集机收到什么就原样发什么：**不解密、不改包、不回包、没有密钥**，所以协议、密钥、MICA 都不用改，MICA 看到的来源 IP 仍是采集机。重发、存档、手动补发都在操作员站上。
- 只绑定指定的一个生产网 IP；核对来源 IP、代号、外层包头、长度，每个代号限速；目标固定是 MICA 一个地址。UDP 来源 IP 可以伪造，假包会被转发，但 MICA 解不开，会丢掉。
- 同一个代号不能既采集又转发：两台机器用同一个代号发，MICA 会混在一起。
- 不解包重发：那样采集机也要有密钥，还要自己管重发和顺序。不用共享文件夹：会多开 SMB。
- **win-x86 版只为操作员站**：WinCC 自带的 OPC 组件可能只有 32 位的，用 32 位程序就不用往生产电脑上装组件。两种版本同一份代码，结构体布局按位数检查。

## 2. UDP 协议 V4（加密）

小端；每个 UDP 包 ≤ 1200 字节，**每个包自成一体**（丢一个包只少一秒里的几十个点，不会整轮作废）。V3（只签名、明文）没有在现场用过，接收端不收，不能降级。

| 偏移 | 长度 | 内容 |
|---|---|---|
| 0 | 4 | `MWC4` |
| 4 | 1 | 来源：ASCII `A` / `B`… |
| 5 | 3 | 保留 0 |
| 8 | 16 | salt：采集进程每次启动（界面补发每次）用系统随机数生成 |
| 24 | 8 | u64 计数器，从 1 起，**每发一个包加 1，重发也加**，不能回绕 |
| 32 | n | AES-256-GCM 密文：40 字节内层包头 + 内容 |
| 32+n | 16 | GCM 校验 |

- 会话密钥 = HKDF-SHA256（输入 = 来源密钥，salt = 上面的 salt，info = `MICA-WINCC-V4` + 来源字母，32 字节）；nonce = 4 个 0 字节 + 计数器 8 字节；外层 32 字节作附加数据一起校验。
- 来源密钥 32 字节随机，网页生成、base64 显示一次，人工填进采集机；两边都加密保存。
- 防重放：接收端每个来源记最近 32 个会话、每个往回 4096 个包，重复的不收；记录只在内存里，接收服务重启后重新开始。更早的靠业务规则（历史先到先得、实时值不倒退、心跳序号只增）。
- **为什么不用后量子公钥算法（ML-KEM）**（Claude 和 GPT 讨论，2026-12-26）：量子计算机威胁的是 RSA / 椭圆曲线这类公钥交换，这里没有用；AES-256 配预先放好的 256 位密钥本身就抗量子。ML-KEM 只多防「来源密钥单独泄露」，但 .NET 在 Windows 10 上不支持，还多一套公钥要管。OPC UA 那一段用什么算法由 WinCC 决定，不在此列。
- 没有前向保密：来源密钥泄露后，以前抓到的包能被解开。怀疑泄露就在网页上重新生成。
- 加密后每包最多 55 个点。测试向量 `backend/tests/data/wincc_v4_vectors.json` 两边共用。

内层包头 40 字节：

| 偏移 | 类型 | 内容 |
|---|---|---|
| 0 | 4 字节 | `MWC4` |
| 4 | u8 | 类型：1 数据，2 点表，3 心跳，4 WinCC 报警事件，5 报警状态（4、5 见 4.2 节），6 服务心跳（见 2.1 节） |
| 5 | u8 | 来源：ASCII `A` / `B`… |
| 6 | u16 | 标志：bit0 = 重发的包，bit1 = 手动补发 |
| 8 | u64 | 会话 = 程序这次启动的 UTC 毫秒 |
| 16 | u64 | 包序号，会话内从 1 起，**首次发送时**分配；重发的包序号不变（标志变，外层计数器加 1，重新加密） |
| 24 | i64 | 发送时间（UTC 毫秒） |
| 32 | u32 | 点表版本（点表内容的 CRC32，见下） |
| 36 | u16 | 条数 |
| 38 | u16 | 保留 0 |

**数据包**内容：`i64 采样时间（UTC 毫秒，已对齐到采集周期的整数倍）`，然后每条 20 字节：`u16 点序号 | u8 值类型 | u8 0 | u16 OPC DA 质量 | u16 0 | i32 源时间 − 采样时间（毫秒，超界截断，未知 = i32 最小值）| f64 值`。
值类型：0 空，1 数字，2 开关（0 / 1）。质量不是 Good、NaN、无穷 → 类型 0。OPC UA 状态码换算成 DA 质量：Good → 0xC0，Uncertain → 0x40，Bad → 0x00。文字类型的点不支持，按空值发。点的类型以点表为准：采集端识别到开关量后发新版点表，接收端跟着改（1 ↔ 2）。

**点表包**内容：`u16 第几包（从 1 起）| u16 共几包`，然后每条：`u16 点序号 | u8 类型（1 数字 2 开关）| 三段文字（u16 字节长度 + UTF-8）：位号、别名、单位`。点表版本 = 按点序号排好的全部条目字节连起来的 CRC32（zlib 同款）。启动时、点表变化时、以后每 30 秒发一遍。
接收端收齐一版点表后才能解释该版本的数据；不认识的版本先缓存最多 60 秒。旧会话的版本仍能用（重发、补发），所以点表版本要存库。

**心跳包**内容：UTF-8 JSON，每 5 秒一次：`{"protocol":"da|ua","state":"running|connecting|error","error":"短文字","points":500,"good":498,"period_ms":1000,"spool_oldest":毫秒,"app":"1.0.0"}`。

### 2.1 服务心跳：断线是什么原因（用户 2027-01-01，迁移 0102）

上面的心跳由采集子进程发，子进程停了它也停，看不出原因。所以**服务主进程**另外单独发一种包（类型 6），每个启用的来源**每 60 秒一个**（约 500 字节），子进程崩溃、卡死时照样发；启动、子进程退出（最多每 10 秒一次）、停服务、关机时立即加发，停服务和关机连发 3 次。UDP 只发不收，断网期间说不出话，所以恢复后的包里带着断线期间发生过什么。

包头：点表版本 0、条数 0、标志 0；独立的会话号（比上次的大）和包序号。内容是 UTF-8 JSON，**时间一律写「多久以前」（毫秒），不受两台机器时钟不同影响**：

`{"app":"1.2.0","event":"beat","every_s":60,"up_ms":0,"boot_ms":0,"last_end":"stop","worker":"running","restarts":0,"exit":null,"gap":null,"error":""}`

| 字段 | 内容 |
|---|---|
| `event` | `start` / `beat` / `exit`（子进程刚退出）/ `stop`（停服务）/ `shutdown`（Windows 关机、重启） |
| `up_ms`、`boot_ms` | 服务、Windows 已经运行多久 |
| `last_end` | 服务上一次怎么结束的：`first`（没有记录）/ `stop` / `shutdown` / `crash`（没有正常结束：断电、死机、进程被结束） |
| `worker`、`restarts` | 采集子进程 `running` / `stopped`；服务启动以来重启过几次 |
| `exit` | 子进程最近一次退出 `{"why":"exit"\|"hung","code":整数或 null,"ago_ms":…}`，`hung` = 60 秒没进展被结束 |
| `gap` | 这次运行期间最近一次中断 `{"kind":"sleep"\|"send","ago_ms":结束了多久（0 = 还没结束）,"ms":持续多久,"error":…}`。`sleep` = 电脑睡眠或整机卡住（10 秒以上），`send` = 本机发不出去（网线、网卡、路由） |
| `error` | 采集子进程最近的错误，最多 120 字；包太长时和 `gap.error` 一起缩短 |

接收端：
- **不算数据**：不更新 `last_at`，「离线」仍按采集子进程的包判断。旧版采集端没有这种包，一切照旧；旧版接收端不认识类型 6，直接丢掉。
- 断线事件（`wincc_events.kind = offline`）带 `cause`、`detail`，可以在恢复后补上；判断不出就是空，不猜。

| `cause` | 依据 |
|---|---|
| `receiver` | 接收服务自己停过（两次循环隔了 15 秒以上） |
| `stop` / `shutdown` | 收到停服务 / 关机的包，或服务在断线后才启动且 `last_end` 是它 |
| `power` | 服务在断线后才启动，`last_end = crash`，Windows 也是断线后才启动 |
| `crash` | 同上，但 Windows 没有重启过 |
| `worker` | 服务一直在，子进程在断线前后退出过，或断线期间仍收到服务心跳 |
| `sleep` / `local_net` | 服务一直在，`gap` 和断线时段重叠 |
| `network` | 已经恢复，服务一直在，上面都不是：包在路上丢了（交换机、防火墙、线路；用转发时也可能是转发机停了，它没有密钥，自己不发服务心跳） |

- 飞书只发固定的原因文字，不发 `detail`。
- **负担**：每个来源每天 1440 个小包，不新建表、没有定时任务，事件表多两列。

### 丢包怎么补

- 每个数据包发 4 次：立即、2 秒、60 秒、15 分钟后（可在采集端改）。接收端按（来源、点、秒）去重，先到的算数，**重复收到不改数**。所以零星丢包、断网几分钟、服务器更新重启都能自动补上。
- 采集端把数据按小时存在本机（默认 7 天，有容量上限），中断更久时在采集端选时间段「补发」，限速发送。
- 补不上的保持空缺：曲线断开，**绝不补 0**，网页显示完整率。

### 接收端核对

来源 IP 在白名单、长度、包头、GCM 校验、采样时间（不早于秒级保留期，不晚于现在 + 5 分钟）都对才收。校验通过之前不解析内容。重放旧包因为「先到的算数」不会改数；实时值只接受更新的采样时间。

## 3. 存储（`wincc` 结构；SQLite 开发时用单独文件 `data/wincc.db`）

- `sec`：每点每分钟一行，`vals` = 60 个 double（空 = 没收到或质量不好），按天分区，到期整个分区删。`got` = 收到的秒数，`bad` = 质量不好的秒数。
- `minute`：avg / min / max / last / n / bad；开关量的 avg = 开的比例。`hour`：同样的列。
- `sec_run_hours`：状态字的小时运行比例，（小时、点、位）一行，`avg` = 这一位为 1 的比例，`n` = 有效样本（0 = 算过、没数据）。由异常预警从 `sec` 派生，最近两个整小时每次重算（等晚到的包），保留 35 天，名字以 `sec` 开头所以不进备份。500 台约 42 万行、几十 MB。
- 一分钟结束约 10 秒后写库；晚到的数据合并进已有的行，并重算对应的分钟、小时。
- `live`：每个来源一行 JSON（UNLOGGED），每秒更新。
- 保留时间网页可改：秒级默认 7 天，分钟 90 天，小时一直保留（0 = 一直）。磁盘剩余少于 15 GB 时自动先删最旧的秒级分区并报警。

500 点实测推算：秒级每天约 0.48 GB（7 天约 3.4 GB），分钟每天约 0.13 GB（90 天约 12 GB），小时每年约 1 GB。1000 点时接收进程约占一个核心的 0.8%、内存约 172 MB。
5000 点按点数推算：秒级 7 天约 34 GB、分钟 90 天约 120 GB、小时每年约 10 GB，合计约 155 GB。2026-12-29 在开发机的 PostgreSQL 上模拟 5000 点每秒：收包约占一个核心的 1%，每分钟写库约 1.2 秒（1000 点约 0.24 秒），内存约 343 MB，没有丢数据；`/live` 每次约 210 KB（网页 2 秒取一次）。

实现口径：采集周期按来源保存变更记录（精确到分钟），完整率、运行小时都按当时的周期算；连续一小时没有新采样，完整率从下次接入重新起算；超限持续够每个点设定的秒数（`lo_delay` / `hi_delay`，默认 5）才报警，短于「5 秒和 3 个周期中较长的一个」的缺数据不打断计时，恢复有 1% 回差；事件保留 365 天；画面 `data` 的数值在服务端也检查，不是数字的拒收。

## 4. 网页接口（`/api/wincc`）

**按厂使用（0099）**。单厂旧网页可省略厂号。多厂页面在请求地址上带 `?plant_id=…`，写请求必填（也可放在对象正文，和地址必须一致）。列表、搜索、下载、导出、整份保存和版本核对均在所选厂内进行，夹带其他厂的测点、来源或画面时整批拒绝。浏览器本地文件操作的 `/api/transfers` 也要带厂号。来源字母全公司不重复，旧协议、采集程序和历史库不变。准备中的厂可以配置，接收服务按原周期重读已启用厂的来源。

测点、实时值、报警、历史和设备关联按来源。班报及期内的报警统计用该厂的班次时间。曲线组按用户和厂分，停机等没有测点的异常预警也记厂号。部件定义和图片共用，使用次数按本厂画面算。显示设置、显示版本和报表版本存在 `plant_settings`。端口、保留天数仍共用。对外接口由密钥决定厂。报警和输出的空来源列表只代表所属厂全部来源，公司级机器人沿用明确授权的厂范围。

时间一律 UTC 毫秒整数。权限：`wincc.view` 看；`wincc.edit` 改点名、画面、报表；来源、密钥、保留时间只有系统管理员。新权限默认**只有系统管理员有**，在「角色权限」里给别的角色开。
导入导出另外授权：`wincc.export`（要能看或能改）、`wincc.import`（还要 `wincc.edit`）。`/points/import`、`/parts/import`、`/screens/import`、`/export.csv` 由服务器直接核对；浏览器里生成或读取的文件（变量表、画面、离线 HTML、底图）先调 `POST /api/transfers`。只有修改权限的人仍能存自动备份和保存冲突时自己的修改（`wincc_backup`）。

| 接口 | 内容 |
|---|---|
| `GET /meta` | `{plant_id, multi_plant, can_edit, can_export, can_import, is_admin, now, sources:[{code,name}], bot_plants, feishu_ready, ai_ready}` |
| `GET /points` | `[{id, source, item_id, alias, name_zh, name_sr, name_en, unit, kind:"number"|"bool", decimals, lo, hi, lo_delay, hi_delay, alarm, active, source_deleted}]`，延时是整数秒 0～3600。点表包到了自动建；别名、单位只在第一次带入，之后以网页改的为准 |
| `PUT /points` | `[{id, 要改的字段…}]` → 改完的列表 |
| `POST /points/import` | `{items:[{id, text?, base?, 其他要改的字段同 PUT…}]}`，1～5000 条，整批成功或回滚 → `{updated}`。`text` = 只有一种语言的备注，不能和 `name_*` 同时给。和现有任一语言相同就不动。空着的语言先放原文，后台翻译，不等模型。可带预览时的 `base = [name_zh, name_sr, name_en]`（恰好三个字符串）。只有带 `text` 或 `name_*` 时才在锁行后逐项原样核对，任一不同（含刚回填译文）整批返回 409 `wincc point was changed by someone else`。不带 `base` 不核对 |
| `GET /points/plc` | `[{id, plc_conn, plc_group, plc_address}]`，变量在 PLC 里的连接、组、地址，只列至少填了一项的（含停用，不含已删来源），`no-store`。**别的接口都不带这三项**。`PUT /points`、`POST /points/import` 能改这三项（各 ≤ 1024 字，不能有控制字符），要同时给 `base_plc = [连接, 组, 地址]`（预览时的旧值），不符 409；导入时空串 = 不改，PUT 时 `""` = 清空。操作记录只记 `changed` / `cleared` |
| `POST /points/table` | 上传 `.xlsx`（multipart `file`，要 `wincc.import`），只解析，不改测点（操作记录记厂和行数）→ `{sheets:[{name, rows:[[字符串…]]}]}`。10 MB、解压后 50 MB、20 张工作表、合计 10000 行、每行前 30 列；读不了 400，太大 413，行太多 422 |
| `GET /live` | `{now, sources:[{code, state, last_at, error, protocol, points, good, completeness, clock_offset, period_ms}], values:{"点id":[值或null, 质量, 采样时间]}, alarms:{"点id":"lo"|"hi"}}`（`alarms` 只有已经确认的报警）。`state`：`online` / `stale`（超过 5 秒和 3 个采集周期中较长的一个没有新数据）/ `opc_error`（心跳在、采集出错）/ `offline`（> 15 秒什么都没收到）/ `never`。`completeness` = 最近 1 小时收到的比例 0～1（按采集周期算应收多少）。`clock_offset` = 采集机时钟 − 服务器时钟（毫秒，取首次发送的包）。生产网常常没有校时，**判断断线、停更一律用服务器收到的时间，不拿两台机器的时钟比** |
| `GET /trend?points=1,2&start=&end=&max=1500` | `{step, series:[{id, t:[…], avg:[…], min:[…], max:[…]}]}`，step 秒 = 1 / 60 / 3600 或其倍数；没有数据的时段也要有点、值为 null。最多 8 个点 |
| `GET /trend-groups` | 自己的曲线组 `{last:{point_ids, span}|null, groups:[{id, name, point_ids, span}]}`，`span` 秒 = 3600 / 28800 / 86400 / 604800 / 2592000 |
| `PUT /trend-groups/last`、`POST /trend-groups`、`PUT /trend-groups/{id}`、`DELETE /trend-groups/{id}` | 有查看权限就能用，只能动自己的（别人的 404）。`point_ids` 最多 8 个；PUT 只带 `name` = 只改名。重名 409 `duplicate wincc trend group`，超过 30 组 409 `too many wincc trend groups` |
| `GET /sources/diagnostics`（管理员） | `[{code, state, last_at, packet_at, reason, detail, receiver_at}]`，`reason`：null（正常）/ `disabled` / `no_key` / `receiver`（接收服务超过 30 秒没动静）/ `key` / `old` / `code` / `ip` / `clock`（最近 60 秒内拒收过）/ `opc` / `none`（没收到任何包）；有服务心跳的采集端离线时另有 `stop` / `shutdown` / `worker`（`detail` = 错误）/ `silent`（连服务心跳也超过 150 秒没有：关机、死机或断网，恢复后才知道是哪种）。另有 `service`：null 或 `{at, app, up_ms, boot_ms, restarts, worker}`，最近一次服务心跳。拒收原因每个来源只记最近一次，常数内存 |
| `GET /export.csv?points=&start=&end=&step=` | CSV，UTF-8 BOM；第一列本地时间，第二列 UTC 毫秒；防公式注入 |
| `GET /screens`、`POST /screens`、`PUT /screens/{id}`、`DELETE /screens/{id}` | 画面 `{id, version, name_zh, name_sr, name_en, sort, data, has_html}`；POST / PUT 可带底图 `html`（≤ 3 MB，超出 413；PUT 不带 = 不改，`""` = 去掉）；PUT 带 `base_version`，不是最新 → 409 `wincc screen was changed by someone else` |
| `POST /screens/import` | `{dry_run, items:[{name_zh, name_sr, name_en, data, html?, tags, target_id?, base_version?}]}`，1～30 张，至少一种名称非空。返回 `{results:[{id, version, items, pipes, bound, waiting, lost}]}`，顺序同请求。预览时新建的 id、version 为空，覆盖的返回现有值 |
| `PUT /screens/order` | `{ids:[…]}` 须恰好包括本厂全部画面各一次，否则 409。按顺序写 sort = 1…n，版本不变，返回 `{ok:true}` |
| `GET /screens/checks` | `[{screen_id, item_id, result, note, by, at, stale}]`，by 为核对人显示名，at 为 UTC 毫秒，stale 表示当前信号配置与核对时不同 |
| `PUT /screens/{id}/checks` | `{item_id, version, result, note}`，图形编号 1～80 字，备注最多 300 字。result 为 `ok`、`bad` 或 null（取消），版本不符 409，图形不存在 404。返回 `{ok:true}` |
| `GET /screens/{id}/html` | 底图正文 `{id, version, html}`，没有底图时 `html` 为空 |
| `GET /view` | 本人的显示设置 `{shop:{id, name_zh, name_sr, name_en}|null, settings:{…}}`，已合并全厂默认和本车间 |
| `GET /views`、`PUT /views`（`wincc.edit`） | 本厂全部显示设置 `{rev, shops:[…], items:{"default":{…}, "车间 id":{…}}}`，整份替换；`rev` 不是最新 → 409 `wincc view settings were changed`。键见 `routers/wincc_view.py` 的 `Settings`。没有 `wincc.edit` 的人，`/screens`、`/screens/{id}/html`、`/screens/checks`、`/texts` 按 `screens` 过滤 |
| `/out/clients`、`/out/pushes`（管理员） | 数据输出的密钥和推送目标，见 [WINCC_OUTPUT_API.md](WINCC_OUTPUT_API.md) |
| `GET /events?limit=200` | `[{id, kind:"offline"|"online"|"hi"|"lo"|"normal", source, point_id, value, limit, at, duration_s, cause, detail}]`，`duration_s` = 报警前持续了几秒，`cause`、`detail` 只有断线有，见 2.1 节 |
| `GET /reports`、`PUT /reports` | 报表 `[{id, name, kind:"hourly"|"shift"|"daily"|"weekly"|"monthly", time:"HH:MM", lang, point_ids, feishu, enabled, ai}]`，外面包一层 `{rev, items}`，整份替换；`rev` 不是最新 → 409 `wincc reports were changed by someone else` |
| `GET /reports/{id}/preview` | 最近一期 `{title, start, end, rows:[{point_id, name, unit, kind, avg, min, max, last, run_hours, starts, completeness, arrival_rate, valid_rate, expected_count, received_count, valid_count, bad_count, missing_count, quality_status, analysis_allowed}]}` |
| `POST /reports/{id}/send` | 立即发飞书 → `{ok:true}`；没有收 WinCC 报表的机器人 → 400 `feishu is not configured`；部分群失败 → 502 `feishu: some bots failed: 名字` |
| `POST /reports/{id}/ai` | 试写 AI 总结，返回 `{summary, items:[…], sent, skipped}`（`sent` = 实际发给模型的内容，全部跳过时为 null，skipped 为本期跳过数）。要 `wincc.edit`，最长等 4 分钟；报表的 `ai` = 发飞书时附上 |
| `GET /settings`、`PUT /settings`（管理员） | `{rev, port, sec_days, minute_days, hour_days, alarm_feishu, alarm_lang, sources:[{code, name, allowed_ip, enabled, has_key}], retired_sources:[{code, name}], usage:{sec_bytes, minute_bytes, hour_bytes, disk_free}}`；PUT 带 `rev`，不是最新 → 409 `wincc settings were changed by someone else`。`sources` 里没有的来源 = 删除（隐藏、作废密钥）；恢复要写进 `sources` 并列在 `restore_codes`，否则 409 `wincc source code is retired` |
| `GET /bots`、`PUT /bots`（管理员） | 额外的报警机器人 `{rev, items:[{id, name, enabled, lang, sources, kinds, url_hint, has_secret}]}`，整份替换；写入用 `url` / `secret`（不带 = 不改，`secret:""` = 去掉），`kinds` = `limit` / `offline` / `disk`，`sources` 空 = 全部 |
| `POST /bots/{id}/test`（管理员） | 发一条测试 → `{ok:true}`，失败 502 `feishu: delivery failed` |
| `POST /sources/{code}/key`（管理员） | 生成新密钥 → `{key}`，只显示这一次，加密存库 |

画面 `data`（对象，服务端校验字段和大小，≤ 1 MB）：`{w, h, items:[{id, type, x, y, w, h, rot, label_zh…, bind:{run, fault, value, level}, …}], pipes:[…]}`。`bind.runBit` / `bind.faultBit`（0～31，0 = 最低位）= 这个点是状态字，只看这一位，负数按补码算，开关量的点不看；`bind.mul` = 数值显示前乘多少，只影响画面和从画面弹出的曲线窗，曲线页、报警、报表仍用原值。`rot` = 角度，顺时针为正；`neat` = 按新排法画（皮带支腿竖直、名称在转后图形的下面），点过角度按钮才有；`flip` = 左右镜像；管线的 `tee` = 哪一头吸附在别的管线上（`a` / `b` / `ab`，可没有），接的是谁按坐标找；`rev` = 反向运行（只改动画方向，不是现场信号）。`bind.back` = 反转信号（点编号），`backBit`（第几位）、`backOn`（大于它算反转，默认 0.5）、`invB`（反过来）、`backRun`（这个信号本身就代表反向运行）；没接上时存 `wait.back`。`liquid` = 液体颜色（`#rrggbb`，没有就是蓝色）。数据面板：`data.panel` = 代号（`^[a-z0-9][a-z0-9-]{0,39}$`），图形另有 `g`（所在分组的 id）、`tab`（分组当标签页）、`row` / `col`（表格位置，第 0 行、第 0 列是表头）、`unit`、`dec`（单位、小数位，没写用点表的）；`type:"button"` 的 `open` = 要弹出的面板代号；嵌入网址 `/wincc-app/index.html?panel=代号&lang=sr`。服务端把这些当扩展字段原样保存，由 `screen.js` 的 `clean` 校验。`type:"html"` 是底图上的一个元素，`el` = 底图里的 `data-w` 编号，位置按底图量，不能拖。

设备变量：图形另有 `vars`（最多 60 个，`{id, label_zh/sr/en, point 或 wait, unit, dec, mul, show}`）和 `card`（`{dx, dy}`，小面板相对图形左上角）。服务端校验类型，导入时 `point` 和 `bind` 一样按 tags 对点。`type:"cyclonering"`（旋流器组状态环）把 `show` 的变量（最多 12 个）各当一台画，> 0.5 = 打开；变量可带 `bit`（0～31，0 = 最低位，只有状态环用），数值点就只看这一位（开到位）；`shut` = 关到位是同一个字的哪一位，`inv` / `shutInv` = true 时 0 算到位；两位都没到画黄色，都到了当没有数据。核对摘要含信号、顺序、倍率、`bit` 和反转 / 关到位（没设时摘要和以前一样）。`type:"orebin"`（矿仓料堆）把 `show` 的变量（最多 12 个）当物料计画，变量另有 `pos`（在仓宽的百分之几，0～100，不填等距）；图形另有 `high`（满仓高度）、`drop`（落料口位置，5～95 %）、`span`（仓宽，和高度同单位）、`angle`（安息角 10～60°），服务端和 `screen.js` 的 `clean` 都校验。

画面信号和现场核对（用户 2026-12-28，迁移 0080）：

- 图形和管线的 `bind` 里，运行、故障、数值、液位、反转用整数点编号。位索引必须是整数，`on/min/max/mul/backOn` 必须是有限数字，以上都不接受布尔值。`inv/invF/invB/backRun` 必须是布尔值。未接上的信号存入 `wait`，例如 `{"run":["A","DEMO_RUN"]}`，键限 run、fault、value、level、back，来源限 A～Z，位号 1～1024 字。同一键优先用 bind。GET 列表在有 wait 时查一次点表，按来源和位号原样匹配，仅在返回副本中接上。停用点和已删来源的点保留身份，显示仍遵守停用、隐藏规则。
- 文件内编号按每张图的 `tags`（如 `{"1":["A","DEMO_RUN"]}`）转换。items、pipes 是数量，bound 按接上的处数计，waiting 是去重排序的来源与位号对。缺少编号映射时按处计 lost，并去掉该信号专属参数。转换后仍限 1 MB。
- 不指定 target_id 或传 null 就按请求顺序追加。指定时整张覆盖，保留 id 和 sort，版本加一，底图省略或传 null、空串都清空。目标重复 422，base_version 不符 409，整批回滚。预览只检查，不写库。实际导入和其他画面操作均留痕，图形和底图只记数量、大小。
- `wincc_screen_checks` 以画面和图形编号为联合主键。摘要包含上述五路信号（没接反转信号的摘要和以前一样）、位索引、判断值、反向、系数和上下限。按来源和位号识别同一信号，自动接上、移动、改名不影响核对。保存和覆盖清除消失图形的记录，删画面级联删除。

报表按班次口径：夜班归属下班那天（23:00～07:00），见 `RULES.md`「排班」；`shift` 报表在每班结束后发；异常预警（试运行）：`GET /anomalies`（记录 + 各设备积累情况）、`POST /anomalies/{id}` `{verdict}`；表 `wincc_anomalies` 在主库（随每日备份），由接收服务每小时读小时表计算。`hourly` 报表在整点后 MES 写进小时重量即发本班逐小时重量（`Capacity: 7# Belt / 07-08h: 658 t/h / Average`），取数据面板里的小时重量点（`GET /reports/belts` 列出可选面板，`point_ids` 记这些点），预览返回 `rows:[]` 和 `lines`。飞书用现有的群机器人（`feishu.py`）。

| 中文 | Srpski | English |
|---|---|---|
| 到达率 = 实收 / 应收 | Procenat primljenih uzoraka = primljeni / očekivani | Sample arrival rate = received / expected |
| 有效数据率 = 有效 / 应收 | Procenat važećih uzoraka = važeći / očekivani | Valid data rate = valid / expected |
| 缺测 / 质量异常 | Nedostaju uzorci / Loš kvalitet podataka | Missing samples / Bad data quality |
| 数据不足，暂不判断 | Nedovoljno podataka, procena je odložena | Insufficient data, assessment deferred |
| AI 总结因数据不足跳过的测点数 | Broj tačaka preskočenih u AI rezimeu zbog nedovoljno podataka | Points skipped in the AI summary due to insufficient data |

报表两率范围 0～1，无应收样本时均为 null。旧 completeness 保留到达率语义，无应收时为 0。quality_status 为 ok、missing、bad、mixed（两者都有）或 none（无应收）。analysis_allowed 只在应收大于零且有效率至少 80%（暂定）时为真。低于阈值的本期点不外发，上期不足省略 before。全部跳过时不调模型。实时 /live 口径不变。

设备健康监测（`/api/wincc/health`）：`GET ""`、`GET|PUT /{设备}`、`POST /{设备}/recompute`、`POST /{设备}/backtest`、`GET /{设备}/series?key=&days=`、`GET|POST /cases/{卡}`。主库三张表 `health_setups`、`health_baselines`、`health_cases`（随每日备份）；接收服务在异常预警之后计算。

推送的曲线组、分析模板（`/api/wincc/library`）和健康监测的新字段见 [WINCC_LIBRARY_DESIGN.md](WINCC_LIBRARY_DESIGN.md)。

计算测点（`/api/wincc/calcs`，编号是负数，`/live`、`/trend` 也会带）见 [WINCC_CALC_DESIGN.md](WINCC_CALC_DESIGN.md)。

磨矿工艺分析（`/api/wincc/process`）：`GET ""`、`PUT ""`、`GET /{回路}/analysis?days=`、`GET|POST /{回路}/samples`、`DELETE /{回路}/samples/{条}`。主库两张表 `process_circuits`、`process_samples`；打开页面时现算，无定时任务。

### 4.1 流程图部件库（用户 2026-12-28，迁移 0081）

画面里的设备用 `"type":"part_a1234567890z"` 引用部件，前缀后是 12 位小写英文字母或数字。画面自己保存位置、大小、文字、信号绑定，部件只定义图形。所有画面共用当前版，找不到部件仍保留引用、显示占位。停用保留引用。不要把现场位号、脚本或外链写进部件。

#### 画一个部件

下面是一份可以直接 POST 到 `/api/wincc/parts` 的示例。坐标原点在左上角，向右、向下为正。外圈使用系统颜色，横条在运行时绕中心旋转。

```json
{
  "name_zh": "示例转轮",
  "name_sr": "Primer rotora",
  "name_en": "Demo rotor",
  "def": {
    "kind": "shape", "w": 100, "h": 100, "can": ["run"], "words": "run",
    "shapes": [
      {"t": "circle", "x": 50, "y": 50, "r": 46, "role": "motor"},
      {"t": "group", "anim": "spin", "cx": 50, "cy": 50, "dur": 2, "shapes": [
        {"t": "rect", "x": 14, "y": 46, "w": 72, "h": 8, "r": 4, "fill": "#ffffff"}
      ]}
    ]
  }
}
```

`def` 是 JSON 对象。未列出的字段会被拒绝。数字须为有限数，不能用字符串或布尔值代替。下列范围均含端点，带 `?` 的字段可省略。图片换成哈希后，紧凑 UTF-8 JSON 最多 200 KiB。

- `w`、`h` 是设计宽高，各 20～2000。两类部件都要填 `kind`、`w`、`h`、`can`。
- `can` 是不重复的数组，可为空。可选 `run`（含故障）、`level`（液位）、`value`（数值）。`words?` 默认 `run`（运行 / 停止），阀门可用 `open`（打开 / 关闭）。
- `kind:"image"` 还要填 `images`、`frame`。例如 `"images":{"base":"…","run":"…"}`，必填底图 base，可加 run、stop、fault 三张状态图。`frame` 是布尔值，表示是否用色框表示状态。`level?` 是液面矩形 `{"x":10,"y":5,"w":80,"h":90}`，左上角和右下角都要在设计范围内，宽高非负。
- 图片每个值可填库内已有的 SHA-256（64 位小写十六进制），或填 `data:image/png;base64,…`，也可将 png 换成 jpeg 或 webp。格式须与实际内容一致，单张解码后文件最多 512 KiB，长宽各最多 2000 像素。不支持 SVG、GIF。服务端只返回哈希，跨库导入时要把目标库没有的图片换成带数据的形式。
- `kind:"shape"` 还要填 `shapes`，按绘制顺序排列。每组非空，全图共 1～400 项（组自身也计数），最外层图形为第 1 层，最深第 4 层。坐标、位移 −4000～4000，尺寸和半径 0～4000。

| t | 其余字段 | 用法 |
|---|---|---|
| rect | x, y, w, h, r? | 左上角、宽高、圆角半径 |
| circle | x, y, r | 圆心和半径 |
| ellipse | x, y, rx, ry | 中心、横纵半径 |
| line | pts | 折线，2～200 个 `[x,y]` |
| poly | pts | 多边形，3～200 个 `[x,y]` |
| path | d | SVG 路径数据，1～4000 字，只能用 `MmLlHhVvCcSsQqTtAaZz`、数字、逗号、点、正负号、e、E 和空白 |
| text | x, y, text, size | 纯文字 1～40 字，字号 4～200，显示时必须转义 |
| group | shapes, anim?, cx?, cy?, dx?, dy?, dur?, show? | 组合、动画或按状态显示 |
| liquid | d, top, bottom | 容器轮廓（同 path）、满液位和空液位的 y 坐标。全图最多一个，can 必须含 level |

前七种图形可加样式。用 `role` 选系统颜色（body、motor、steel、dark、indicator、hub、blade、inside、shell、rock、roller、mesh、plate，其中 body、motor 和 indicator 随状态变色），用 `fill`、`stroke` 自定填充、描边，两样可以一起用，自定的优先（六位十六进制颜色如 `#3366ff` 或 `none`）。可加 `sw` 线宽 0～40、`opacity` 不透明度 0～1。group 和 liquid 不带这些样式。

组的 `anim` 可选 spin、spinback、flip、shake、slide、blink、move。`cx,cy` 是旋转中心，`dx,dy` 是 move 的位移，`dur` 是周期秒数 0.1～60。`show` 可填 run、stop、fault、na（无数据）之一或它们的数组，例如 `"show":["stop","fault"]` 只在停止或故障时显示。

#### 保存和交换

读需要查看或编辑权限，写需要编辑权限。三语名称每项最多 80 字，至少一项非空，缺项按中、塞、英顺序取首个已有名称，塞语转拉丁字母，不调用翻译服务。全库最多 300 个，含停用；图片连旧版一起最多 200 MB。

| 接口 | 输入和返回 |
|---|---|
| `GET /parts` | 按 id 排列的 `{uid,version,name_zh,name_sr,name_en,active,def,used,updated_at}` 数组。used 按所有画面的图形个数计，同一画面可多次引用 |
| `GET /parts/images/{sha256}` | 原始图片，允许浏览器私有缓存一年 |
| `POST /parts` | 上例格式，返回列表中的一项，新建为第 1 版、启用 |
| `PUT /parts/{uid}` | 同新建，另带 base_version、active，返回新版 |
| `GET /parts/{uid}/versions` | 最新在前，含当前版，最多 20 版。每项 `{version,name_zh,name_sr,name_en,def,at,by}`，by 为显示名，时间均为 UTC 毫秒 |
| `POST /parts/{uid}/restore` | `{version,base_version}`，把指定版的名称和定义存为新版，保留启用状态，返回新版 |
| `DELETE /parts/{uid}?base_version=` | 删除部件及其历史，返回 `{"ok":true}`。仍有引用时 409 `wincc part is in use` |
| `POST /parts/import` | `{replace,items}`，replace 为布尔，1～50 项，每项同新建并带原 uid，可带 base_version（覆盖时不符就 409），批内不能重复。按输入顺序返回 `{results:[{uid,result,version}]}` |

修改和恢复时 base_version 不符返回 409 `wincc part was changed by someone else`。导入整批提交或回滚。不存在就新增（new），名称和定义相同就跳过（same），不同时 replace 为真才覆盖并加一版（updated，保留启用状态），否则保留（kept）。图片按内容去重，保存或删除时清理当前和历史均未使用的图片。三张表都随主库备份。

### 4.2 WinCC 故障消息（用户 2026-12-29）

WinCC 自己的故障消息**实时传进来**（不是定期导入文件）。只看，不在这里确认，不写回 WinCC；转维修任务由人点，不自动派单。

**读取**：来源是 OPC DA 时，采集端用 **OPC A&E 1.10** 订阅（DA 只有数值，没有消息）。OPC UA 来源的报警（Alarms & Conditions）还没做。

- 每路一个单独的子进程 `--alarms A`，默认关。它卡住或崩溃不影响数值采集。
- 只订阅普通事件和条件事件，不订阅操作跟踪事件。类别和属性在运行时向服务器查询，按名称认（`CLASSNAME`、`TYPENAME` 等），不写死编号。
- 「检查报警接口」只连接、只读，列出服务器、类别、属性和当前报警，不保存、不发送。
- 连上、断线重连后都先 Refresh 取当前全部报警。程序没有调用确认、启用、停用接口。

**协议**：外层和加密不变，加两种内层包。旧版 MICA 不认识，直接丢掉，不影响数值。两种包的内层「点表版本」填 0，「条数」填 1，内容都是紧凑 UTF-8 JSON 对象。不认识的字段忽略。

类型 4，**报警事件**，一包一条，和数据包一样发 4 次（重发时包序号不变）：

| 字段 | 内容 |
|---|---|
| `eid` | 16 位小写十六进制。同一件事永远相同，重连、重启、补发都不变，历史按（来源、`eid`）去重 |
| `key` | 16 位小写十六进制，报警对象（源 + 条件 + 类别，有消息编号时再加编号）的编号。按规范源 + 条件唯一；一个源下确有几条时另行分开。`kind:"event"` 时为 `""` |
| `kind` | `in` 出现 / `out` 恢复 / `ack` 已确认 / `event` 普通事件（没有恢复） |
| `active`、`acked` | 布尔，这件事之后的状态。`event` 时都是 false |
| `at` | WinCC 的事件时间，UTC 毫秒 |
| `since` | 这次报警出现的时间，UTC 毫秒，不知道 = 0 |
| `sev` | 1～1000，越大越严重 |
| `text` | 消息文字，最多 300 字（超长截断） |
| `src`、`cond`、`cls`、`typ`、`area` | 源、条件、消息类别、消息类型、区域，各最多 80 字，没有 = `""` |

类型 5，**报警状态**，不重发：

`{"state":"running|connecting|error","error":"短文字，最多 300 字","active":当前未恢复条数,"snap":0,"part":0,"total":0,"keys":[]}`

- 每 10 秒发一次普通状态（`snap` = 0）。
- 每 60 秒，以及每次 Refresh 完成后，发一份**快照**：`snap` = 本次快照编号（会话内递增，从 1 起），分 `total` 包（从 1 起编 `part`），`keys` 合起来是当前全部未恢复报警的 `key`，每包最多 50 个，最多 512 包。一条都没有时也发一包空的。
- 每 5 分钟 Refresh 一次，收完后把当前未恢复的报警重新作为 `in` 事件发一遍（`eid` 不变，包序号是新的），丢过的包由此补上，也确认服务器还能回传消息；60 秒收不完就重连；收的过程中有实时变化的，1 分钟后再核对一次。第一次 Refresh 收完才报 `running`。

**接收端规则**

- 先后只看（会话，包序号），**不比较两台机器的时钟**。采集端保证重启后的会话号比上次大，时钟往回调过也一样。
- 历史：每个（来源、`eid`）只记一次，先到先得。
- 当前报警：每个（来源、`key`）记最后一次生效的（会话，包序号），只有更新的包才能改状态。手动补发（标志 bit1）只进历史，不改当前状态。
- 收齐一份快照后：该来源里没列在快照上、并且最后生效的（会话，包序号）早于这份快照第一包的报警，标为已恢复（`closed` = `sync`，不知道确切时间，历史不补造事件）。缺包的快照作废。
- 类型 4、5 不更新来源的 `last_at`、`clock_offset`、心跳和采样状态：数值采集断了，不能因为报警还在来就显示在线。
- 同一来源、同一 IP 允许数值和报警两个会话同时存在。
- 报警状态超过 30 秒没更新 = `offline`。这时当前报警仍列出，但网页要说明「可能不是最新」。
- 类型、长度、枚举、十六进制格式不对的整包拒收。

**存储**（`public`，Alembic 迁移，随 MICA 备份）

- `wincc_alarms`：当前报警，每个（来源、`key`）一行。恢复后保留行，避免迟到的旧包让它复活；恢复超过 7 天的删掉。
- `wincc_alarm_log`：历史，保留天数在设置里改（`alarm_days`，默认 180，1～3650）。每个来源最多 100 万条，超出删最旧的，防止报警风暴占满硬盘。
- 攒到每秒一次批量写库。

**接口**（`wincc.view`；已删除、停用的来源不出现在当前报警里，历史保留）

| 接口 | 内容 |
|---|---|
| `GET /live` 增加 `faults` | `{total, latest:报警或null, sources:[{code, state, error, status_at}]}`。`state`：`running` / `connecting` / `error` / `offline` / `never`；`sources` 只列收到过报警状态的来源。`latest` = 未恢复里出现最晚的 |
| `GET /faults` | `{now, total, items:[报警]}`，未恢复的，新的在前，最多 500 条，`total` 是全部条数 |
| `GET /faults/history?source=&q=&kind=&start=&end=&before=&limit=100` | `{items:[历史], next}`，按 `at`、`id` 倒序；`next` 是游标（没有更多 = null），原样放进 `before`。`q` 在文字、源、条件、类别、类型、区域里查，不分大小写，`%`、`_` 按原字符。`start`、`end` 是 UTC 毫秒，左闭右开。`limit` 1～200 |

报警：`{source, key, at, since, sev, acked, text, src, cond, cls, typ, area}`。历史：`{id, source, kind, at, sev, acked, text, src, cond, cls, typ, area}`。`GET`、`PUT /settings` 增加 `alarm_days`。

**负担**：没有新增定时任务。每条历史约 0.3～1 KB（含索引，看文字长短），每天 1000 条、存 180 天约 50～200 MB；上限每个来源约 1 GB。这两张表在每日备份里。

**显示**：「报警记录」分三页：当前故障、故障历史、超限和断线。电脑上顶栏下面一行放最新一条和总数（全屏也在），点了弹出列表；手机只放铃铛加数量。补发的旧消息只进历史。消息文字照 WinCC 原文显示，不翻译。

**没做**：画面按钮和设备小窗上标出故障（要先有消息和设备的对应关系）、发飞书、OPC UA 来源的报警。

## 5. 权限以外的安全

- 采集端账号只要 OPC 读权限；程序没有写值代码。
- 采集机防火墙：直接采集时，入站不为本程序开任何规则；启用转发时，只在生产网对登记的操作员站 IP 开这一个 UDP 端口（程序生成命令，人工运行）；MICA 服务器只对采集机 IP 放行 UDP 端口（默认 5100）。
- AES-256-GCM 加密并防伪造：能抓包的人看不到位号和数值，只看得到两台机器的 IP、协议标识、来源字母、随机 salt、计数器、包的大小和频率。采集机本机存档不加密，靠目录权限保护。
- 采集端只发给一个 IPv4 单播地址，拒绝广播、组播；流量见 `RULES.md`「WinCC 监控」。
- 导入的底图按不可信内容处理：清洗 + 不给脚本权限的 iframe + CSP 不许联网。
- 没有网闸时两个网络仍是相通的，程序不能代替网络隔离。

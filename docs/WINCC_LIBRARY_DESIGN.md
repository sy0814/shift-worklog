# 曲线组推送和分析模板（MPP MES）

用户 2027-01-02：曲线组由管理员创建并推送给指定人或所有人，按车间、身份分类；智能分析不止磨机，要有皮带、隔膜泵、浓密机等模板，也能自己建、同样能推送；已建好的都可以自己编辑。Claude 定方案，Codex 审过一轮（2027-01-02）。

## 1. 规则

- **曲线组**：个人的照旧（`wincc_trend_groups` 和接口都不动）。有本厂 `wincc.edit` 的人可以建「推送的曲线组」。收到的人只读，「另存为我的」后随便改。原件改了大家跟着变；撤回或删除后别人看不到，已另存的不受影响。
- **分析模板**：内置模板写在代码里。有本厂 `wincc.edit` 的人可以新建、复制、推送；可以改内置模板（存成本厂一份改动，能恢复默认）。球磨机用专门的规则，不能直接改，可以「复制为自己的模板」（改用通用判法）；它在每台设备上的参数照旧能改。
- **谁能看、谁能改**：没推送的只有创建人看得见。创建人（仍有 `wincc.edit`）能改、撤回、删除；公司业务管理员能改、撤回、删除已推送的（创建人离开后不会没人管）。其他有 `wincc.edit` 的人只有在接收范围里才看得见，能复制、不能改原件。内置模板的改动本厂 `wincc.edit` 都能改。
- **给谁** `audience`：`null` = 没推送；否则 `{all, workshops[], departments[], roles[], users[]}`。收到 = 有本厂查看权限（沿用 `View`）**并且**（`all`，或在 `users` 里，或（选了组织或角色）同时满足所选组织（车间或单位，任一）和所选角色；没选的那一样不限）。按人员本人的实际归属算，不因代管、借调、当前打开的单位改变；按组织 / 角色圈的只限实际归属本厂的人；没设角色的按成员。打开时现算，新来的人自动算进去。`all=true` 时其他要空；`all=false` 且全空不让存。
- 已删除的单位 / 角色 / 人留在 `audience` 里的编号永远匹配不上，**不会因此变成「不限」**；保存时原有的失效编号可以留着，新加的必须有效。
- 推送**不给权限**，只在系统内可见，不发飞书、不外发。套用模板、改限值仍要 `wincc.edit` 且看得见设备。
- **通用模板的设备不进飞书摘要、不进 AI 问答**（名称是人填的，可能带公司资料），球磨机照旧。
- 名称至少填一种语言，缺的按 中 → 英 → 塞 显示，不自动翻译。

## 2. 数据（迁移 0109，只新增表和列）

`wincc_library`：`id, plant_id, kind('trend'|'template'), code(内置模板改动的代号，其余 NULL), names JSON{zh,sr,en}, data JSON, audience JSON NULL, owner_id, updated_by, created_at, updated_at, rev, content_rev`。`(plant_id, code)` 唯一，索引 `(plant_id, kind)`。每厂每种最多 100 个。`rev` 每次改都加（并发检查），`content_rev` 只在 `data` / `names` 变了才加（设备据此提示新版本）。

`health_cases` 加 `template`（String(20)，默认 `''` = 球磨机）：并卡、同类历史、回测对照只认同一模板的卡。

`health_setups.config` 加两个键：`template = {ref, content_rev, names, data}`（**整份冻结**）、`limits = {key: 数}`。没有 `template` = 球磨机，**结果和现在一字不差**（现有测试一行不改地全过）。

曲线组 `data = {point_ids: 1..8, span}`，`span` 五档同个人曲线组，点按厂核对。

模板 `data`：
```
{items: [{key, names, group, kind, unit, low, high, words[], multi, pick, judge, limit, min_delta, tol}],
 diffs: [{key, names, group, unit, op, of[], judge, limit, min_delta}]}
```
- `key`：`[a-z][a-z0-9_]{0,17}`，两边合起来不重复。`group`：motor drive bearing lub cool hyd process work state。`kind`：num temp vib bool（bool 只显示，不判断，group 一定是 state）。`pick`：max / min（多个点取哪个）。
- `judge`：null（只显示）/ rise 高出 / fall 低于 / shift 偏离（绝对值）/ up_pct / down_pct / shift_pct（百分比）。`limit` > 0，是相对同工况中位数的偏差。`min_delta`（可空，≥ 0，默认 0）：百分比判法还要同时差到这么多；中位数为 0 时百分比判法不判（当作没法判断）。
- `tol`（1..50，可空）：有值 = 工况量，按 ±% 找相近工况；判断某个量时不用它自己、也不用它的派生来源做工况。最多 4 个。
- `op`：spread（一项多点的最大 − 最小，`of` 一个）/ diff（前 − 后，`of` 两个）。
- `words`：自动匹配的关键词，最多 8 条、每条 ≤ 40 字；一条里空格隔开的都要有，`-` 开头的不能有，不分大小写；只做包含匹配，不接受正则。匹配看中 / 塞 / 英三种备注。
- items ≤ 40，diffs ≤ 10，名称 ≤ 60 字，单位 ≤ 12 字，low < high，数都要有限；拒绝未知字段。

通用判法沿用现有的基线、稳定小时、覆盖率、持续时间、并卡、排除规则。每个有 `judge` 的量一条规则，`rule = "i:" + key`，`grp` = 它的 group。`params` 只用 min_samples coverage hold_hours gap_hours window_days lag_days。

换模板 / 更新模板（判断有关的内容变了）：没复核的卡清掉按新口径重算（和现在改点位一样），复核过的保留；固定的基线取消，只列、只能固定同一模板的基线（`health_baselines.data` 里记 `template`）；限值里已经没有的 key 去掉。

通用模板的卡在 `evidence.signals[]` 每项里带 `names, unit, judge, limit`，以后模板改了照样看得懂。

## 3. 接口（前缀 /api/wincc，都带 `plant_id` 查询参数）

`GET /library?kind=trend|template` →
```
{can_create, items: [{id|null, ref, kind, builtin, customized, names, data, content_rev, rev, mine, pushed, can_edit, can_delete, updated_at(ms|null), audience?, owner?}]}
```
- `ref`：内置 `b:belt`，其他 `l:12`。内置模板只给有 `wincc.edit` 的人；没改过时 id=null、rev=0、content_rev=1，改过的是 `customized=true`。内置的 `can_delete` 恒 false（恢复默认看 `customized && can_edit`）。
- 球磨机 `ref b:ballmill`，`can_edit=false`，`data` 给的是**通用判法的等价近似**，专供复制。
- `audience`、`owner`（姓名）只给 `can_edit` 的人。

`POST /library` `{kind, names, data, audience|null}` → 单条；`PUT /library/{id}` `{rev, names?, data?, audience?}`（没传 = 不变，显式 null = 撤回）→ 单条；`DELETE /library/{id}?rev=` → 204。
`PUT /library/builtin/{code}` `{rev, names, data}`（第一次 rev=0）→ 单条；`DELETE /library/builtin/{code}?rev=` → 恢复默认后的单条。

`GET /library/people`（要 `wincc.edit`）→ `{workshops:[{id,names}], departments:[{id,workshop_id,names}], roles:[{id,names,department_id}], users:[{id,name,department_id,workshop_id,role_id}]}`。只列本厂的；人只列启用、在职、有本厂查看权限，且在请求人现有人员名单可见范围内的；不带账号名、工号。

`GET /health` 原样，另加 `generic_params`（上面 6 个的 default / min / max）。设备 `items[]` 加 `template`（names，球磨机也给）。`/meta` 的 `health`：能看到任何推送模板的人也为真。

`GET /health/{eid}` 另加：
- `metrics: [{key, names, group, kind, unit, multi, pick, derived, judge, limit, default_limit, tol}]`（按当前模板；球磨机的 judge / limit / tol 给 null，derived 四项也列出）、`group_order`（状态卡顺序）、`param_specs`。
- `setup.template = {ref, content_rev, names}`（球磨机 `b:ballmill`，content_rev 1）、`setup.limits`、`template_status`：`current | newer | gone`（删了或看不见）。
- `suggest` 按当前模板。`cases[]` 加 `template`。`versions[]` 加 `limits`，只列同一模板的版本。

`GET /health/{eid}/template?ref=`（要 `wincc.edit`）→ `{template:{ref,content_rev,names}, metrics, param_specs, suggest}`，换模板时用。

`PUT /health/{eid}` 加 `template: {ref, content_rev}|null`（没传 / null = 保留现在的）和 `limits`（没传 = 保留）。`content_rev` 和库里对不上 409。旧网页（不带这两个字段）照常能用。
`POST /health/{eid}/backtest` 加 `limits`；items 加 `signal`（{names, judge}，球磨机为 null）。

`GET /health/cases?verdict=&limit=50&offset=0` → `{items: [case + {equipment_id, code, names}], total}`，按 last_seen 倒序，只含本人看得见的设备。`verdict` 不传 = 全部，传空串 = 待复核。

错误文字：`invalid library item`(422)、`too many library items`(409)、`library item was changed`(409)、`library item not found`(404)。

## 4. 内置模板

推荐项，现场没有的留空；限值是试点值，不代替厂家和 WinCC 保护限值。共通：电机轴承 / 减速机 / 润滑油温 rise 5 ℃，绕组 rise 5 ℃，振动 up_pct 30 且 min_delta 0.5 mm/s，电流 / 功率 shift_pct 10，供油压力 / 流量 down_pct 15 且 pick=min，过滤器压差 up_pct 20。

| 代号 | 工况（tol） | 判断 | 只显示 |
|---|---|---|---|
| ballmill | 现有 | 现有 | |
| belt 皮带机 | 瞬时量 15、带速 5 | 电流、功率、电机轴承 / 绕组温度、滚筒轴承温度（多点，另有极差）、减速机油温 / 轴承温度、电机 / 减速机 / 滚筒振动、张紧力 shift_pct 15 | 跑偏、打滑、拉绳、堵料、撕裂 |
| diaphragm 隔膜泵 | 冲次 5、出口压力 10 | 流量 down_pct 10、电流、功率、电机温度、减速机油温、动力端轴承温度、润滑油压 / 油温、推进液压力 shift_pct 15、振动 | 进口压力（可为负）、氮气包压力、隔膜破裂、油泵运行 |
| thickener 浓密机 | 给矿流量 15、给矿浓度 15 | 耙架扭矩 up_pct 20、驱动电流 up_pct 20、液压站压力 up_pct 20、电机 / 减速机温度 | 泥层高度、床层压力、底流浓度 / 流量、溢流浊度、絮凝剂流量、耙架高度；提耙、过载、底流泵运行 |
| pump 渣浆泵 | 转速 5、矿浆浓度 15 | 流量 down_pct 15、出口压力 shift_pct 15、电流、功率、泵 / 电机轴承温度、绕组、振动、轴封水压力 / 流量 | 进口压力、池液位 |
| crusher 圆锥破碎机 | 给矿量 15、排矿口 5 | 电流、功率、润滑油温 / 回油温度 / 供油压力 / 过滤器压差、液压压力 shift_pct 15、轴承温度、振动 | 料位；金属探测、油泵运行 |
| flotation 浮选机 / 搅拌槽 | 转速 5、矿浆浓度 15 | 电流、功率、主轴 / 电机轴承温度、减速机油温、振动 | 液位、充气量、泡沫层厚度；鼓风机运行 |

扭矩可能超过 100%，量程放到 200；浊度、流量的量程放宽。

## 5. 负担

不增加定时任务、采集、AI 和飞书调用。每多启用一台设备，每小时多算约 0.2 秒；模板和曲线组最多几 MB。异常记录页改成分页读卡，不再逐台算一遍。回测同时只算一个（忙时 409 `backtest is busy`）。

# 曲线组推送和分析模板（MPP MES）

用户 2027-01-02：曲线组由管理员创建并推送给指定人或所有人，按车间、身份分类；智能分析不止磨机，要有皮带、隔膜泵、浓密机等模板，也能自己建模板、同样能推送；已建好的都可以自己编辑。

## 1. 怎么用

- **曲线组**：个人的照旧（`wincc_trend_groups`，不动）。有 `wincc.edit` 的人可以把当前的点存成「推送的曲线组」，选给谁看。收到的人在同一个下拉框里看到，分「我的 / 推送给我的」两段；原件只读，「另存为我的」后自己随便改。管理的人改了原件，大家看到的跟着变；撤回后别人看不到，已另存的不受影响。
- **分析模板**：内置模板写在代码里。有 `wincc.edit` 的人可以改内置模板（存成本厂的一份改动，能恢复默认）、新建、复制、推送。设备启用健康监测时选一个模板。没推送的自建模板只有本人看得见。
- **给谁**：所有人；或按「车间」和「身份（角色）」圈（两样都选 = 同时满足，只选一样 = 只看那一样），再加上点名的人。按条件存、打开时现算，新来的人自动算进去。
- 推送只在系统内可见，不发飞书、不外发。推送**不给权限**：没有 `wincc.view` 的人照样看不到；套用模板到设备仍要 `wincc.edit`。

## 2. 数据

一张新表 `wincc_library`（迁移 0108，只新增）：
`id, plant_id, kind('trend'|'template'), code(内置模板的改动 = 内置代号，否则空), name, data JSON, audience JSON 可空(空 = 没推送), owner_id, updated_by, updated_at, rev`。
每厂每种最多 100 个；`(plant_id, code)` 唯一。

`audience = {all: bool, departments: [id], roles: [id], users: [id]}`。

曲线组 `data = {point_ids: 1..8, span}`，点按厂核对。

模板 `data`：
```
items: [{key, names{zh,sr,en}, group, kind: num|temp|vib|bool, unit, low, high, words[], multi, pick: max|min,
         judge: null|rise|fall|shift|up_pct|down_pct|shift_pct, limit, tol}]     tol 有值 = 工况量，按 ±tol% 找相近工况
diffs: [{key, names, group, op: diff|spread, of: [..], judge, limit}]
```
- `words`：自动匹配用的关键词，一条里空格隔开的都要有，`-` 开头的不能有；不接受正则（防 ReDoS）。
- `group` 从固定词表选：motor, drive, bearing, lub, cool, hyd, process, work, state。
- 名称至少填一种语言，缺的用已有的显示，**不自动翻译、不外发**。

设备套用模板时把模板整份**冻结**进 `health_setups.config.template = {ref, rev, name, data}`；模板以后改了，页面提示「模板有新版本」，人点了才更新，不会悄悄改变判断口径。没有 `template` 的旧配置 = 内置球磨机，判断结果必须和现在一字不差。

通用模板的判断：沿用现有的基线、稳定小时、持续时间、并卡、排除规则；每个有 `judge` 的量是一条规则（`rule = "i:" + key`）。设备上可以改每个量的限值（`config.limits`）。

## 3. 接口（前缀 /api/wincc，都带 plant_id）

- `GET /library?kind=` → `{can_push, items: [{id, kind, code, name, data, rev, pushed, mine, can_edit, updated_at, audience(只给能改的人), owner(同上)}]}`
- `POST /library` `{kind, name, data, audience|null, code?}`；`PUT /library/{id}` `{rev, name?, data?, audience?}`；`DELETE /library/{id}?rev=`
- `GET /library/people` → `{departments:[{id,names}], roles:[{id,names}], users:[{id,name,department_id,role_id,can_view}]}`（只给 `wincc.edit`）
- `GET /health` 增加 `templates: [{ref, builtin, customized, name/names, rev, data}]`；每台设备的 `GET /health/{eid}` 返回自己在用的 `template`（冻结的那份）、`template_newer`、按该模板的 `suggest`。
- `PUT /health/{eid}` 增加 `template`（ref，可空 = 不变）、`limits`。

`ref`：内置 `b:belt`，自建 `l:12`。

## 4. 内置模板（都是推荐项，现场没有的留空）

- ballmill 球磨机：现有的，不变。
- belt 皮带机：电机电流、功率、带速、瞬时量（工况）、电机轴承温度、滚筒轴承温度、减速机油温、轴承温度、电机 / 减速机振动、张紧力；状态：跑偏、打滑、拉绳、堵料。
- diaphragm 隔膜泵：电机电流、功率、冲次（工况）、出口压力（工况）、进口压力、流量、电机绕组和轴承温度、减速机油温、动力端轴承温度、推进液压力、氮气包压力、润滑油压力和温度、振动；状态：隔膜破裂、油泵运行。
- thickener 浓密机：耙架扭矩（或驱动电流）、液压站压力、耙架高度、给矿流量（工况）、给矿浓度（工况）、底流浓度、底流流量、泥层高度、溢流浊度、絮凝剂流量、电机和减速机温度；状态：提耙、过载。
- pump 渣浆泵、crusher 破碎机、flotation 浮选机（含搅拌）：同样办法。

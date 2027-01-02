# 计算测点（MPP MES）

用户 2027-01-02：系统里有些数据要计算，有些带条件（与或非）。Claude 和 Codex 讨论三轮后定。分工：Codex 后端，Claude 前端。

## 1. 规则

- 计算测点 = 由同一个采集来源的真实测点算出来的量，结果是**数值**或**是 / 否**。全厂共用：有 `wincc.view` 的能看，有 `wincc.edit` 的能建、改、删。
- 第一步只用在画面、数据面板、曲线和个人曲线组。**报警、报表、数据输出接口、设备关联、健康监测、推送的曲线组、AI 都不接受**，原来的规则不动。
- 不能引用别的计算测点，不能跨来源、跨厂。没有手写公式，只有点选；任何地方都不执行用户输入的代码。
- **断线、坏质量、停更、测点停用、来源停用 = 未知**，不当成 0，也不当成「否」：
  - 计算里有一个未知，结果就是未知。除以 0、结果不是有限数 = 未知，原因分开写。
  - 条件用三值逻辑：全部满足 = 有「否」就是否，否则有未知就是未知；任一满足 = 有「是」就是是，否则有未知就是未知；取反未知 = 未知。
  - 「满足条件才算」：条件未知 = 未知；条件为否 = 空或填好的替代数。没用到的那一边不影响结果。
- 状态字取位复用 `signals.bit_of`，不是整数 = 未知。数字不自动当真假。
- **历史逐秒算，再汇总**成平均 / 最小 / 最大（功率 ÷ 产量先平均再除是错的）。只用秒级数据，最多往前 7 天（秒级保留期更短就按保留期），更早留空，不用分钟平均近似。不存历史，没有定时任务。
- 是 / 否的曲线：平均 = 「是」的比例，未知断开。
- 每厂最多 100 个。每厂有总开关，关掉后不计算，引用的地方显示「—」，定义保留。

## 2. 编号

对外编号是**负数**（库里 3 → 接口 `-3`），和真实测点不会重。画面 `bind`、`vars[].point`、曲线 `points=`、个人曲线组都可以用。只认正数的接口自然拒绝它。编号不重用。

每个计算测点有固定的 `uid`（12 位小写字母数字），`item_id = "calc:" + uid`，用在画面文件的 `tags`、`wait` 和现场核对的摘要里：导入到本厂能接回来，别处接不上就显示没有数据。**定义改了，用到它的设备要重新现场核对**（摘要带 `content_rev`），改名、单位、小数位不用。记核对时网页带上看到的版本（`PUT /screens/{id}/checks` 的 `calcs: {编号: content_rev}`，可不带），刚被别人改过就 409。`calc:` 开头的位号只认计算测点，不会接到同名的真实测点上。

## 3. 定义 `def`

```
数值：  {kind:"number", calc:Calc, when:Cond|null, other:数|null}
是/否： {kind:"bool", cond:Cond}

Calc    = {mode:"seq"|"max"|"min", abs:bool, rows:[{op:"+"|"-"|"*"|"/", x:Operand}]}
Operand = {point:id} | {num:数} | {group:Calc}
Cond    = {mode:"all"|"any", rows:[Test]}
Test    = {not:bool, op:">"|">="|"<"|"<="|"="|"!=", l:Operand, r:Operand}
        | {not:bool, op:"on"|"off", point:id, bit:0..31|null}
        | {not:bool, group:Cond}
```

- `seq` **从上往下逐行算**，没有先乘除后加减；第一行的 `op` 必须是 `+`（不使用）。要先算括号里的用 `group`。`max` / `min` 取各行最大 / 最小，`op` 必须是 `+`。`abs` = 最后取绝对值。
- `group` 只能套一层：组里不能再有组。条件里比较的 `l` / `r` 可以是一个计算组，该组里不能再有组；一组条件里面的比较不能再用计算组。
- `on` / `off`：开关量测点不带 `bit`；数字测点必须带 `bit`。`Operand.point` 只能是数字测点。
- 每组 1～12 行，整个定义 1～16 个不同的测点，数字要有限。拒绝未知字段。布尔值不能当数字。`when` 为 null 时 `other` 必须是 null。
- `kind` 建好后不能改。

**耗时和负担**：两个每秒测点、满 7 天（约 121 万个样本）的曲线约 0.5～0.7 秒（开发机，2027-01-02）。实时值随 `/live` 现算，没有计算测点时不多查库。

## 4. 接口（前缀 /api/wincc，都带 `plant_id`）

`GET /calcs` → `{enabled, can_edit, items:[Calc项]}`
Calc 项：`{id(负数), uid, item_id, source, name_zh, name_sr, name_en, unit, decimals, kind, def, rev, content_rev, points:[用到的测点], updated_at(ms)}`

`POST /calcs` `{name_zh, name_sr, name_en, unit, decimals(0..6), def}` → 项。名称至少一种，每种 ≤ 80 字，单位 ≤ 20 字，是 / 否的单位必须为空。名称不自动翻译。
`PUT /calcs/{id}` 同上加 `rev` → 项。`DELETE /calcs/{id}?rev=` → 204；有画面在用 409 `wincc calc is in use`；个人曲线组里的自动去掉。
`PUT /calcs/enabled` `{enabled}` → `{enabled}`。
`POST /calcs/preview` `{def}`（`wincc.edit`）→ `{value, why, at, steps}`，现在的实时值算一遍，不存。
- `steps`：`{路径: {v, why, run?, l?, r?}}`。路径：`calc.0`、`calc.0.g.1`、`when.2`、`when.2.g.0`、`cond.0`、`cond.0.l.1`（比较左边那个计算组的第 2 行）。
- 计算行：`v` = 这一行的数，`run` = 算到这一行的结果。条件行：`v` = 取反后的是 / 否 / null，比较行的 `l`、`r` = 两边的数。`calc`、`when`、`cond` 本身也各有一项。
- `why`：null / `na`（没有数据）/ `div0` / `range`（超出范围）/ `bit`（不是整数，取不了位）。

`GET /live` 的 `values` 多出负数编号：`[值或 null, 质量, 采样时间, content_rev]`，是 / 否给 1 / 0；未知给 `[null, 0, 时间, content_rev]`。网页手上的定义和 `content_rev` 对不上时不显示这个数，先重新取定义。采样时间取实际用到的测点里最早的。`alarms` 不含它们。没有计算测点时结果和现在一字不差。
`GET /trend` 的 `points` 可混用正负编号，合计仍最多 8 个；时间格子和真实测点一致。同时算的历史最多 2 个，等不到 → 503 `wincc calc is busy`。
`GET /export.csv` 不支持负数编号（422）。

错误文字：`invalid wincc calc`(422)、`too many wincc calcs`(409)、`wincc calc was changed by someone else`(409)、`wincc calc not found`(404)、`wincc calc is in use`(409)、`wincc calc points must share one source`(422)、`wincc calc is busy`(503)。

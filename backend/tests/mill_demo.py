"""球磨机健康监测的虚构数据：设备、测点、历史小时值。测试和本机演示共用，不含任何现场数据。"""

from sqlalchemy import text

from app.models import Equipment, EquipmentPoint, HealthSetup, WinccPoint, WinccSource

HOUR, DAY = 3600, 86400
HISTORY = 36 * 24  # 小时

# (名称, 类型, 平时的值, 正常摆动)
POINTS = [
    ("球磨机 运行信号", "bool", 1, 0),
    ("球磨机 变频器电流", "number", 800, 8),
    ("球磨机 功率", "number", 9000, 90),
    ("球磨机 变频器转速", "number", 12, 0.05),
    ("球磨机 主电机定子A1温度", "number", 85, 0.4),
    ("球磨机 主电机定子B1温度", "number", 86, 0.4),
    ("球磨机 主电机定子C1温度", "number", 84, 0.4),
    ("球磨机 主电机驱动侧轴承温度", "number", 52, 0.3),
    ("球磨机 主电机非驱动侧轴承温度", "number", 50, 0.3),
    ("球磨机 磨机固定端轴承1#温度", "number", 58, 0.3),
    ("球磨机 磨机固定端轴承2#温度", "number", 57, 0.3),
    ("球磨机 磨机自由端轴承1#温度", "number", 55, 0.3),
    ("球磨机 小齿轮驱动侧轴承水平振动", "number", 2.0, 0.1),
    ("球磨机 磨机固定端1#高压油压", "number", 8.0, 0.1),
    ("球磨机 磨机润滑站低压油压", "number", 0.4, 0.005),
    ("球磨机 磨机润滑站清洁侧油箱油温", "number", 40, 0.3),
    ("球磨机 冷却水流量", "number", 50, 0.6),
    ("球磨机 冷却水进水温度", "number", 20, 0.2),
    ("球磨机 冷却水出水温度", "number", 28, 0.2),
]
BEARING = "球磨机 磨机固定端轴承1#温度"
WOBBLE = (0, 1, -1, 0.5, -0.5, 0.25, -0.25)  # 固定的摆动，中位数为 0


def build(db, code="DEMO-MILL", source="M", plant_id=None, enabled=True):
    from app.wincc import health
    db.add(WinccSource(code=source, name="演示采集", allowed_ip="127.0.0.1"))
    device = Equipment(code=code, name_zh="演示球磨机", name_en="Demo ball mill", name_sr="Demo kuglični mlin",
                       department_id=1, source_lang="zh", created_by=1, updated_by=1)
    db.add(device)
    db.flush()
    points = {}
    for n, (name, kind, _, _) in enumerate(POINTS):
        point = WinccPoint(source=source, item_id=f"DEMO_{n:02d}", kind=kind, name_zh=name, name_checked=True)
        db.add(point)
        db.flush()
        points[name] = point.id
        db.add(EquipmentPoint(equipment_id=device.id, point_id=point.id, role="run" if n == 0 else "other"))
    slots = {k: dict(points=v, scale=1, checked=True)
             for k, v in health.suggest([(i, n) for n, i in points.items() if kind_of(n) != "bool"]).items()}
    db.add(HealthSetup(equipment_id=device.id, plant_id=plant_id or device.plant_id or 1, enabled=enabled,
                       paused=False, config=dict(slots=slots, params={}), rev=1))
    db.commit()
    return device.id, points


def kind_of(name):
    return next(k for n, k, _, _ in POINTS if n == name)


def fill(store, points, last_hour, change=None, source="M", hours=HISTORY):
    """写到 last_hour 为止的小时值。change(名称, 距今小时数, 默认值) 返回这一小时的值，None = 没有数据。"""
    store.save_period(source, 0, 10)
    rows = []
    for back in range(hours):
        t = last_hour - back * HOUR
        for name, _, usual, wobble in POINTS:
            value = usual + wobble * WOBBLE[(t // HOUR) % len(WOBBLE)]
            if change:
                value = change(name, back, value)
            if value is not None:
                rows.append(dict(t=t, pid=points[name], v=float(value), lo=float(value) - wobble,
                                 hi=float(value) + wobble))
    with store.engine.begin() as c:
        for day in sorted({r["t"] // DAY for r in rows}):
            store._partition(c, day * DAY)  # PostgreSQL 按天分区
        c.execute(text(f"DELETE FROM {store.prefix}hour WHERE t=:t AND pid=:pid"), rows)
        c.execute(text(f"""INSERT INTO {store.prefix}hour(t,pid,avg,min,max,last,n,bad,starts,head,tail)
                           VALUES (:t,:pid,:v,:lo,:hi,:v,360,0,0,:v,:v)"""), rows)


def rising(name, back, value):
    """验收场景：主轴承历史 58℃，最近三天 61、63、65℃。"""
    if name == BEARING and back < 72:
        return (65, 63, 61)[back // 24]
    return value

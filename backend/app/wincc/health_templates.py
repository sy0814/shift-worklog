"""内置模板只提供试点值，绑定的测点、量程和倍率仍需现场核对。"""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

from ..translator import to_latin
from . import health

Name = Annotated[str, StringConstraints(max_length=60, pattern=r"^[^\x00]*$")]
Key = Annotated[str, StringConstraints(strip_whitespace=False, pattern=r"^[a-z][a-z0-9_]{0,17}$")]
Word = Annotated[str, StringConstraints(min_length=1, max_length=40, pattern=r"^[^\x00]+$")]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False, str_strip_whitespace=True)


class Names(StrictModel):
    zh: Name = ""
    sr: Name = ""
    en: Name = ""

    @field_validator("sr", mode="before")
    @classmethod
    def latin(cls, value):
        return to_latin(value) if isinstance(value, str) else value

    @model_validator(mode="after")
    def nonempty(self):
        if not (self.zh or self.sr or self.en):
            raise ValueError
        return self


class Metric(StrictModel):
    key: Key
    names: Names
    group: Literal["motor", "drive", "bearing", "lub", "cool", "hyd", "process", "work", "state"]
    unit: str = Field("", max_length=12, pattern=r"^[^\x00]*$")
    judge: Literal["rise", "fall", "shift", "up_pct", "down_pct", "shift_pct"] | None = None
    limit: float | None = Field(None, gt=0)
    min_delta: float | None = Field(0, ge=0)

    @model_validator(mode="after")
    def check_limit(self):
        if self.judge and self.limit is None:
            raise ValueError
        return self


class Item(Metric):
    kind: Literal["num", "temp", "vib", "bool"]
    low: float
    high: float
    words: list[Word] = Field(default_factory=list, max_length=8)
    multi: bool = False
    pick: Literal["min", "max"] = "max"
    tol: float | None = Field(None, ge=1, le=50)

    @model_validator(mode="after")
    def check_item(self):
        if self.low >= self.high or (self.kind == "bool" and (self.group != "state" or self.judge or self.tol)):
            raise ValueError
        return self


class Diff(Metric):
    op: Literal["spread", "diff"]
    of: list[Key] = Field(min_length=1, max_length=2)


class Template(StrictModel):
    items: list[Item] = Field(min_length=1, max_length=40)
    diffs: list[Diff] = Field(default_factory=list, max_length=10)

    @model_validator(mode="after")
    def check_sources(self):
        keys = {x.key for x in self.items + self.diffs}
        if len(keys) != len(self.items) + len(self.diffs) or sum(x.tol is not None for x in self.items) > 4:
            raise ValueError
        measured = {x.key: x for x in self.items if x.kind != "bool"}
        for d in self.diffs:
            if not set(d.of) <= measured.keys():
                raise ValueError
            if d.op == "spread":
                if len(d.of) != 1 or not measured[d.of[0]].multi:
                    raise ValueError
            elif len(set(d.of)) != 2:
                raise ValueError
        return self


def _names(zh, sr, en):
    return dict(zh=zh, sr=sr, en=en)


def _item(key, group, zh, sr, en, unit, high, *, low=0, kind="num", judge=None, limit=None, tol=None,
          multi=False, pick="max", min_delta=0, words=()):
    return dict(key=key, group=group, names=_names(zh, sr, en), unit=unit, low=low, high=high, kind=kind,
                judge=judge, limit=limit, tol=tol, multi=multi, pick=pick, min_delta=min_delta,
                words=list(words or (zh, sr, en)))


def _temp(key, group, zh, sr, en, *words):
    return _item(key, group, zh, sr, en, "℃", 220, low=-40, kind="temp", judge="rise", limit=5,
                 multi=True, words=words)


def _vib(key, group, zh, sr, en, *words):
    return _item(key, group, zh, sr, en, "mm/s", 100, kind="vib", judge="up_pct", limit=30,
                 min_delta=0.5, multi=True, words=words)


def _state(key, zh, sr, en):
    return _item(key, "state", zh, sr, en, "", 1, kind="bool", multi=True)


def _derived(key, group, zh, sr, en, of, judge, limit):
    return dict(key=key, group=group, names=_names(zh, sr, en), unit="℃", of=list(of),
                op="spread" if len(of) == 1 else "diff", judge=judge, limit=limit, min_delta=0)


def _template(zh, sr, en, items, diffs=()):
    return dict(names=_names(zh, sr, en), data=dict(items=items, diffs=list(diffs)))


def _mill():
    # 复制时只能用通用规则和关键词，不能把专用正则当成用户输入。
    rules = {key: (judge, health.PARAMS[param][0]) for _, _, signals, _ in health.RULES
             for key, judge, param in signals}
    keywords = {
        "current": ["电机 电流", "变频器电流"], "power": ["功率 -因数 -无功"], "speed": ["转速"],
        "stator": ["定子 温度"], "motor_de": ["电机 驱动 轴承 温度 -非驱动"],
        "motor_nde": ["电机 非驱动 轴承 温度"], "motor_vib": ["电机 振动"],
        "feed_temp": ["固定端 轴承 温度", "进料端 轴承 温度"], "disch_temp": ["自由端 轴承 温度", "出料端 轴承 温度"],
        "pinion_temp": ["小齿轮 轴承 温度"], "mill_vib": ["主轴承 振动", "固定端 振动", "自由端 振动"],
        "pinion_vib": ["小齿轮 振动"], "hp_press": ["高压 油压", "高压 压力"], "lp_press": ["低压 油压", "低压 供油 压力"],
        "return_t": ["回油 温"], "supply_t": ["供油 温", "油箱 油温"], "level": ["油箱 液位"],
        "oil_flow": ["油流"], "filter_dp": ["过滤器 压差", "滤芯 压差"], "cool_flow": ["冷却水 流量"],
        "water_in": ["进水 温", "冷却水 进口 温"], "water_out": ["出水 温", "回水 温", "冷却水 出口 温"],
    }
    items = []
    for slot in health.SLOTS:
        key = slot["key"]
        judge, limit = rules.get(key, (None, None))
        words = keywords.get(key, [slot["names"]["zh"]]) + [slot["names"]["sr"], slot["names"]["en"]]
        items.append(dict({k: v for k, v in slot.items() if k != "match"}, judge=judge, limit=limit,
                          words=[s for s in words if len(s) <= 40], pick="max", min_delta=0,
                          tol={"power": 8, "speed": 3, "feed_rate": 8}.get(key)))
    derived = [
        ("stator_spread", "motor", "定子绕组温度极差", "Raspon temperatura namotaja statora", "Stator temperature spread"),
        ("bearing_diff", "bearing", "主轴承温差", "Razlika temperatura glavnih ležajeva", "Main bearing temperature difference"),
        ("motor_diff", "motor", "电机轴承温差", "Razlika temperatura ležajeva motora", "Motor bearing temperature difference"),
        ("cool_dt", "cool", "冷却水温差", "Razlika temperatura rashladne vode", "Cooling water temperature difference"),
    ]
    return _template("球磨机", "Kuglični mlin", "Ball mill", items,
                     [_derived(k, g, zh, sr, en, health.DERIVED[k], *rules[k]) for k, g, zh, sr, en in derived])


CURRENT = _item("current", "motor", "电机电流", "Struja motora", "Motor current", "A", 5000,
                judge="shift_pct", limit=10, words=("电流", "struja", "current"))
POWER = _item("power", "motor", "电机功率", "Snaga motora", "Motor power", "kW", 30000,
              judge="shift_pct", limit=10, words=("功率 -因数 -无功", "snaga", "power -factor"))
SPEED = _item("speed", "work", "转速", "Brzina obrtanja", "Rotational speed", "rpm", 10000, tol=5,
              words=("转速", "brzina", "speed", "rpm"))
DENSITY = _item("density", "work", "矿浆浓度", "Koncentracija pulpe", "Slurry concentration", "%", 100, tol=15)
MOTOR_BEARING = _temp("motor_bearing", "motor", "电机轴承温度", "Temperatura ležaja motora", "Motor bearing temperature",
                      "电机 轴承 温", "motor ležaj temp", "motor bearing temp")
WINDING = _temp("winding", "motor", "电机绕组温度", "Temperatura namotaja motora", "Motor winding temperature",
                "绕组 温", "定子 温", "namotaj temp", "winding temp")
MOTOR_TEMP = _temp("motor_temp", "motor", "电机温度", "Temperatura motora", "Motor temperature",
                   "电机 温", "motor temp")
GEAR_OIL = _temp("gear_oil", "drive", "减速机油温", "Temperatura ulja reduktora", "Gearbox oil temperature",
                 "减速机 油 温", "reduktor ulj temp", "gearbox oil temp")
OIL_TEMP = _temp("oil_temp", "lub", "润滑油温度", "Temperatura ulja za podmazivanje", "Lubricating oil temperature",
                 "润滑 油 温 -回油", "podmazivanje ulj temp", "lubricat oil temp")
OIL_PRESS = _item("oil_press", "lub", "润滑油供油压力", "Dovodni pritisak ulja za podmazivanje", "Lube oil supply pressure",
                  "MPa", 60, judge="down_pct", limit=15, multi=True, pick="min",
                  words=("润滑 油压", "供油 压力", "pritisak ulja", "oil pressure"))
OIL_RUN = _state("oil_run", "油泵运行", "Pumpa za ulje radi", "Oil pump running")
VIB = _vib("vibration", "bearing", "振动", "Vibracije", "Vibration")
INLET = _item("inlet", "process", "进口压力", "Usisni pritisak", "Inlet pressure", "MPa", 60, low=-1)
LEVEL = _item("level", "process", "液位", "Nivo tečnosti", "Liquid level", "%", 110)


BUILTINS = {
    "ballmill": _mill(),
    "belt": _template("皮带机", "Trakasti transporter", "Belt conveyor", [
        _item("rate", "work", "瞬时量", "Trenutni protok", "Instantaneous throughput", "t/h", 100000, tol=15),
        _item("speed", "work", "带速", "Brzina trake", "Belt speed", "m/s", 30, tol=5),
        CURRENT, POWER, MOTOR_BEARING, WINDING,
        _temp("drum_temp", "bearing", "滚筒轴承温度", "Temperatura ležaja bubnja", "Pulley bearing temperature",
              "滚筒 轴承 温", "bubnj ležaj temp", "pulley bearing temp", "drum bearing temp"),
        GEAR_OIL,
        _temp("gear_bearing", "drive", "减速机轴承温度", "Temperatura ležaja reduktora", "Gearbox bearing temperature",
              "减速机 轴承 温", "reduktor ležaj temp", "gearbox bearing temp"),
        _vib("motor_vib", "motor", "电机振动", "Vibracije motora", "Motor vibration", "电机 振动", "motor vib"),
        _vib("gear_vib", "drive", "减速机振动", "Vibracije reduktora", "Gearbox vibration", "减速机 振动", "reduktor vib", "gearbox vib"),
        _vib("drum_vib", "bearing", "滚筒振动", "Vibracije bubnja", "Pulley vibration", "滚筒 振动", "bubnj vib", "pulley vib"),
        _item("tension", "drive", "张紧力", "Sila zatezanja", "Belt tension", "kN", 10000, judge="shift_pct", limit=15),
        _state("deviation", "跑偏", "Skretanje trake", "Belt misalignment"),
        _state("slip", "打滑", "Proklizavanje", "Belt slip"),
        _state("pull", "拉绳", "Potezni prekidač", "Pull cord"),
        _state("blocked", "堵料", "Začepljenje", "Material blockage"),
        _state("tear", "撕裂", "Cepanje trake", "Belt tear"),
    ], [_derived("drum_spread", "bearing", "滚筒轴承温度极差", "Raspon temperatura ležajeva bubnja",
                 "Pulley bearing temperature spread", ["drum_temp"], "rise", 5)]),
    "diaphragm": _template("隔膜泵", "Membranska pumpa", "Diaphragm pump", [
        _item("strokes", "work", "冲次", "Broj hodova u minuti", "Stroke rate", "min⁻¹", 1000, tol=5),
        _item("outlet", "work", "出口压力", "Potisni pritisak", "Outlet pressure", "MPa", 100, tol=10),
        _item("flow", "process", "流量", "Protok", "Flow rate", "m³/h", 100000, judge="down_pct", limit=10, pick="min"),
        CURRENT, POWER, MOTOR_TEMP, GEAR_OIL,
        _temp("end_bearing", "bearing", "动力端轴承温度", "Temperatura ležaja pogonskog kraja", "Power end bearing temperature"),
        OIL_PRESS, OIL_TEMP,
        _item("propulsion", "hyd", "推进液压力", "Pritisak pogonske tečnosti", "Propelling fluid pressure",
              "MPa", 100, judge="shift_pct", limit=15),
        VIB, INLET,
        _item("nitrogen", "process", "氮气包压力", "Pritisak u azotnom akumulatoru", "Nitrogen accumulator pressure", "MPa", 100),
        _state("rupture", "隔膜破裂", "Pucanje membrane", "Diaphragm rupture"), OIL_RUN,
    ]),
    "thickener": _template("浓密机", "Zgušnjivač", "Thickener", [
        _item("feed", "work", "给矿流量", "Protok napajanja", "Feed flow", "m³/h", 100000, tol=15),
        _item("density", "work", "给矿浓度", "Koncentracija napajanja", "Feed concentration", "%", 100, tol=15),
        _item("torque", "drive", "耙架扭矩", "Obrtni moment grabulja", "Rake torque", "%", 200, judge="up_pct", limit=20),
        _item("current", "motor", "驱动电流", "Struja pogona", "Drive current", "A", 5000, judge="up_pct", limit=20),
        _item("pressure", "hyd", "液压站压力", "Pritisak hidraulične stanice", "Hydraulic unit pressure", "MPa", 100,
              judge="up_pct", limit=20),
        MOTOR_TEMP, _temp("gear_temp", "drive", "减速机温度", "Temperatura reduktora", "Gearbox temperature"),
        _item("bed", "process", "泥层高度", "Visina sloja mulja", "Mud bed height", "m", 100),
        _item("bed_press", "process", "床层压力", "Pritisak sloja", "Bed pressure", "kPa", 5000),
        _item("under_density", "process", "底流浓度", "Koncentracija donjeg toka", "Underflow concentration", "%", 100),
        _item("under_flow", "process", "底流流量", "Protok donjeg toka", "Underflow rate", "m³/h", 100000),
        _item("turbidity", "process", "溢流浊度", "Mutnoća preliva", "Overflow turbidity", "NTU", 1000000),
        _item("flocculant", "process", "絮凝剂流量", "Protok flokulanta", "Flocculant flow", "m³/h", 100000),
        _item("height", "drive", "耙架高度", "Visina grabulja", "Rake height", "mm", 20000),
        _state("lift", "提耙", "Podizanje grabulja", "Rake lifting"),
        _state("overload", "过载", "Preopterećenje", "Overload"),
        _state("under_run", "底流泵运行", "Pumpa donjeg toka radi", "Underflow pump running"),
    ]),
    "pump": _template("渣浆泵", "Pumpa za pulpu", "Slurry pump", [
        SPEED, DENSITY,
        _item("flow", "process", "矿浆流量", "Protok pulpe", "Slurry flow", "m³/h", 100000,
              judge="down_pct", limit=15, pick="min", words=("流量 -轴封", "protok pulpe", "slurry flow")),
        _item("outlet", "process", "出口压力", "Potisni pritisak", "Outlet pressure", "MPa", 60, judge="shift_pct", limit=15),
        CURRENT, POWER, MOTOR_BEARING, WINDING,
        _temp("pump_bearing", "bearing", "泵轴承温度", "Temperatura ležaja pumpe", "Pump bearing temperature",
              "泵 轴承 温 -电机", "pump ležaj temp -motor", "pump bearing temp -motor"),
        VIB,
        _item("seal_press", "cool", "轴封水压力", "Pritisak zaptivne vode", "Seal water pressure", "MPa", 60,
              judge="down_pct", limit=15, pick="min", multi=True),
        _item("seal_flow", "cool", "轴封水流量", "Protok zaptivne vode", "Seal water flow", "m³/h", 100000,
              judge="down_pct", limit=15, pick="min", multi=True),
        INLET, _item("level", "process", "池液位", "Nivo u bazenu", "Sump level", "%", 110),
    ]),
    "crusher": _template("圆锥破碎机", "Konusna drobilica", "Cone crusher", [
        _item("rate", "work", "给矿量", "Dotok rude", "Ore feed rate", "t/h", 100000, tol=15),
        _item("gap", "work", "排矿口", "Izlazni otvor", "Discharge opening", "mm", 1000, tol=5),
        CURRENT, POWER, OIL_TEMP, _temp("return_t", "lub", "回油温度", "Temperatura povratnog ulja", "Return oil temperature"),
        OIL_PRESS,
        _item("filter_dp", "lub", "过滤器压差", "Diferencijalni pritisak filtera", "Filter differential pressure",
              "bar", 100, judge="up_pct", limit=20, multi=True),
        _item("hyd_press", "hyd", "液压压力", "Hidraulični pritisak", "Hydraulic pressure", "MPa", 100,
              judge="shift_pct", limit=15),
        _temp("bearing", "bearing", "轴承温度", "Temperatura ležaja", "Bearing temperature", "轴承 温", "ležaj temp", "bearing temp"),
        VIB, _item("level", "process", "料位", "Nivo materijala", "Material level", "%", 110),
        _state("metal", "金属探测", "Detekcija metala", "Metal detection"), OIL_RUN,
    ]),
    "flotation": _template("浮选机 / 搅拌槽", "Flotaciona ćelija / mešalica", "Flotation cell / agitator tank", [
        SPEED, DENSITY, CURRENT, POWER, MOTOR_BEARING,
        _temp("shaft", "bearing", "主轴轴承温度", "Temperatura ležaja glavnog vratila", "Main shaft bearing temperature",
              "主轴 轴承 温", "vratil ležaj temp", "shaft bearing temp"),
        GEAR_OIL, VIB, LEVEL,
        _item("air", "process", "充气量", "Protok vazduha", "Air flow", "m³/h", 100000),
        _item("froth", "process", "泡沫层厚度", "Debljina sloja pene", "Froth depth", "mm", 10000),
        _state("blower", "鼓风机运行", "Duvaljka radi", "Blower running"),
    ]),
}

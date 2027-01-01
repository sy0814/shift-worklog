"""磨矿工艺分析（虚构数据）。"""

from datetime import datetime
from types import SimpleNamespace

import pytest

from app.config import get_settings
from app.wincc import process

HOUR = 3600


def at(day, hour):
    return int(datetime(2026, 11, day, hour, tzinfo=get_settings().tz).timestamp())


def test_shift_follows_local_clock():
    assert process.shift_of(at(3, 6))[1] == "night"
    assert process.shift_of(at(3, 7))[1] == "day"
    assert process.shift_of(at(3, 15))[1] == "swing"
    day, shift = process.shift_of(at(3, 23))
    assert (day.day, shift) == (4, "night")  # 晚班归下班那天


def test_tonnage_reads_the_settled_value_and_rejects_yesterdays():
    t = at(3, 9)
    slots = {9: (1, 2)}
    data = SimpleNamespace(rows={1: {}, 2: {}})
    data.avg = lambda p, t: data.rows[p].get(t, (None,))[0]
    assert process.tonnage(data, slots, t) is None
    data.rows = {1: {t - HOUR: (500, 500, 500), t + 2 * HOUR: (658, 658, 658)},
                 2: {t - HOUR: (9000, 9000, 9000), t + 2 * HOUR: (9658, 9658, 9658)}}
    assert process.tonnage(data, slots, t) == 658
    data.rows[1][t + 2 * HOUR] = (600, 500, 658)  # 这一格里还在变
    assert process.tonnage(data, slots, t) is None
    data.rows[1][t + 2 * HOUR], data.rows[2][t + 2 * HOUR] = (500, 500, 500), (9000, 9000, 9000)
    assert process.tonnage(data, slots, t) is None  # MES 没写进来


def sample(**kw):
    return SimpleNamespace(**dict(dict(kind="lab", p80=None, f80=None, solids=None, ore="", balls_kg=None), **kw))


def test_shift_metrics_only_pair_power_with_tonnage():
    rows = [dict(t=at(3, h), run=True, ton=600.0 if h != 9 else None, power=9000.0, water=300.0) for h in range(7, 15)]
    got, = process.shifts(rows, [sample(sampled_at=at(3, 10), p80=150),
                                 sample(kind="balls", sampled_at=at(3, 8), balls_kg=2000)], 1800)
    assert got["ton"] == 4200 and got["ton_hours"] == 7 and got["run_hours"] == 8
    assert got["kwh_t"] == pytest.approx(15)  # 缺矿量那一小时的功率不算
    assert got["ratio"] == pytest.approx(0.5) and got["p80"] == 150 and got["balls_kg"] == 2000


def made(n, p80=None):
    """n 个完整的班：前一半给水多、处理量高。"""
    out = []
    for i in range(n):
        good = i % 2 == 0 and i < n - 3
        out.append(dict(run_hours=8, ton_hours=8, rate=700 if good else 600, kwh_t=13 if good else 15,
                        p80=p80(i) if p80 else None, f80=None, ore="", ratio=0.6 if good else 0.5,
                        speed=12, density=None, pressure=None, level=None))
    return out


def test_no_advice_without_particle_size():
    got = process.advise(made(40), dict(p80_max=150))
    assert got["reasons"] == ["no_p80"] and got["changes"] == []
    assert got["best"]["rate"] == 700 and got["current"]["rate"] == 600  # 对比仍然给看
    assert process.advise(made(5), {})["reasons"] == ["few_shifts"]


def test_advice_only_from_fine_enough_shifts():
    got = process.advise(made(40, lambda i: 140), dict(p80_max=150))
    assert got["reasons"] == [] and got["confidence"] == "medium"
    assert [c["key"] for c in got["changes"]] == ["ratio"] and got["changes"][0]["best"] == 0.6
    # 处理量高的班磨得太粗：不能照它调
    coarse = process.advise(made(60, lambda i: 200 if i % 2 == 0 else 140), dict(p80_max=150))
    assert coarse["changes"] == []


def test_circuit_samples_and_permissions(client, rollback_case, admin_h):
    body = dict(name="演示回路", goal="rate", p80_max=150)
    r = client.put("/api/wincc/process", json=body, headers=admin_h)
    assert r.status_code == 200, r.text
    cid = r.json()["id"]
    url = f"/api/wincc/process/{cid}/samples"
    item = dict(sampled_at=at(3, 9), p80=145.0)
    r = client.post(url, json=dict(items=[item, item], source="import"), headers=admin_h)
    assert r.json() == {"added": 1, "skipped": 1}
    assert client.post(url, json=dict(items=[dict(sampled_at=at(3, 10))]), headers=admin_h).status_code == 422
    sid = client.get(url, headers=admin_h).json()[0]["id"]
    assert client.delete(f"{url}/{sid}", headers=admin_h).status_code == 200
    assert client.get(url, headers=admin_h).json() == []
    got = client.get(f"/api/wincc/process/{cid}/analysis?days=7", headers=admin_h)
    assert got.status_code == 200 and got.json()["belt"] is None
    assert client.put("/api/wincc/process", json=body | dict(id=cid, rev=0), headers=admin_h).status_code == 409
    assert client.get("/api/wincc/process").status_code == 401

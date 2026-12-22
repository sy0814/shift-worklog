"""网络拓扑台账：权限、保存与冲突、历史版本、留痕、AI 查询（用户 2026-12-22）。数据是编的，真实台账不进仓库。"""

import copy
import json

import pytest
from sqlalchemy import delete, select

from app import assistant, permissions, topology
from app.db import SessionLocal
from app.models import AuditLog, TopologyLedger, TopologyVersion, User

from .test_assistant import _member_h, _set_perm

COLS = ("设备名", "类型", "区域", "柜号", "端口配置")
DEVICES = [
    ("甲区/1#柜/1#交换机", "交换机", "一车间-甲区", "1#柜", "01–08口"),
    ("甲区/1#柜/1#FT", "光纤收发器", "一车间-甲区", "1#柜", "光口、电口1、电口2"),
    ("甲区/1#柜/1#OFD", "ODF", "一车间-甲区", "1#柜", "01–12口"),
    ("甲区/1#柜/11#OFD", "ODF", "一车间-甲区", "1#柜", "01–12口"),
    ("乙区/网络柜/2#OFD", "ODF", "一车间-乙区", "网络柜", "01–12口"),
    ("乙区/网络柜/3#FT", "光纤收发器", "一车间-乙区", "网络柜", "光口、电口1、电口2"),
    ("乙区/网络柜/1#PLC", "PLC", "一车间-乙区", "网络柜", "X1P1"),
]
LINKS = [
    ("T-001", "甲区/1#柜/1#交换机", "03口", "甲区/1#柜/1#FT", "电口1", "网线", "已核实"),
    ("T-002", "甲区/1#柜/1#FT", "光口", "甲区/1#柜/1#OFD", "05口", "光跳线", "已核实"),
    ("T-003", "甲区/1#柜/1#OFD", "05口", "乙区/网络柜/2#OFD", "07口", "室外光缆", "待核实"),
    ("T-004", "乙区/网络柜/2#OFD", "07口", "乙区/网络柜/3#FT", "光口", "光跳线", "已核实"),
    ("T-005", "乙区/网络柜/3#FT", "电口1", "乙区/网络柜/1#PLC", "X1P1", "网线", "已核实"),
]


def _data():
    return {
        "nid": 100,
        "saveHistory": [{"x": 1}],
        "sheets": {
            "devices": {"cols": list(COLS), "rows": [dict(zip(COLS, d), _id=f"d{i}") for i, d in enumerate(DEVICES)]},
            "links": {"cols": [], "rows": [dict(zip(("线缆编号", "A端设备", "A端端口", "B端设备", "B端端口", "线缆类型", "状态"), x),
                                                _id=f"l{i}") for i, x in enumerate(LINKS)]},
            "checks": {"cols": [], "rows": [{"_id": "c1", "序号": 1, "位置": "甲区/1#柜", "现场核对结果": ""}]},
            "routes": {"cols": [], "rows": [{"_id": "r1", "起点": "甲区/1#柜/1#OFD", "终点": "乙区/网络柜/2#OFD", "光缆 / 芯数": "12芯"}]},
        },
    }


@pytest.fixture
def ledger(client, admin_h):
    with SessionLocal() as db:
        db.execute(delete(TopologyVersion))
        db.execute(delete(TopologyLedger))
        db.commit()
    r = client.put("/api/topology", headers=admin_h, json={"base_version": 0, "data": _data(), "template": "QUJD"})
    assert r.status_code == 200, r.text
    return client.get("/api/topology", headers=admin_h).json()


def test_view_all_edit_only_when_granted(client, admin_h, leader_h, ledger):
    mh = _member_h(client, admin_h)
    for h in (leader_h, mh):
        got = client.get("/api/topology", headers=h).json()
        assert got["version"] == 1 and got["can_edit"] is False and "saveHistory" not in got["data"]
        assert client.put("/api/topology", headers=h, json={"base_version": 1, "data": _data()}).status_code == 403
    assert client.get("/api/topology/template", headers=leader_h).json() == {"template": "QUJD"}
    _set_perm(client, admin_h, "leader", "topology.edit", "all")
    try:
        assert client.get("/api/topology", headers=leader_h).json()["can_edit"] is True
        assert client.put("/api/topology", headers=leader_h, json={"base_version": 1, "data": _data()}).status_code == 200
    finally:
        _set_perm(client, admin_h, "leader", "topology.edit", "none")
    _set_perm(client, admin_h, "leader", "topology.view", "none")
    try:
        for path in ("", "/template", "/versions", "/versions/1"):
            assert client.get("/api/topology" + path, headers=leader_h).status_code == 403
    finally:
        _set_perm(client, admin_h, "leader", "topology.view", "all")
    assert client.get("/api/topology").status_code == 401


def test_save_conflict_versions_and_audit(client, admin_h, ledger, monkeypatch):
    data = copy.deepcopy(ledger["data"])
    data["sheets"]["links"]["rows"][2]["状态"] = "已核实"
    data["sheets"]["devices"]["rows"].append({"_id": "d99", "设备名": "甲区/1#柜/5#HUB", "类型": "光纤收发器"})
    gone = data["sheets"]["checks"]["rows"].pop()
    body = {"base_version": 1, "data": data}
    assert client.put("/api/topology", headers=admin_h, json=body).json()["version"] == 2
    assert client.put("/api/topology", headers=admin_h, json=body).status_code == 409  # 别人已经存了新版
    assert client.get("/api/topology/template", headers=admin_h).json() == {"template": "QUJD"}  # 没传模板就不动
    with SessionLocal() as db:
        logs = [a for a in db.scalars(select(AuditLog).where(AuditLog.entity == "topology").order_by(AuditLog.id.desc()).limit(3))]
    got = {(a.action, a.entity_id, a.field, a.new_value if a.field else None) for a in logs}
    assert got == {("update", "T-003", "状态", "已核实"), ("create", "甲区/1#柜/5#HUB", None, None), ("delete", "待核对清单 1", None, None)}
    assert json.loads(next(a for a in logs if a.action == "delete").old_value)["_id"] == gone["_id"]
    vs = client.get("/api/topology/versions", headers=admin_h).json()
    assert [v["version"] for v in vs] == [2, 1] and vs[0]["saved_by"]
    assert vs[0]["summary"]["sheets"] == {"devices": {"added": 1}, "links": {"changed": 1}, "checks": {"removed": 1}}
    assert len(client.get("/api/topology/versions/1", headers=admin_h).json()["data"]["sheets"]["devices"]["rows"]) == 7
    assert client.get("/api/topology/versions/77", headers=admin_h).status_code == 404
    # 历史只留最近几个；改得很多只记一条汇总
    monkeypatch.setattr("app.routers.topology.KEEP", 2)
    monkeypatch.setattr("app.routers.topology.AUDIT_ROWS", 3)
    assert client.put("/api/topology", headers=admin_h, json={"base_version": 2, "data": _data()}).status_code == 200
    assert [v["version"] for v in client.get("/api/topology/versions", headers=admin_h).json()] == [3, 2]


def test_rejects_bad_data(client, admin_h, ledger):
    for bad in ({}, {"sheets": {}}, {"sheets": {k: {"rows": [1]} for k in topology.SHEETS}}, {"sheets": None}):
        assert client.put("/api/topology", headers=admin_h, json={"base_version": 1, "data": bad}).status_code == 422
    assert client.get("/api/topology", headers=admin_h).json()["version"] == 1


def test_ports_and_trace():
    assert topology.port_config("表中记录 01–03口(上)；光口1–2、X1P1（3个）") == ["01口(上)", "02口(上)", "03口(上)", "光口1", "光口2", "X1P1"]
    assert topology.port_atoms("01/02口(光)") == ["01口(光)", "02口(光)"] and topology.port_atoms("未记录") == []
    net = topology.Network(_data())
    path = net.trace("甲区/1#柜/1#交换机", "03口")
    assert [[s["cable"] for s in p] for p in path] == [["T-001", "T-002", "T-003", "T-004", "T-005"]]
    assert path[0][-1]["device"] == "乙区/网络柜/1#PLC"
    assert net.find_port(net.dev("甲区/1#柜/1#交换机"), "3") == "03口"
    assert [d["设备名"] for d in net.find_devices("甲区1#柜1#ODF")] == ["甲区/1#柜/1#OFD"]  # 不会对上 11#OFD
    assert len(net.find_devices("switch")) == 1
    assert not [x for x in net.links if net.problem(x)]
    bad = _data()
    bad["sheets"]["links"]["rows"].append({"_id": "z", "线缆编号": "T-001", "A端设备": "甲区/1#柜/1#交换机", "A端端口": "03口",
                                           "B端设备": "没有", "B端端口": "1"})
    assert [topology.Network(bad).problem(x) for x in bad["sheets"]["links"]["rows"]][::5] == ["A端端口重复", "B端设备不在清单"]


def test_ai_tools(client, admin_h, ledger):
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.role == "admin"))
        ctx = assistant.Ctx(db=db, user=user, who=permissions.who(db, user), dept=None, lang="sr")
        run = lambda name, **a: json.loads(assistant.run_tool(ctx, name, json.dumps(a)))  # noqa: E731
        r = run("search_network", keyword="甲区 乙区")
        assert [x["cable"] for x in r["links"]] == ["T-003"] and r["fibre_routes_total"] == 1
        r = run("network_device", device="甲区 1#柜 1#交换机", port="3")
        assert r["port"] == "03口" and r["traced_paths"][0][-1]["device"] == "乙区/网络柜/1#PLC"
        r = run("network_device", device="乙区/网络柜/2#OFD")
        assert r["ports_used"] == 1 and "07口" not in r["ports_free"] and len(r["ports_free"]) == 11
        assert len(run("network_device", device="OFD")["candidates"]) == 3
        assert run("search_network", keyword="不存在的")["areas"]
        r = run("network_overview")
        assert r["devices"] == 7 and r["links_to_verify_total"] == 1 and r["open_site_checks_total"] == 1
        assert ("topology", "甲区/1#柜/1#交换机") in ctx.sources
        ctx.who = permissions.Who(user=User(role="member"), perms={"topology.view": "none"}, worker_id=None, group=set())
        assert "permission" in run("network_overview")["note"]


def test_migration_defaults():
    for _, _, _, _, perms, _, _ in permissions.BUILTIN_ROLES:
        assert perms["topology.view"] == "all" and perms["topology.edit"] == "none"


def test_topology_is_not_factory_wide(client, admin_h):
    """拓扑权限和车间无关：不能让车间管理员管不了本车间的人；但能改拓扑的角色不能由车间管理员分配。"""
    perms = permissions.LEADER_PERMS | {"topology.edit": "all"}
    assert not permissions.factory_wide(perms)
    assert permissions.factory_wide(perms, {"topology.view"})
    assert permissions.factory_wide(perms | {"task.view": "all"})

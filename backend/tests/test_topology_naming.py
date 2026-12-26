"""线缆重新编号。约定的三组样例也给网页测试用。"""

import json
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app import assistant, topology, topology_edit, topology_naming as naming
from app.db import SessionLocal
from app.models import AuditLog
from .test_topology import _data, ledger

URL = "/api/topology/cable-numbers/preview"


def test_shared_cases():
    cases = json.loads((Path(__file__).parent / "data/cable_naming_cases.json").read_text(encoding="utf8"))
    for t, key in cases["kinds"]:
        assert naming.kind(t) == key
    for area, word in cases["words"]:
        assert naming.default_word(area) == word
    for c in cases["next"]:
        assert topology_edit.next_cable(topology.Network(c["data"]), c["a"], c["b"], c["type"]) == c["want"]


def draft():
    data = _data()
    data["options"] = {"区域": ["新区", "浮选"]}
    for d in topology.rows(data, "devices"):
        d["区域"] = "磨矿" if d["区域"].endswith("甲区") else "浮选"
    return data


def test_preview_order_history_and_checks():
    d = draft()
    rows = topology.rows(d, "links")
    rows.clear()
    for i, old in enumerate(["Z-10", "z-2", "Z-2", "", "GRINDING-ETH-004"]):
        rows.append({"_id": str(i), "A端设备": "甲区/1#柜/1#FT", "线缆编号": old, "线缆类型": "网线"})
    rows[0]["原编号"] = "A\na\nZ-10"
    rows.extend([{"_id": "empty", "原编号": "grinding-eth-098"},
                 {"_id": "skip", "A端设备": "?", "线缆编号": "X"},
                 {"_id": "fallback", "B端设备": rows[0]["A端设备"], "线缆类型": "光纤"}])
    checks = topology.rows(d, "checks")
    checks[:] = [{"_id": f"c{i}", "线缆编号": n} for i, n in enumerate([" z-10 ", "Z-2", "Z-10 / Z-2", ""])]
    before = deepcopy(d)
    p = naming.preview(d, None)
    assert d == before and p["can_apply"]
    assert list(p["naming"]["areas"]) == ["新区", "浮选", "磨矿"]
    assert p["naming"]["areas"]["新区"] == ""
    assert [r["new"] for r in p["links"]] == ["Grinding-ETH-" + n for n in ("101", "099", "100", "102")] + [
        "GRINDING-ETH-004", "", "X", "Grinding-MISC-001"]
    assert p["links"][0]["previous"] == "A\nZ-10"
    assert p["links"][5]["warnings"] == [] and "missing_area" in p["links"][6]["warnings"]
    assert {"unknown_type", "area_fallback"} <= set(p["links"][7]["warnings"])
    assert p["checks"] == [{"id": "c0", "old": "z-10", "new": "Grinding-ETH-101"}]
    assert [i["code"] for i in p["issues"] if i["sheet"] == "checks"] == ["ambiguous_check", "unmatched_check"]
    assert p["summary"] == dict(total=8, changed=5, unchanged=1, skipped=2, blocked=0, checks_changed=1,
                                groups=[dict(prefix="Grinding-ETH", count=5), dict(prefix="Grinding-MISC", count=1)])
    for r, x in zip(rows, p["links"]):
        r.update(线缆编号=x["new"], 原编号=x["previous"])
    d["cableNaming"] = p["naming"]
    checks[0]["线缆编号"] = p["checks"][0]["new"]
    again = naming.preview(d, None)
    assert again["summary"]["changed"] == 0 and not again["checks"]
    rows[0]["线缆类型"] = "室外光缆"
    assert naming.preview(d, None)["links"][0]["previous"] == "A\nZ-10\nGrinding-ETH-101"


def test_errors_and_custom_rules():
    d = draft()
    p = naming.preview(d, None)
    assert p["links"][2]["new"] == "Grinding-FOUT-001"
    rule = p["naming"]
    rule["areas"].update(磨矿="", 浮选="x-y")
    rule["kinds"].update(other="FPAT", outdoor="invalid")
    assert naming.preview(d, None)["links"][2]["new"] == "Grinding-FOUT-001"
    p = naming.preview(d, rule)
    assert not p["can_apply"] and all(r["status"] == "blocked" and not r["new"] for r in p["links"])
    assert {(i["code"], i["value"]) for i in p["issues"]} == {
        ("missing_area_word", "磨矿"), ("invalid_word", "浮选"), ("invalid_kind_code", "outdoor"),
        ("duplicate_kind_code", "patch"), ("duplicate_kind_code", "other")}
    d["cableNaming"] = dict(areas={"磨矿": "Mill"}, kinds=naming.KINDS | {"outdoor": "OF"})
    assert naming.preview(d, None)["links"][2]["new"] == "Mill-OF-001"


def test_preview_api(client, admin_h, leader_h, ledger):
    d = draft()
    body = {"data": d, "naming": None}
    assert client.post(URL, headers=leader_h, json=body).status_code == 403
    assert client.post(URL, headers=admin_h, json=body).json()["summary"]["changed"] == 5
    assert client.get("/api/topology", headers=admin_h).json() == ledger
    for bad in (None, {}, d | {"cableNaming": {"areas": []}}):
        assert client.post(URL, headers=admin_h, json={"data": bad}).json()["detail"] == "bad topology data"
    for i in ("", None, "l1"):
        topology.rows(d, "links")[0]["_id"] = i
        assert client.post(URL, headers=admin_h, json=body).status_code == 422
    data = draft() | {"cableNaming": {"areas": {}, "kinds": {}}}
    assert client.put("/api/topology", headers=admin_h, json={"base_version": 1, "data": data}).status_code == 422


def test_ai_history(monkeypatch):
    d = draft()
    first, second = topology.rows(d, "links")[:2]
    first["原编号"] = "MK-001\nMK-010"
    net = topology.Network(d)
    monkeypatch.setattr(assistant, "_network", lambda _: net)
    ctx = SimpleNamespace(sources={})
    got = assistant.tool_search_network(ctx, "mk-001")
    assert got["links_total"] == 1
    name = first["A端设备"]
    device = assistant.tool_network_device(ctx, name)
    port = assistant.tool_network_device(ctx, name, first["A端端口"])
    for x in (got["links"][0], device["links"][0], port["links"][0], port["traced_paths"][0][0]):
        assert x["previous_cables"] == ["MK-001", "MK-010"]
    assert "previous_cables" not in port["traced_paths"][0][1]
    assert topology_edit._row(d, "link", "mk-010") is first
    second["原编号"] = "mk-010\nT-001"
    assert topology_edit._row(d, "link", "T-001") is first
    with pytest.raises(topology_edit.Bad, match="several"):
        topology_edit._row(d, "link", "mk-010")


def test_audit_count(client, admin_h, ledger):
    d = ledger["data"]
    rows = topology.rows(d, "links")
    rows[:] = [{"_id": f"x{i}", "线缆编号": str(i)} for i in range(151)]
    assert client.put("/api/topology", headers=admin_h, json={"base_version": 1, "data": d}).status_code == 200
    for i, row in enumerate(rows):
        row.update(线缆编号=f"Mill-PC-{i+1:03}", 原编号=str(i))
    assert client.put("/api/topology", headers=admin_h, json={"base_version": 2, "data": d}).status_code == 200
    with SessionLocal() as db:
        log = db.scalar(select(AuditLog).where(AuditLog.entity == "topology", AuditLog.action == "import")
                        .order_by(AuditLog.id.desc()))
        assert json.loads(log.new_value)["links"]["cable_renumbered"] == 151

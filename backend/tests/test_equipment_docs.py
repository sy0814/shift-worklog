"""设备资料抽屉的关键词搜索。"""
from app import knowledge
from app.db import SessionLocal
from app.models import EquipmentDoc

from .test_assistant import equip, _member_h


def test_search_text_and_names(client, admin_h, equip):
    root = f"/api/equipment/{equip['id']}/docs"
    words = " ".join(f"M{n}" for n in range(12))
    text = "x" * 1498 + "LeŽaj\n变 频\n器 " + "y" * 600 + " 20%_ Đak " + words
    doc = client.post(root, headers=admin_h, files={"file": ("motor.txt", text.encode())}).json()
    image = client.post(root, headers=admin_h, files={"file": ("pump.png", b"image")}).json()
    with SessionLocal() as db:
        d = db.get(EquipmentDoc, image["id"])
        d.title_zh, d.title_en, d.title_sr = "原图", "Drawing", "Šema"
        db.commit()
    member = _member_h(client, admin_h)

    def search(q, **params):
        r = client.get(root + "/search", headers=member, params={"q": q, **params})
        assert r.status_code == 200
        return r.json()

    result = search("lezaj 变频器 20%_ dak")
    item, = result["items"]
    assert not result["truncated"] and not item["name_match"]
    assert item["doc_id"] == doc["id"] and item["total_pages_matched"] == 1
    hit, = item["hits"]
    assert hit["page"] is None and len(hit["snippet"]) <= 200
    assert all(s in hit["snippet"] for s in ("LeŽaj 变频器", "20%_", "Đak"))
    assert search("频")["items"] and not search("20__")["items"] and not search("20%ak")["items"]
    assert not search("motor 变频器")["items"]  # 名称和正文不能凑词
    assert search("原图 drawing sema pump") == {"items": [
        {"doc_id": image["id"], "name_match": True, "total_pages_matched": 0, "hits": []}], "truncated": False, "pending": False}
    assert not search("pump", doc_id=doc["id"])["items"]
    assert search(words)["items"] and not search(words + " missing")["items"]
    assert search("  " + "x" * 100 + "  ")["items"]
    for q in ("  ", "x" * 101):
        assert client.get(root + "/search", headers=member, params={"q": q}).status_code == 422
    assert client.get(root + "/search?q=pump").status_code == 401
    other = client.post("/api/equipment", headers=admin_h, json={
        "code": "other-" + str(equip["id"]), "name": {"en": "Other"}, "lang": "en"}).json()
    path = f"/api/equipment/{other['id']}/docs/search"
    assert not client.get(path, headers=member, params={"q": "pump"}).json()["items"]
    params = {"q": "pump", "doc_id": image["id"]}
    assert client.get(path, headers=member, params=params).status_code == 404
    client.delete(f"/api/equipment/docs/{image['id']}", headers=admin_h)
    assert not search("pump")["items"]
    assert client.get(root + "/search", headers=member, params=params).status_code == 404


def test_search_fold_and_offsets(client, admin_h, equip):
    root = f"/api/equipment/{equip['id']}/docs"
    # 前面的连字展开，后面的组合符号消失。折叠前后总长度相同，命中位置仍然会变。
    text = "ﬃ" * 100 + " Lez\u030caj ＱＦ１ Đak " + "x\u030c" * 200 + " fin"
    client.post(root, headers=admin_h, files={"file": ("ＱＦ１-Ležaj.txt", text.encode())})
    for q in ("lezaj qf1", "LEZ\u030cAJ ＱＦ１"):
        item, = client.get(root + "/search", headers=admin_h, params={"q": q}).json()["items"]
        assert item["name_match"] and "Ležaj ＱＦ１" in item["hits"][0]["snippet"]
    item, = client.get(root + "/search", headers=admin_h, params={"q": "qf1 dak ﬁn"}).json()["items"]
    snippet = item["hits"][0]["snippet"]
    assert "ＱＦ１ Đak" in snippet and "fin" in snippet and len(snippet) <= 200
    assert not client.get(root + "/search", headers=admin_h, params={"q": "\u030c"}).json()["items"]


def test_search_pages_and_limits(client, admin_h, equip):
    root = f"/api/equipment/{equip['id']}/docs"
    doc = client.post(root, headers=admin_h, files={"file": ("table.pdf", b"fake")}).json()
    with SessionLocal() as db:
        row = db.get(EquipmentDoc, doc["id"])
        knowledge._add_chunks(db, row, [(1, "Alpha"), (2, "Beta")] +
                              [(n, "Alpha" if k == 0 else "Beta") for n in range(3, 504) for k in range(2)])
        db.commit()
    for params, limit in [({}, 5), ({"doc_id": doc["id"]}, 500)]:
        result = client.get(root + "/search", headers=admin_h, params={"q": "alpha beta", **params}).json()
        item, = result["items"]
        assert item["total_pages_matched"] == 501 and result["truncated"]
        assert [h["page"] for h in item["hits"]] == list(range(3, 3 + limit))
    with SessionLocal() as db:
        for i in range(51):
            db.add(EquipmentDoc(equipment_id=equip["id"], title=f"Sheet {i}", filename="a.png", path="a",
                                size=1, content_type="image/png", created_by=row.created_by))
        db.commit()
    result = client.get(root + "/search?q=sheet", headers=admin_h).json()
    assert result["truncated"] and len(result["items"]) == 50


def test_search_languages(client, admin_h, equip):
    root = f"/api/equipment/{equip['id']}/docs"
    doc = client.post(root, headers=admin_h, files={"file": ("table.pdf", b"fake")}).json()
    with SessionLocal() as db:
        for lang, pages in [(None, [4, 2]), ("sr", [4, 3, 2, 1]), ("en", [1, 2, 3, 4])]:
            for seq, page in enumerate(pages):
                db.add(knowledge.EquipmentDocChunk(doc_id=doc["id"], lang=lang, page=page, seq=seq,
                                                   text="Relay " + (lang or "source")))
        db.commit()

    def hits(expected, **params):
        result = client.get(root + "/search", headers=admin_h, params={"q": "relay", **params}).json()
        item, = result["items"]
        assert item["total_pages_matched"] == len(expected)
        limit = 500 if "doc_id" in params else 5
        assert result["truncated"] == (len(expected) > limit)
        assert [(h["lang"], h["page"]) for h in item["hits"]] == expected[:limit]

    original = [(None, 2), (None, 4)]
    all_hits = original + [("en", 1), ("en", 3), ("sr", 1), ("sr", 3)]
    hits(all_hits)
    hits(all_hits, doc_id=doc["id"])
    hits(original, lang="original")
    for lang in ("en", "sr"):
        hits([(lang, n) for n in range(1, 5)], lang=lang)
    assert not client.get(root + "/search?q=source+sr", headers=admin_h).json()["items"]
    assert client.get(root + "/search?q=relay&lang=zh", headers=admin_h).status_code == 422

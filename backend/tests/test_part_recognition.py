"""照片和所有接口响应均为虚构；只在内存里的 MockTransport 上调用模型。"""

import base64
import io
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import httpx
import pytest
from PIL import Image, ImageDraw, ImageFilter
from sqlalchemy import select

from app import analysis, llm_config, part_vision, translation_service, translator
from app.config import get_settings
from app.db import SessionLocal, engine
from app.models import AuditLog, EquipmentPart, SparePart, Worker
from app.routers import part_recognition as route

from .test_equipment_parts import part
from .test_equipment_stats import eq
from .test_spare_issues import user_headers
from .test_spares import api_part, spare_workshop  # noqa: F401

URL = "/api/part-recognition"
SPARE = {"kind": "spare", "lang": "zh"}
MOTOR = dict(name="电机", model="AX4-132M-4", manufacturer="ExampleWorks", order_number="77-1203-B",
             technical_parameters="24 V\n1.5 kW")
PRIVATE = "TEST-PRIVATE-IMAGE"
KEY = "fictional-api-key"


def photo(blur=0, size=(1400, 1000), blank=False, *, noise=0, background=None):
    im = Image.new("RGB", size, "white")
    if background == "grid":
        draw = ImageDraw.Draw(im)
        for x in range(0, size[0], 6):
            draw.line((x, 0, x, size[1]), fill="#333333", width=2)
        for y in range(0, size[1], 6):
            draw.line((0, y, size[0], y), fill="#444444", width=2)
    elif background == "rough":
        im = Image.blend(Image.new("L", size, 150), Image.effect_noise(size, 80), 0.25).convert("RGB")
    if background:
        ImageDraw.Draw(im).rectangle((10, 10, 340, 180), fill="white")
    if not blank:
        ImageDraw.Draw(im).multiline_text((35, 40), "AX4-132M-4\n77-1203-B\nNX-D32",
                                          fill="#080840", font_size=30)
    if blur:
        im = im.filter(ImageFilter.GaussianBlur(blur))
    if noise:
        im = Image.blend(im, Image.effect_noise(size, 80).convert("RGB"), noise)
    exif = Image.Exif()
    exif[274] = 6
    exif[270] = PRIVATE
    exif[34853] = {1: "N", 2: (1, 2, 3)}
    out = io.BytesIO()
    im.save(out, "JPEG", quality=88, exif=exif, icc_profile=PRIVATE.encode(), comment=PRIVATE.encode())
    return out.getvalue()


def files(image=None):
    return {"file": ("fake-original-file.jpg", photo() if image is None else image, "image/jpeg")}


def answer(*items):
    return {"readable": True, "parts": list(items)}


def logs():
    with SessionLocal() as db:
        return db.scalars(select(AuditLog).where(AuditLog.action == "ai_recognize").order_by(AuditLog.id)).all()


class Model:
    def __init__(self):
        self.requests = []
        self.answers = []
        self.cfg = llm_config.LLMConfig("deepseek", "https://synthetic.invalid/v1", KEY, "demo-fast", "demo-pro",
                                        features={"part_photo": {"model": "demo-vision", "thinking": False}})
        self.hook = None

    def __call__(self, req):
        self.requests.append(req)
        if self.hook:
            self.hook()
        value = self.answers.pop(0) if self.answers else answer(MOTOR)
        if isinstance(value, int):
            return httpx.Response(value, text=f"{KEY} {PRIVATE} upstream error " + req.content.decode())
        if isinstance(value, Exception):
            raise value
        content = json.dumps(value) if isinstance(value, dict) else value
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})


@pytest.fixture
def model(monkeypatch):
    fake = Model()
    monkeypatch.setattr(translation_service, "client_factory", lambda: httpx.Client(transport=httpx.MockTransport(fake)))
    monkeypatch.setattr(translator, "is_configured", lambda: False)
    monkeypatch.setattr(llm_config, "current", lambda: fake.cfg)
    monkeypatch.setattr(analysis.time, "sleep", lambda _: None)
    return fake


def test_clear_private_and_read_only(client, admin_h, model, spare_workshop):  # noqa: F811
    w = spare_workshop
    eid = w["equipment"]["id"]
    path = f"/api/equipment/{eid}/parts"
    existing = part(client, w["h"], eid, {"zh": "原有样件"})
    with SessionLocal.begin() as db:
        db.add(Worker(name="演示甲乙"))
    before = client.get(path, headers=w["h"]).json()
    count = len(logs())
    directory = Path(get_settings().upload_dir)
    previous = set(directory.rglob("*"))
    photo_data = photo(size=(4000, 2800))
    assert PRIVATE.encode() in photo_data
    params = "24 V\n1.5 kW\nS/N: 758353\nSerial No. Q123\n序列号：Q455\n资产编号: R12\n" \
             "SN888887\nS/NABC123\n编号: SERIAL-DEMO\nX78912345\n演示甲乙\n+381 64 123 4567\n" \
             "10.20.30.40\na@b.example\nNAME_X01\n"
    model.answers = [answer(MOTOR | {"technical_parameters": params})] * 2
    checked_out = []
    model.hook = lambda: checked_out.append(engine.pool.checkedout())
    r = client.post(URL, headers=w["h"], data={"kind": "part", "lang": "zh", "equipment_id": eid},
                    files=files(photo_data))
    assert r.status_code == 200, r.text
    assert r.json() == {"status": "ok", "unread": 0, "parts": [MOTOR | {"unclear": []}]}
    assert checked_out == [0, 0]
    assert len(model.requests) == 2
    outputs = []
    for req in model.requests:
        assert req.extensions["timeout"]["read"] <= 60
        body = json.loads(req.content)
        assert body["model"] == "demo-vision"
        assert len(body["messages"]) == 2
        content = body["messages"][1]["content"]
        assert [x["type"] for x in content] == ["text", "image_url"]
        for secret in (PRIVATE, "fake-original-file", w["equipment"]["code"], "球磨机", "演示甲乙",
                       "备件测试", "原有样件", "AX4-132M-4", "equipment_id", "department_id"):
            assert secret not in req.content.decode()
        prefix, encoded = content[1]["image_url"]["url"].split(",", 1)
        assert prefix == "data:image/jpeg;base64"
        raw = base64.b64decode(encoded, validate=True)
        outputs.append(raw)
        with Image.open(io.BytesIO(raw)) as img:
            assert img.format == "JPEG" and img.size == (1120, 1600) and not img.getexif()
            assert not set(img.info).intersection(("icc_profile", "comment", "exif"))
        assert PRIVATE.encode() not in raw
    assert outputs[0] != outputs[1]
    assert client.get(path, headers=w["h"]).json() == before
    assert before[0]["id"] == existing["id"] and previous == set(directory.rglob("*"))
    rows = logs()[count:]
    assert len(rows) == 1 and rows[0].entity == "equipment_part" and rows[0].entity_id == ""
    assert rows[0].extra == {"source": "file", "status": "ok", "count": 1, "requests": 2}
    assert rows[0].old_value is rows[0].new_value is None


def test_sources_and_scope(client, admin_h, leader_h, model, spare_workshop):  # noqa: F811
    w = spare_workshop
    eid = w["equipment"]["id"]
    pid = part(client, w["h"], eid, {"zh": "零件一"})["id"]
    sid = api_part(client, w)["id"]
    info = {"kind": "part", "lang": "zh", "equipment_id": eid}
    viewer = user_headers(client, w, admin_h)
    manager = user_headers(client, w, admin_h, manage=True)
    shot = files()
    assert client.post(URL, data=info, files=shot).status_code == 401
    for h, data in ((leader_h, info), (leader_h, SPARE), (viewer, info), (viewer, SPARE)):
        assert client.post(URL, headers=h, data=data, files=shot).status_code == 403
    other = eq(client, admin_h, "TEST-OTHER", "样机丙")
    assert client.post(URL, headers=admin_h, data=info | {"saved_id": pid, "equipment_id": other}).status_code == 404
    assert client.post(URL, headers=admin_h, data=SPARE | {"saved_id": sid}).status_code == 404
    for data in (info | {"saved_id": pid}, SPARE | {"saved_id": sid}):
        r = client.post(URL, headers=w["h"], data=data)
        assert r.status_code == 400 and r.json()["detail"] == "no photo"
    assert not model.requests
    base = f"/api/equipment/{eid}/parts/{pid}"
    assert client.post(base + "/photo", files=shot, headers=w["h"]).is_success
    assert client.post(f"/api/spares/{sid}/photo", files=shot, headers=w["h"]).is_success
    model.cfg.base_url = "http://127.0.0.1:1234/v1"
    for data, h, key, entity in ((info, w["h"], pid, "equipment_part"), (SPARE, manager, sid, "spare_part")):
        model.answers = [answer(MOTOR | {"manufacturer": "t3_leader1"})] * 2
        r = client.post(URL, headers=h, data=data | {"saved_id": key})
        assert r.status_code == 200 and r.json()["parts"][0]["manufacturer"] is None, r.text
        row = logs()[-1]
        assert (row.entity, row.entity_id, row.extra["source"]) == (entity, str(key), "saved")
    with SessionLocal() as db:
        assert not db.get(EquipmentPart, pid).model
        assert db.get(SparePart, sid).model != MOTOR["model"]


def test_validation_and_config(client, admin_h, model):
    def send(data, shot=None):
        return client.post(URL, headers=admin_h, data=data, files=shot)

    assert send(SPARE).status_code == 400
    assert send(SPARE | {"saved_id": 1}, files()).status_code == 400
    assert send(SPARE, list(files().items()) * 2).status_code == 400
    assert send({"kind": "part", "lang": "en"}, files()).json()["detail"] == "equipment id required"
    for invalid in ({"lang": "de"}, {"kind": "other"}, {}, {"kind": "part"}, {"lang": "zh"}):
        assert send(invalid, files()).status_code == 422
    assert send(SPARE, files(b"bad")).status_code == 400
    assert send(SPARE, files(b"x" * (20 * 1024 * 1024 + 1))).status_code == 413
    model.cfg.api_key = ""
    assert send(SPARE, files()).status_code == 503
    assert not model.requests


def test_borrowed_picture_not_sent(client, spare_workshop, model):  # noqa: F811
    w = spare_workshop
    eid = w["equipment"]["id"]
    pid = part(client, w["h"], eid, {"zh": "样件甲"})["id"]
    sid = api_part(client, w, model="TEST-123", technical_parameters="10 kW")["id"]
    path = f"/api/equipment/{eid}/parts/{pid}"
    assert client.patch(path, headers=w["h"], json={"model": "TEST-123", "technical_parameters": "90 kW"}).is_success
    spare = f"/api/spares/{sid}"
    assert client.post(spare + "/photo", files=files(), headers=w["h"]).is_success
    assert client.get(path.rsplit("/", 1)[0], headers=w["h"]).json()[0]["photo_from_spare"]
    data = dict(kind="part", equipment_id=eid, saved_id=pid, lang="en")
    assert client.post(URL, data=data, headers=w["h"]).json()["detail"] == "no photo"
    assert client.post(path + "/photo", files=files(), headers=w["h"]).is_success
    assert client.delete(spare + "/photo", headers=w["h"]).is_success
    assert client.get(spare, headers=w["h"]).json()["photo_from_part"]
    assert client.post(URL, data=SPARE | {"saved_id": sid}, headers=w["h"]).json()["detail"] == "no photo"
    assert not model.requests


def test_local_blur_and_minimum_size(client, admin_h, model):
    before = len(logs())
    for image in (photo(blank=True), photo(5), photo(14), photo(size=(900, 199))):
        r = client.post(URL, headers=admin_h, data=SPARE, files=files(image))
        assert r.json() == {"status": "blurry", "parts": [], "unread": 0}
    assert not model.requests and len(logs()) == before
    r = client.post(URL, headers=admin_h, data=SPARE, files=files(photo(size=(900, 200))))
    assert r.json()["status"] == "ok"


@pytest.mark.parametrize("blur, noise", [(3, 0.15), (3, 0.3), (2, 0.15), (2, 0.3)])
def test_noise_cannot_make_blurred_plate_readable(client, admin_h, model, blur, noise):
    before = len(logs())
    image = photo(blur, noise=noise)
    r = client.post(URL, headers=admin_h, data=SPARE, files=files(image))
    assert r.json() == {"status": "blurry", "parts": [], "unread": 0}
    assert not model.requests and len(logs()) == before


@pytest.mark.parametrize("options", [
    {"noise": 0.15}, {"noise": 0.3, "blur": 1}, {"background": "grid"}, {"background": "rough"},
])
def test_clear_plate_with_noise_or_texture(client, admin_h, model, options):
    r = client.post(URL, headers=admin_h, data=SPARE, files=files(photo(**options)))
    assert r.json()["status"] == "ok" and len(model.requests) == 2


def test_two_pass_match_and_uncertainty(client, admin_h, model):
    other = dict(name="电机", model="NX-D32", manufacturer="ExampleWorks", order_number="P1.08",
                 technical_parameters="24 V\n3 mA\n2 kW")
    bad = dict(name="开关", model="O1", manufacturer="One", order_number="AB")
    model.answers = [
        answer(MOTOR, other, bad),
        answer(bad | {"model": "01", "manufacturer": "Two", "order_number": "A8"},
               other | {"model": "ｎｘ-Ｄ３２", "order_number": "P1-08", "manufacturer": "Different",
                        "technical_parameters": "2 kW\n24V\n3 MA"},
               MOTOR | {"model": "AXA 132M-4", "order_number": "77-1203-8", "manufacturer": "example WORKS",
                        "technical_parameters": "230 V\n1.5 kW"}),
    ]
    r = client.post(URL, headers=admin_h, data=SPARE, files=files())
    assert r.json() == {"status": "ok", "unread": 1, "parts": [
        MOTOR | {"model": None, "order_number": None, "technical_parameters": "1.5 kW",
                 "unclear": ["model", "order_number", "technical_parameters"]},
        other | {"order_number": None, "manufacturer": None, "technical_parameters": "24 V\n2 kW",
                 "unclear": ["manufacturer", "order_number", "technical_parameters"]},
    ]}


def test_strict_identifiers_and_limits(client, admin_h, model):
    pairs = [("O", "0"), ("I", "1"), ("B", "8"), ("A-B", "AB"), ("D.32", "D-32"), ("X²", "X2")]
    assert all(part_vision._key(a) != part_vision._key(b) for a, b in pairs)
    assert part_vision._key(" Ａ 1-０２ ") == part_vision._key("a1-02")
    one = MOTOR | {"name": "Мотор", "model": 1234, "order_number": "待确认", "technical_parameters": [False, "-"]}
    model.answers = [answer(5, {"name": ["bad"]}, one, {"name": "未知"})] * 2
    r = client.post(URL, headers=admin_h, data=SPARE | {"lang": "sr"}, files=files())
    assert r.json()["parts"] == [one | dict(name="Motor", model=None, order_number=None, technical_parameters="",
                                            unclear=[])]
    assert r.json()["unread"] == 0  # 无效行不算没看清的部件
    model.answers = [answer(*(MOTOR | dict(name="x" * 250, model=f"m{i}") for i in range(14)))] * 2
    r = client.post(URL, headers=admin_h, data=SPARE, files=files())
    assert len(r.json()["parts"]) == 12
    assert all(len(p["name"]) == 200 for p in r.json()["parts"])


@pytest.mark.parametrize("reply, status", [({"readable": False, "parts": []}, "blurry"), (answer(), "none")])
def test_model_empty(client, admin_h, model, reply, status):
    model.answers = [reply, reply]
    assert client.post(URL, headers=admin_h, data=SPARE, files=files()).json() == {
        "status": status, "parts": [], "unread": 0}
    assert logs()[-1].extra == {"source": "file", "status": status, "count": 0, "requests": 2}


@pytest.mark.parametrize("failure,code,requests", [
    (400, 422, 1), (429, 502, 2), (500, 502, 2), (401, 502, 1), ("bad JSON", 502, 2),
    ({"readable": "no"}, 502, 2), (httpx.ReadTimeout(PRIVATE + KEY), 502, 2),
])
def test_safe_errors_and_audit(client, admin_h, model, caplog, failure, code, requests):
    before = len(logs())
    model.answers = [failure, failure]
    r = client.post(URL, data=SPARE, files=files(), headers=admin_h)
    assert r.status_code == code and len(model.requests) == requests
    assert r.json()["detail"] == ("AI model cannot read images" if code == 422 else "part recognition failed")
    entries = logs()[before:]
    assert len(entries) == 1 and entries[0].extra == {
        "source": "file", "status": "failed", "count": 0, "requests": requests}
    for secret in (PRIVATE, KEY, "upstream error", "data:image", "AX4"):
        assert secret not in r.text + caplog.text + str(entries[0].extra)


def test_retry_counts_once(client, admin_h, model):
    model.answers = [answer(MOTOR), 500, answer(MOTOR)]
    before = len(logs())
    r = client.post(URL, data=SPARE, files=files(), headers=admin_h)
    assert r.json()["status"] == "ok"
    assert len(logs()) == before + 1 and logs()[-1].extra["requests"] == 3
    model.answers = [500, answer(MOTOR), 429]
    assert client.post(URL, data=SPARE, files=files(), headers=admin_h).status_code == 502
    assert len(logs()) == before + 2 and logs()[-1].extra["requests"] == 3


def test_busy(client, admin_h, model, monkeypatch):
    before = len(logs())
    waits = []
    monkeypatch.setattr(route.SLOTS, "acquire", lambda timeout: waits.append(timeout) or False)
    r = client.post(URL, data=SPARE, files=files(), headers=admin_h)
    assert r.status_code == 429 and r.json()["detail"] == "part recognition busy"
    assert waits == [20] and waits[0] + 3 * part_vision.MODEL_TIMEOUT + 3 < 150
    assert not model.requests and len(logs()) == before


def test_concurrent_last_photo(client, admin_h, model, monkeypatch):
    assert route.PER_HOUR == 200
    # 留给当前管理员一张额度。在第一个请求还没记最终留痕时，再来一张。
    uid = client.get("/api/auth/me", headers=admin_h).json()["id"]
    monkeypatch.setattr(route, "PER_HOUR", 1 + sum(row.user_id == uid for row in logs()))
    entered, release = Event(), Event()

    def hold():
        entered.set()
        assert release.wait(10)

    def send():
        return client.post(URL, data=SPARE, files=files(), headers=admin_h)

    model.hook = hold
    with ThreadPoolExecutor(1) as pool:
        first = pool.submit(send)
        try:
            assert entered.wait(5)
            assert send().status_code == 429
        finally:
            release.set()
        assert first.result().json()["status"] == "ok"
    assert send().status_code == 429 and len(model.requests) == 2


def test_hourly_limit_by_user_including_failures(client, admin_h, leader_h, model, monkeypatch):
    from datetime import timedelta
    from app import audit
    from app.models import utcnow

    eid = eq(client, leader_h, "LIMIT-A", "测试水泵")
    uid = client.get("/api/auth/me", headers=leader_h).json()["id"]
    with SessionLocal.begin() as db:
        for _ in range(199):
            audit.log(db, action="ai_recognize", entity="equipment_part", entity_id="", user_id=uid)
    data = {"kind": "part", "equipment_id": eid, "lang": "en"}
    model.answers = [400]
    assert client.post(URL, data=data, files=files(), headers=leader_h).status_code == 422
    assert client.post(URL, data=data, files=files(), headers=leader_h).status_code == 429
    assert client.post(URL, data=data, files=files(), headers=admin_h).is_success
    monkeypatch.setattr(route, "utcnow", lambda: utcnow() + timedelta(minutes=61))
    assert client.post(URL, data=data, files=files(), headers=leader_h).is_success
    assert len(model.requests) == 5


@pytest.mark.parametrize("reverse", [False, True])
def test_parameters_ignore_line_wrapping(client, admin_h, model, reverse):
    separate = "7.5 kW\n400 V\n15.2 A"
    combined = "7.5kW ４００ Ｖ 15.2 A"
    model.answers = [answer(MOTOR | {"technical_parameters": value, "order_number": None})
                     for value in (separate, combined)]
    if reverse:
        model.answers.reverse()
    r = client.post(URL, headers=admin_h, data=SPARE, files=files())
    assert r.json() == {"status": "ok", "unread": 0, "parts": [
        MOTOR | {"technical_parameters": separate, "order_number": None, "unclear": []}]}


@pytest.mark.parametrize("wrong, other", [
    ("5 kW", "7.5 kW"), ("5 kW", "15 kW"), ("7.5 kW", "-7.5 kW"), ("5 kW", "7,5 kW"),
    ("15.2 A", "15.2 mA"), ("15.2 mA", "15.2 MA"), ("15.2 A", "15.2 Ah"),
    ("15.2 A", "15.2 A/h"), ("15.2 A", "15.2 A / h"), ("7.5 kW", "7.5 kWh"),
    ("5 m", "5 m3/h"), ("5 m", "5 m^2"), ("5 m", "5 m²"), ("5 min", "5 min⁻¹"),
    ("7.5 kW 400 V", "7.5 kW 60 Hz 400 V"),
])
def test_no_partial_number_unit_or_discontinuous_match(wrong, other):
    from app.outbound import Redactor
    hide = Redactor([], [])
    a = part_vision._lines(f"{wrong}\n24 V", hide)
    b = part_vision._lines(f"{other} 24V", hide)
    assert part_vision._common_lines(a, b) == (["24 V"], True)
    assert part_vision._common_lines(b, a) == (["24 V"], True)


def test_unclear_only_when_something_was_read(client, admin_h, model):
    a = MOTOR | dict(order_number=None, technical_parameters="S/N: 732157", manufacturer="t3_leader1",
                     unclear=["order_number", "technical_parameters", "manufacturer"])
    b = MOTOR | dict(order_number=None, technical_parameters=None, manufacturer=None)
    model.answers = [answer(a), answer(b)]
    r = client.post(URL, headers=admin_h, data=SPARE, files=files())
    assert r.json()["parts"] == [b | dict(technical_parameters="", unclear=[])]
    # 两遍给出相同值，只要模型自己标了不确定，就不采用。
    marked = MOTOR | dict(unclear=["manufacturer", "technical_parameters"])
    model.answers = [answer(marked), answer(marked | {"order_number": None})]
    r = client.post(URL, headers=admin_h, data=SPARE, files=files())
    assert r.json()["parts"] == [MOTOR | dict(manufacturer=None, order_number=None, technical_parameters="",
                                               unclear=["manufacturer", "order_number", "technical_parameters"])]


def test_unread_counts_missing_and_unconfirmed(client, admin_h, model):
    bad = dict(name="泵", model="X1")
    other = dict(name="阀", model="Y1")
    model.answers = [answer(bad, MOTOR, other), answer(MOTOR, bad | {"model": "XI"})]
    r = client.post(URL, headers=admin_h, data=SPARE, files=files())
    assert r.json() == {"status": "ok", "parts": [MOTOR | {"unclear": []}], "unread": 2}
    model.answers = [answer(other), answer(bad, MOTOR)]
    r = client.post(URL, headers=admin_h, data=SPARE, files=files())
    assert r.json() == {"status": "blurry", "parts": [], "unread": 0}


def test_same_name_parts_paired_using_wrapped_parameters(client, admin_h, model):
    first = dict(name="泵", technical_parameters="7.5 kW\n400 V")
    second = dict(name="泵", technical_parameters="2.5 kW\n230 V")
    model.answers = [answer(first, second),
                     answer({"name": "泵", "technical_parameters": "2.5 kW 230 V"},
                            {"name": "泵", "technical_parameters": "7.5 kW 400 V"})]
    r = client.post(URL, headers=admin_h, data=SPARE, files=files())
    assert r.json()["unread"] == 0
    assert [p["technical_parameters"] for p in r.json()["parts"]] == ["7.5 kW\n400 V", "2.5 kW\n230 V"]


def test_mixed_wrapping_and_missing_content():
    from app.outbound import Redactor
    hide = Redactor([], [])

    def check(first, second):
        return part_vision._common_lines(part_vision._lines(first, hide), part_vision._lines(second, hide))

    assert check("7.5 kW 400 V\n15.2 A\n50 Hz", "7.5 kW\n400 V\n15.2 A 50 Hz") == (
        ["7.5 kW", "400 V", "15.2 A", "50 Hz"], False)
    assert check("7.5 kW 400 V\n15.2 A", "7.5 kW\n500 V 15.2 A") == (["7.5 kW", "15.2 A"], True)
    assert check("7.5 kW 400 V\n15.2 A", "7.5 kW\n400 V 15.2 A") == (["7.5 kW 400 V", "15.2 A"], False)


def test_elapsed_time_limits_retry_and_second_read(client, admin_h, model, monkeypatch):
    from types import SimpleNamespace
    # 模拟等待和处理耗尽了大部分预算，第一遍只剩 5 秒。超过总时限后不能再发送。
    monkeypatch.setattr(route, "monotonic", lambda: 0)
    clock = SimpleNamespace(monotonic=lambda: 140)
    monkeypatch.setattr(analysis, "time", clock)
    model.hook = lambda: setattr(clock, "monotonic", lambda: 146)
    r = client.post(URL, headers=admin_h, data=SPARE, files=files())
    assert r.status_code == 502 and len(model.requests) == 1
    assert model.requests[0].extensions["timeout"]["read"] == 5
    assert logs()[-1].extra["requests"] == 1

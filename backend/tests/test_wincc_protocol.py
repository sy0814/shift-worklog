"""固定向量也供 C# 端使用。期望字节独立于 Python 编码器生成。"""

import base64
import json
from pathlib import Path

import pytest

from app.wincc import protocol as v4

VECTORS = json.loads((Path(__file__).parent / "data/wincc_v4_vectors.json").read_text(encoding="utf8"))
KEY = base64.b64decode(VECTORS["key_base64"])


@pytest.mark.parametrize("vector", VECTORS["vectors"])
def test_vectors(vector):
    raw = bytes.fromhex(vector["hex"])
    p = v4.Opener(KEY, vector["source"]).open(raw)
    for k in ("type", "source", "flags", "session", "seq", "sent_ms", "version"):
        assert getattr(p, k) == vector[k]
    if p.type == v4.TABLE:
        assert (p.part, p.total) == (vector["part"], vector["total"])
        assert list(map(list, p.points)) == vector["points"]
        assert v4.table_version(reversed(p.points)) == p.version
    if p.type == v4.DATA:
        assert p.sample_ms == vector["sample_ms"]
        assert list(map(list, p.values)) == vector["values"]
    if p.type == v4.HEARTBEAT:
        assert p.heartbeat == json.loads(vector["heartbeat_json"])
    assert vector["count"] == len(p.points or p.values)
    sealer = v4.Sealer(KEY, p.source, bytes.fromhex(vector["salt"]), vector["counter"] - 1)
    assert v4.encode(p, sealer) == raw
    opener = v4.Opener(KEY, p.source)
    with pytest.raises(ValueError, match="signature"):
        opener.open(raw[:40] + bytes(len(raw) - 40))
    assert not opener.sessions
    for bad in (raw[:38], raw + bytes(1200), b"MWC3" + raw[4:]):
        with pytest.raises(ValueError):
            opener.open(bad)


def test_invalid_values_and_length():
    def packet(n):
        return v4.Packet(
            v4.DATA,
            "A",
            0,
            1,
            1,
            1,
            1,
            values=(
                (1, 1, 192, -(10**10), float("nan")),
                (2, 1, 64, 2, 3.5),
                (3, 1, 192, 10**10, float("inf")),
                *((i, 1, 192, 0, 3) for i in range(4, n + 1)),
            ),
        )

    p = v4.Opener(KEY, "A").open(v4.encode(packet(55), v4.Sealer(KEY, "A")))
    assert [r[1] for r in p.values[:3]] == [0, 0, 0]
    assert p.values[0][3] == -(2**31) and p.values[2][3] == 2**31 - 1
    with pytest.raises(ValueError):
        v4.encode(packet(56), v4.Sealer(KEY, "A"))


def test_replay_and_isolation():
    p = v4.Packet(v4.TABLE, "A", 0, 1, 1, 1, 1, points=((1, 1, "DEMO_VISIBLE", "", ""),))
    sealer, opener = v4.Sealer(KEY, "A"), v4.Opener(KEY, "A")
    raw = [v4.encode(p, sealer) for _ in range(5000)]
    assert b"DEMO_VISIBLE" not in b"".join(raw) and len({r[8:32] for r in raw}) == 5000
    for i in (0, 2, 1):  # 网络上乱序照收
        assert opener.open(raw[i]) == p
    for i in (0, 1, 2):
        with pytest.raises(ValueError, match="replay"):
            opener.open(raw[i])
    assert opener.open(raw[4999]) == p and opener.open(raw[904]) == p
    for i in (903, 904, 4999):  # 太旧的、重复的
        with pytest.raises(ValueError, match="replay"):
            opener.open(raw[i])
    # 改动任何一个字节（包括明文的外层）、换来源、换密钥都不行
    fresh = v4.encode(p, sealer)
    for at in (4, 5, 8, 24, 32, len(fresh) - 1):
        with pytest.raises(ValueError):
            opener.open(fresh[:at] + bytes([fresh[at] ^ 1]) + fresh[at + 1 :])
    with pytest.raises(ValueError):
        v4.Opener(KEY, "B").open(fresh)
    with pytest.raises(ValueError, match="signature"):
        v4.Opener(bytes(32), "A").open(fresh)
    assert opener.open(fresh) == p
    for _ in range(40):
        opener.open(v4.encode(p, v4.Sealer(KEY, "A")))
    assert len(opener.sessions) == 32

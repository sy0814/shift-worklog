"""固定向量也供 C# 端使用。期望字节独立于 Python 编码器生成。"""

import base64
import json
from pathlib import Path

import pytest

from app.wincc import protocol as v3

VECTORS = json.loads((Path(__file__).parent / "data/wincc_v3_vectors.json").read_text(encoding="utf8"))
KEY = base64.b64decode(VECTORS["key_base64"])


@pytest.mark.parametrize("vector", VECTORS["vectors"])
def test_vectors(vector):
    raw = bytes.fromhex(vector["hex"])
    p = v3.decode(raw, KEY)
    for k in ("type", "source", "flags", "session", "seq", "sent_ms", "version"):
        assert getattr(p, k) == vector[k]
    if p.type == v3.TABLE:
        assert (p.part, p.total) == (vector["part"], vector["total"])
        assert list(map(list, p.points)) == vector["points"]
        assert v3.table_version(reversed(p.points)) == p.version
    if p.type == v3.DATA:
        assert p.sample_ms == vector["sample_ms"]
        assert list(map(list, p.values)) == vector["values"]
    if p.type == v3.HEARTBEAT:
        assert p.heartbeat == json.loads(vector["heartbeat_json"])
    assert vector["count"] == len(p.points or p.values)
    assert v3.encode(p, KEY) == raw
    with pytest.raises(ValueError, match="signature"):
        v3.decode(raw[:40] + bytes(len(raw) - 40), KEY)
    for bad in (raw[:38], raw + bytes(1200), b"MWC2" + raw[4:]):
        with pytest.raises(ValueError):
            v3.decode(bad, KEY)


def test_invalid_values_and_length():
    def packet(n):
        return v3.Packet(
            v3.DATA,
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

    p = v3.decode(v3.encode(packet(56), KEY), KEY)
    assert [r[1] for r in p.values[:3]] == [0, 0, 0]
    assert p.values[0][3] == -(2**31) and p.values[2][3] == 2**31 - 1
    with pytest.raises(ValueError):
        v3.encode(packet(57), KEY)

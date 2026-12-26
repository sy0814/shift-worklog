"""MICA UDP V3。只处理字节，不访问数据库、时钟和网络。"""

import hmac
import json
import math
import struct
import zlib
from dataclasses import dataclass

DATA, TABLE, HEARTBEAT = 1, 2, 3
MAX_PACKET = 1200
HEADER = struct.Struct("<4sBBHQQqIHH")
ENTRY = struct.Struct("<HBBHHid")
UNKNOWN = -(1 << 31)
Point = tuple[int, int, str, str, str]
Value = tuple[int, int, int, int, float]


@dataclass(frozen=True)
class Packet:
    type: int
    source: str
    flags: int
    session: int
    seq: int
    sent_ms: int
    version: int
    sample_ms: int = 0
    values: tuple[Value, ...] = ()
    part: int = 1
    total: int = 1
    points: tuple[Point, ...] = ()
    heartbeat: dict | None = None


def point_bytes(point: Point) -> bytes:
    index, kind, *names = point
    data = bytearray(struct.pack("<HB", index, kind))
    for name in names:
        raw = name.encode("utf-8")
        data.extend(struct.pack("<H", len(raw)))
        data.extend(raw)
    return bytes(data)


def table_version(points) -> int:
    return zlib.crc32(b"".join(map(point_bytes, sorted(points))))


def _normalized(kind, quality, value):
    if kind not in (0, 1, 2):
        raise ValueError("type")
    if not kind or quality & 0xC0 != 0xC0 or not math.isfinite(value):
        return 0, 0.0
    if kind == 2 and value not in (0, 1):
        raise ValueError("bool")
    return kind, value


def encode(p: Packet, key: bytes) -> bytes:
    if len(key) != 32 or len(p.source) != 1 or not "A" <= p.source <= "Z" or p.flags & ~3 or not p.seq:
        raise ValueError("header")
    if p.type == DATA:
        body = bytearray(struct.pack("<q", p.sample_ms))
        count = len(p.values)
        if not count:
            raise ValueError("empty data")
        for i, k, q, delta, val in p.values:
            k, val = _normalized(k, q, val)
            body.extend(ENTRY.pack(i, k, 0, q, 0, max(UNKNOWN, min(delta, 2147483647)), val))
    elif p.type == TABLE:
        if not 1 <= p.part <= p.total <= 65535:
            raise ValueError("parts")
        body = struct.pack("<HH", p.part, p.total) + b"".join(map(point_bytes, p.points))
        count = len(p.points)
    elif p.type == HEARTBEAT:
        body = json.dumps(p.heartbeat, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
        count = 0
    else:
        raise ValueError("packet type")
    raw = HEADER.pack(b"MWC3", p.type, ord(p.source), p.flags, p.session, p.seq, p.sent_ms, p.version, count, 0) + body
    if len(raw) + 16 > MAX_PACKET:
        raise ValueError("length")
    return raw + hmac.digest(key, raw, "sha256")[:16]


def _table(body, count):
    part, total = struct.unpack_from("<HH", body)
    if not 1 <= part <= total:
        raise ValueError("parts")
    offset, points = 4, []
    for _ in range(count):
        index, kind = struct.unpack_from("<HB", body, offset)
        offset += 3
        names = []
        for _ in range(3):
            (length,) = struct.unpack_from("<H", body, offset)
            offset += 2
            name = body[offset : offset + length].decode()
            if "\0" in name:
                raise ValueError("text")
            names.append(name)
            offset += length
        if kind not in (1, 2) or not names[0]:
            raise ValueError("point")
        points.append((index, kind, *names))
    if offset != len(body):
        raise ValueError("length")
    return dict(part=part, total=total, points=tuple(points))


def decode(raw: bytes, key: bytes) -> Packet:
    if len(key) != 32 or not 56 <= len(raw) <= MAX_PACKET:
        raise ValueError("length")
    magic, t, src, flags, session, seq, sent, version, count, reserved = HEADER.unpack_from(raw)
    if magic != b"MWC3" or reserved or flags & ~3 or not 65 <= src <= 90 or not seq:
        raise ValueError("header")
    if not hmac.compare_digest(hmac.digest(key, raw[:-16], "sha256")[:16], raw[-16:]):
        raise ValueError("signature")
    body = raw[40:-16]
    try:
        if t == DATA:
            if not count or len(body) != 8 + count * ENTRY.size:
                raise ValueError("length")
            values = []
            for i, k, pad, q, pad2, delta, val in ENTRY.iter_unpack(body[8:]):
                if pad or pad2:
                    raise ValueError("reserved")
                k, val = _normalized(k, q, val)
                values.append((i, k, q, delta, val))
            fields = dict(sample_ms=struct.unpack_from("<q", body)[0], values=tuple(values))
        elif t == TABLE:
            fields = _table(body, count)
        elif t == HEARTBEAT:
            hb = json.loads(body.decode())
            if (
                count > 1
                or not isinstance(hb, dict)
                or hb.get("state") not in ("running", "connecting", "error")
                or hb.get("protocol") not in ("da", "ua")
                or any(type(hb.get(k)) is not int or not 0 <= hb[k] <= 65536 for k in ("points", "good"))
                or not isinstance(hb.get("error", ""), str)
            ):
                raise ValueError("heartbeat")
            hb.get("error", "").encode("utf-8")
            fields = dict(heartbeat=hb)
        else:
            raise ValueError("packet type")
    except (struct.error, RecursionError) as exc:
        raise ValueError("payload") from exc
    return Packet(t, chr(src), flags, session, seq, sent, version, **fields)

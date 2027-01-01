"""飞书长连接的协议部分（自建应用，内网服务器主动连出去，不需要公网地址）。

按官方 Python SDK（lark-oapi 1.12）的 ws/client.py 和 pbbp2.proto 实现，只要收事件这一小块，
不引入整个 SDK。帧是 protobuf；这里手写编解码。
"""

import json

CONTROL, DATA = 0, 1


def _varint(n: int) -> bytes:
    out = bytearray()
    n &= (1 << 64) - 1
    while True:
        byte, n = n & 0x7F, n >> 7
        out.append(byte | (0x80 if n else 0))
        if not n:
            return bytes(out)


def _read_varint(data: bytes, i: int) -> tuple[int, int]:
    n = shift = 0
    while True:
        if i >= len(data) or shift > 63:
            raise ValueError("bad frame")
        byte = data[i]
        n |= (byte & 0x7F) << shift
        i, shift = i + 1, shift + 7
        if not byte & 0x80:
            return n, i


def _fields(data: bytes):
    i = 0
    while i < len(data):
        key, i = _read_varint(data, i)
        number, kind = key >> 3, key & 7
        if kind == 0:
            value, i = _read_varint(data, i)
        elif kind == 2:
            size, i = _read_varint(data, i)
            value, i = data[i:i + size], i + size
            if len(value) != size:
                raise ValueError("bad frame")
        else:
            raise ValueError("bad frame")
        yield number, value


def _bytes(number: int, value: bytes) -> bytes:
    return _varint(number << 3 | 2) + _varint(len(value)) + value


def decode(data: bytes) -> dict:
    frame = {"SeqID": 0, "LogID": 0, "service": 0, "method": 0, "headers": {}, "payload": b"", "extra": []}
    names = {1: "SeqID", 2: "LogID", 3: "service", 4: "method"}
    for number, value in _fields(data):
        if number in names:
            frame[names[number]] = value
        elif number == 5:
            pair = dict(_fields(value))
            frame["headers"][pair.get(1, b"").decode()] = pair.get(2, b"").decode()
        elif number == 8:
            frame["payload"] = value
        else:  # 编码方式、类型、新日志号：原样带回去
            frame["extra"].append((number, value))
    return frame


def encode(frame: dict) -> bytes:
    out = b"".join(_varint(n << 3) + _varint(frame[k]) for n, k in
                   enumerate(("SeqID", "LogID", "service", "method"), 1))
    for key, value in frame["headers"].items():
        out += _bytes(5, _bytes(1, key.encode()) + _bytes(2, value.encode()))
    for number, value in frame.get("extra", []):
        if number < 8:
            out += _bytes(number, value)
    if frame["payload"]:
        out += _bytes(8, frame["payload"])
    for number, value in frame.get("extra", []):
        if number > 8:
            out += _bytes(number, value)
    return out


def ping(service: int) -> bytes:
    return encode(dict(SeqID=0, LogID=0, service=service, method=CONTROL, headers={"type": "ping"}, payload=b""))


def ack(frame: dict) -> bytes:
    """收到事件 3 秒内要回这个，否则飞书重发。"""
    return encode(frame | {"headers": frame["headers"] | {"biz_rt": "0"}, "payload": json.dumps({"code": 200}).encode()})


class Parts:
    """大消息分几帧发，按消息号拼起来。"""

    def __init__(self):
        self.waiting: dict[str, dict[int, bytes]] = {}

    def add(self, frame: dict) -> bytes | None:
        h = frame["headers"]
        total, seq = int(h.get("sum", "1")), int(h.get("seq", "0"))
        if total <= 1:
            return frame["payload"]
        if total > 20:
            return None
        if len(self.waiting) > 50:
            self.waiting.clear()
        got = self.waiting.setdefault(h.get("message_id", ""), {})
        got[seq] = frame["payload"]
        if len(got) < total:
            return None
        del self.waiting[h.get("message_id", "")]
        return b"".join(got[i] for i in sorted(got))

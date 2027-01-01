"""设备信号。旧快照只有 role，状态字的两个信号则可分别取位。"""


def is_signal(link, name):
    if isinstance(link, dict):
        return link["role"] == name or link.get(name + "_bit") is not None
    return link.role == name or getattr(link, name + "_bit") is not None


def integer(value):
    if type(value) is int:
        return value
    if type(value) is float and value.is_integer():
        return int(value)
    return None


def bit_of(value, bit):
    # Python 负整数右移保留符号；取低 32 位与画面 bitOf 的模 2**32 相同。
    word = integer(value)
    return None if word is None else (word >> bit) & 1

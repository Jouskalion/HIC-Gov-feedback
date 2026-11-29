"""Validation shared by HTTP handlers and domain services."""


class RuleError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.message = message
        self.status = status


def require(condition, message, status=400):
    if not condition:
        raise RuleError(message, status)


def text(value, maximum=2000):
    require(isinstance(value, str), "请输入有效文本")
    require(len(value) <= maximum, f"内容不能超过 {maximum} 字")
    return value.strip()


def record_id(value, label):
    # Numeric strings also occur in older form clients.
    if isinstance(value, str) and value.isascii() and value.isdigit() and len(value) <= 19:
        value = int(value)
    require(type(value) is int and 0 < value < 2**63, f"{label}编号无效")
    return value

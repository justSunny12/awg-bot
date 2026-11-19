"""fail.py — срыв шага процесса открытия кодом `OpenFail`; текст системы — без ключей, кода, точек и частей пакета."""
from __future__ import annotations

from awgbot.agent.reserve.model import OpenFail
from awgbot.proto.types import sys_text


class Fail(Exception):
    def __init__(self, code: OpenFail, detail: str = "") -> None:
        super().__init__(code)
        self.code: OpenFail = code
        self.detail = sys_text(detail)


__all__ = ["Fail"]

"""boxes.py — чистые ящики ключа переезда (`Boxes`): без базы и без сети.

Процесс открытия на резерве собирает ими `M` (код с точкой второго сервера и ящиком кода; t точек кворума с ящиком
кворума); бот резерва проверяет форму кода до запуска процесса. Отказ — `KeysError` кодом: `form` — код или точки
не по форме (попыткой не считается у вызывающего), `seal` — ящик не открылся (не тот ключ, порча).
"""
from __future__ import annotations

from awgbot.agent.reserve.pair.keys import crypto
from awgbot.agent.reserve.pair.keys.model import KeysError, MPrint


class Boxes:
    def code_ok(self, text: str) -> bool:
        return crypto.code_ok(text)

    def by_code(self, code: str, point: bytes, box: bytes) -> bytes:
        try:
            return crypto.by_code(code, point, box)
        except crypto.CodeForm:
            raise KeysError("form") from None
        except ValueError:
            raise KeysError("seal") from None

    def by_shares(self, points: tuple[tuple[int, bytes], ...], box: bytes, t: int | None = None) -> bytes:
        try:
            return crypto.by_shares(list(points), box, t)
        except crypto.CodeForm:
            raise KeysError("form") from None
        except ValueError:
            raise KeysError("seal") from None

    def odd_shares(self, points: tuple[tuple[int, bytes], ...], box: bytes, t: int | None = None) -> tuple[int, ...]:
        try:
            return crypto.odd_shares(list(points), box, t)
        except crypto.CodeForm:
            raise KeysError("form") from None
        except ValueError:
            raise KeysError("seal") from None

    def m_print(self, m: bytes) -> MPrint:
        try:
            return crypto.m_print(m)
        except ValueError:
            raise KeysError("form") from None


__all__ = ["Boxes"]

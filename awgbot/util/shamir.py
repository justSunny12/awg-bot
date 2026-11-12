"""shamir — разделение секрета по Шамиру переехало в `awgbot/common/shamir.py`
(только стандартная библиотека: точки читают обе роли). Здесь — прежнее имя для
импортов прежнего процесса и тестов: те же объекты, не копии; уйдёт вместе с
`util/`."""
from __future__ import annotations

from awgbot.common.shamir import Line, Point, Poly, combine, div, lagrange_zero, mul, recover
from awgbot.common.shamir import _EXP, _LOG, _POLY, _check_x, _pow, _tables  # noqa: F401

__all__ = ["Line", "Point", "Poly", "combine", "div", "lagrange_zero", "mul", "recover"]

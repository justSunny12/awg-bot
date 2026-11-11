"""listlink — грамматика ссылок на экран «весь список» переехала в
`awgbot/common/listlink.py` (только стандартная библиотека; её читают и бот, и
модули агента, которым util недоступен). Здесь — прежнее имя для импортов
прежнего процесса и тестов: те же объекты, не копии; уйдёт вместе с `util/`."""
from __future__ import annotations

from awgbot.common.listlink import PREFIX, REF_MAX, Link, build, is_list, parse
from awgbot.common.listlink import _RE  # noqa: F401

__all__ = ["PREFIX", "REF_MAX", "Link", "build", "is_list", "parse"]

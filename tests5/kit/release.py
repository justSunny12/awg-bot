"""release.py — свой выпуск поставки на время теста («встал выпуск X»).

Модули `awgbot/` читают выпуск и линию атрибутом `awgbot.proto.release` в момент надобности (сторож —
`tests5/guards/test_release_attr.py`), поэтому подмена одного атрибута доходит до всех, в том числе до модулей,
впервые загруженных посреди теста, а `monkeypatch` откатывает её целиком: следующий тест видит выпуск дерева.
"""
from __future__ import annotations

import pytest

from awgbot.proto import release


def release_as(monkeypatch: pytest.MonkeyPatch, version: str, *, line: str | None = None) -> None:
    """Выпуск этой поставки — `version`, линия — `line` (не задана — своя линия дерева)."""
    monkeypatch.setattr(release, "VERSION", version)
    if line is not None:
        monkeypatch.setattr(release, "LINE", line)


__all__ = ["release_as"]

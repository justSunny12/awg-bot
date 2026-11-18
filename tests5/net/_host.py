"""Узкое дополнение к `tests5.kit.FakeHost` для тестов области: сменить исход операции службы хоста посреди теста.

У подставного соседа (`fake`) это `reset(op)`; у `FakeHost` такого слова нет, а сценарии области («служба хоста
ответила, затем отказала», «загрузка сменилась после перезапуска») без него не пишутся.
"""
from __future__ import annotations

from tests5.kit import FakeHost


def reset(host: FakeHost, op: str) -> FakeHost:
    """Забыть заданные исходы операции «модуль.операция» (журнал вызовов остаётся)."""
    host._fn(op)                                           # операция — из договора службы хоста
    host._script.reset(op)
    return host


__all__ = ["reset"]

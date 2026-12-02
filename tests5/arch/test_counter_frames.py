"""Рамку счётчиков (`tx(counters=True)`) открывают только писатели счётчиков закрытого перечня; отметки вида
«после записей» у ядра нет.

Цена ошибки: рамка счётчиков вокруг записи, которую ждут такты соседей, глушит их побудку; отметка «после записей»
объявляла бы счётчиками и чужую запись той же транзакции.
"""
from __future__ import annotations

import re
from pathlib import Path

from awgbot.agent.kernel.db import Kernel

ROOT = Path(__file__).resolve().parents[2] / "awgbot"
ALLOWED = frozenset({
    "agent/kernel/state.py", "agent/kernel/idem.py", "agent/kernel/actlog.py", "agent/traffic/_poll.py",
    "agent/traffic/ops.py", "agent/routing/store/__init__.py",
})
_FRAME = re.compile(r"\.tx\([^)]*\bcounters\s*=\s*True\b")
_NOTE = re.compile(r"\bkernel\.note\(")


def _sources() -> list[tuple[str, str]]:
    return [(p.relative_to(ROOT).as_posix(), p.read_text(encoding="utf-8")) for p in sorted(ROOT.rglob("*.py"))]


def test_only_the_listed_writers_open_a_counters_frame():
    found = sorted(rel for rel, text in _sources() if _FRAME.search(text))
    assert set(found) <= ALLOWED, f"рамку счётчиков открывают вне перечня: {sorted(set(found) - ALLOWED)}"


def test_the_kernel_has_no_mark_after_the_writes():
    assert not hasattr(Kernel, "note"), "у ядра снова отметка вида после записей"
    found = sorted(rel for rel, text in _sources() if _NOTE.search(text))
    assert not found, f"отметка вида после записей: {found}"

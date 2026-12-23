"""Перечень `unhandled.txt`: кнопки эталонов под сценарием, ведущие в ещё не написанные разделы, — по группам
«== <маршрутизатор раздела> — <слова>». Группа — раздел-владелец: его порция снимает только свои строки."""
from __future__ import annotations

from pathlib import Path

from .catalog import HERE

LISTED = HERE / "unhandled.txt"


def listed(path: Path = LISTED) -> dict[str, list[str]]:
    """{маршрутизатор раздела: строки «<роль чата> <префикс:действие>»}."""
    out: dict[str, list[str]] = {}
    group: list[str] | None = None
    for line in (raw.strip() for raw in path.read_text(encoding="utf-8").splitlines()):
        if line.startswith("== "):
            group = out.setdefault(line[3:].split(" — ")[0], [])
        elif line and not line.startswith("#"):
            assert group is not None, f"{line!r} — до первой группы: чья кнопка, не сказано"
            group.append(line)
    return out


__all__ = ["LISTED", "listed"]

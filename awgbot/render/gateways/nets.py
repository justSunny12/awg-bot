"""nets.py — слова «🗺 Подсети» шлюза: его локальные подсети и их адреса в туннеле таблицей страницами.

Подсеть вне адресов в туннеле — «⚠️ вне туннеля», под ней причина словами и что сделать. Пустой список не рисуется пустой
таблицей: подсетей нет, адреса в туннеле выключены, таблица в ядре не встала — каждое сказано словами. Подсети и текст
системы — от людей и с хоста: экранируются здесь.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Final

from awgbot.render.gateways import terms
from awgbot.render.lists import page_label
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.base import _e
from awgbot.render.textfmt.fit import Step

NONE: Final = "Подсети не заданы — без них сеть шлюза из туннеля не открыть. Задать — в настройках шлюза"
IN_TUNNEL: Final = "в туннеле"
OUTSIDE: Final = "⚠️ вне туннеля"
# подсеть вне адресов в туннеле (`LanIssue.kind`) → что с ней и что сделать
WHY: Final[Mapping[str, str]] = {
    "wide": "шире /16 — сузь подсеть",
    "reserved": "в служебном пространстве сервера AWG: смени подсеть",
    "overlap": "в туннеле пересекается с {other} — убери одну из них",
}
OVERLAP_ANY: Final = "другой подсетью"      # с чем пересеклась, сервер не назвал
SPACE_OFF: Final = "⚠️ Адреса в туннеле выключены — из туннеля подсети не открываются"
# почему выключены целиком (`Space.problem`)
SPACE_WHY: Final[Mapping[str, str]] = {
    "format": "их пространство в настройках сервера задано не по форме",
    "users": "их пространство пересекается с подсетью пользователей",
    "links": "их пространство пересекается с подсетями линков",
    "service": "их пространство задевает служебные адреса сервера AWG",
    "mark": "метка маршрутизации задевает метки шлюзов",
}
NO_TABLE: Final = "⚠️ Таблица адресов в туннеле не встала — из туннеля подсети пока не открываются"


def _code(net: str) -> str:
    return f"<code>{_e(net)}</code>"


def twin(real: str, tunnel: str) -> tuple[str, ...]:
    """Строка подсети и её адреса в туннеле."""
    return _code(real), f"{IN_TUNNEL} {_code(tunnel)}"


def outside(net: str, kind: str = "", other: str | None = None) -> list[tuple[str, ...]]:
    """Подсеть вне адресов в туннеле и, вложенной строкой, причина (`kind` — `LanIssue.kind`; пусто или незнакомое —
    причины нет: адреса выключены целиком, и это сказано над таблицей)."""
    rows: list[tuple[str, ...]] = [(_code(net), OUTSIDE)]
    why = WHY.get(kind)
    if why:
        rows.append((rich.NEST + why.format(other=_code(other) if other else OVERLAP_ANY),))
    return rows


def space_off(problem: str) -> str:
    why = SPACE_WHY.get(problem)
    return rich.para(f"{SPACE_OFF}: {why}" if why else SPACE_OFF)


def no_table(said: str) -> str:
    """Таблица адресов в туннеле не встала; `said` — текст системы (пусто — без него)."""
    return rich.para(NO_TABLE, *((_code(said),) if said else ()))


def notes(usable: bool, problem: str | None, table_error: str) -> list[str]:
    """Абзацы над таблицей: шлюз чужой линии выпусков (`usable` ложно), адреса в туннеле выключены (`problem`), их
    таблица не встала (`table_error` — текст системы)."""
    out = [] if usable else [rich.para(terms.OTHER_LINE)]
    if problem is not None:
        out.append(space_off(problem))
    elif table_error:
        out.append(no_table(table_error))
    return out


def page(steps: Sequence[Step], notes: Sequence[str], rows: Sequence[tuple[str, ...]], turns: str, *, count: int,
         at: tuple[int, int]) -> str:
    """Подсети страницей; в пути — сколько подсетей и страница. `notes` — готовые абзацы над таблицей."""
    return "".join([rich.path(*steps, Step(terms.step(terms.NETS)), tail=str(count), page=page_label(*at)), *notes,
                    rich.table(rows), turns])


def none(steps: Sequence[Step], notes: Sequence[str]) -> str:
    """Подсетей нет — словами."""
    return "".join([rich.path(*steps, Step(terms.step(terms.NETS))), *notes, rich.para(NONE)])


__all__ = ["IN_TUNNEL", "NONE", "NO_TABLE", "OUTSIDE", "OVERLAP_ANY", "SPACE_OFF", "SPACE_WHY", "WHY", "no_table", "none",
           "notes", "outside", "page", "space_off", "twin"]

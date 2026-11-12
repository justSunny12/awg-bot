"""
compat_after.py — часть пакета reserve (см. __init__): что перестанет работать
в паре, когда этот сервер сменит выпуск (обновление, откат).

Пара после смены выпуска остаётся сопряжённой, а направления считает матрица
(`compat.direction_ready`). Здесь — только то, что изменит само действие, и
только по двум её правилам: выпуск принимающего не младше и линия
совместимости одна. Тумблер, порты, шлюз, возможности сюда не входят: их
действие не меняет, их показывает карточка.

Линия второго сервера — та, что лежит в его сохранённой стороне: он называет
её в `st` и при сопряжении, а за сторону, которая поля не шлёт, её ставит
`compat.peer_floor`. Сравнение линий — то же, что у матрицы
(`compat.side_line`), поэтому перечень выключаемых направлений равен разнице
`direction_ready` до и после действия.
"""
from __future__ import annotations

from awgbot.common.compat import COMPAT_FLOOR, version_key
from typing import Any

# Соседи прежнего слоя: имена ставит сборка прежнего пути при импорте — модуль их не импортирует.
compat: Any = None                                  # awgbot.domain.services.reserve.compat



def _key(raw) -> tuple | None:
    key = version_key(str(raw or "").strip())
    return tuple(key[:3]) if key else None                # матрица сравнивает по X.Y.Z


def _show(raw) -> str:
    return str(raw or "").strip().lstrip("v")


def _off(peer: tuple, peer_floor: tuple | None, mine: tuple, floor: tuple | None) -> tuple[bool, bool, bool]:
    """(«мои → к нему» выключено, «его → ко мне» выключено, причина — линия) для
    этого сервера на выпуске `mine` с линией `floor` (None — неизвестна, по ней
    не судим)."""
    if floor is not None and peer_floor != floor:
        return True, True, True
    return peer < mine, mine < peer, False


def after_action(peer: dict, version: str, floor: str, *, here_version: str,
                 here_floor: str = COMPAT_FLOOR) -> dict:
    """Что перестанет работать, когда этот сервер перейдёт с `here_version` на
    `version` с линией совместимости `floor` (пусто — линия цели неизвестна,
    по ней не судим). `peer` — последняя известная сторона второго сервера
    (`rsv_peer_state`: `version`, `floor`, `name`). Пусто — ничего не изменится
    (или второй сервер ещё не назвал выпуск). Иначе:
    {"out": «мои → к нему» перестанет, "in": «его → ко мне» перестанет (оба —
     только то, что работает сейчас), "line": причина — разные линии, "name",
     "version", "floor", "peer_version", "peer_floor",
     "back": цель старше установленного (откат)}."""
    peer = peer or {}
    pv, tv, hv = _key(peer.get("version")), _key(version), _key(here_version)
    if pv is None or tv is None:
        return {}
    pf = compat.side_line(peer)
    now = _off(pv, pf, hv, _key(here_floor)) if hv is not None else (False, False, False)
    out, inn, line = _off(pv, pf, tv, _key(floor))
    out, inn = out and not now[0], inn and not now[1]     # выключенное уже сейчас действие не меняет
    if not (out or inn):
        return {}
    return {"out": out, "in": inn, "line": line, "name": str(peer.get("name") or ""),
            "version": _show(version), "floor": _show(floor), "peer_version": _show(peer.get("version")),
            "peer_floor": ".".join(str(x) for x in pf) if pf else "",
            "back": hv is not None and tv < hv}


def text(shift: dict) -> str:
    """Предупреждение простым текстом, без значка и без точки в конце — для
    терминала и для чата (там его экранирует экран целиком)."""
    n = shift.get("name") or "резерв"
    v, pv = shift.get("version") or "", shift.get("peer_version") or ""
    again = "снова " if shift.get("back") else ""
    here_fix = f"Заработает, когда этот сервер {again}обновится до v{pv}"
    peer_fix = f"Заработает, когда «{n}» обновится до v{v}"
    if shift.get("line"):
        behind_here = (_key(v) or ()) < (_key(pv) or ())   # кто отстал, тому и обновляться
        # в скобках — выпуски, а не линии: номер линии человек прочёл бы как версию сервера
        return (f"Пара с сервером «{n}» останется, но резерв работать не будет: выпуски серверов окажутся "
                f"несовместимы (здесь v{v}, там v{pv}). {here_fix if behind_here else peer_fix}")
    if shift.get("out"):
        return (f"Пара с сервером «{n}» останется, но переезд пользователей этого сервера на «{n}» работать не "
                f"будет: выпуск там (v{pv}) окажется старше, чем здесь (v{v}). Переезд пользователей «{n}» сюда "
                f"это не затронет. {peer_fix}")
    return (f"Пара с сервером «{n}» останется, но переезд пользователей «{n}» на этот сервер работать не будет: "
            f"выпуск здесь (v{v}) окажется старше, чем там (v{pv}). Переезд пользователей этого сервера на «{n}» "
            f"это не затронет. {here_fix}")

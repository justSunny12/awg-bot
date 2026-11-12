"""_main.py — строка резерва для статуса кодом (`reserve.main_status`).

Прежнее тело (`move/away.py::reserve_main_status`) отвечает уже готовыми словами
строки главной: кружком и фразой. Договор отвечает фактами — каким кружком, что
за ход и с какого момента, — а фразу рисует тот, кто её показывает. Ветки здесь
идут в том же порядке и по тем же чтениям, что у тела, на том же пространстве
имён резерва (подмены на экземпляре доходят): у одного и того же состояния тело и
договор называют одно и то же.
"""
from __future__ import annotations

from typing import Any, Final

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.reserve.model import MainStatus
from awgbot.proto.types import Moment

_HOSTING: Final = ("taking", "serving", "releasing")
# причина неготовности, которую тело добавляет к матрице готовности само: направление
# готово, а данных для переезда у второго сервера ещё нет
NO_DATA: Final = "данных для переезда ещё нет"


def _at(value: Any) -> Moment | None:
    return Moment(str(value)) if value else None


def main_status(s: Any, clock: Clock) -> MainStatus | None:
    """Строка резерва по состоянию пары на `s`; пары нет — `None`."""
    if not s.reserve_paired():
        return None
    name = str(s.reserve_peer_name())
    out, inn = s.rsv_get("rsv_out"), s.rsv_get("rsv_in")
    o, i = str(out.get("state") or "home"), str(inn.get("state") or "idle")
    if o == "leaving":
        return MainStatus(peer=name, dot="wait", variant="leaving")
    if o == "away":
        return MainStatus(peer=name, dot="ready", variant="away", at=_at(out.get("taken_at") or out.get("since")))
    if o == "returning":
        return MainStatus(peer=name, dot="wait", variant="returning")
    if o == "home" and out.get("relay_until") and i == "idle":
        try:
            if clock.parse(str(out["relay_until"])) > clock.now():
                return MainStatus(peer=name, dot="wait", variant="relay_home", at=_at(out["relay_until"]))
        except ValueError:
            pass
    if i in _HOSTING:
        return MainStatus(peer=name, dot="ready", variant="hosting", at=_at(inn.get("taken_at") or inn.get("since")))
    if i == "relay":
        return MainStatus(peer=name, dot="wait", variant="relay_guest", at=_at(inn.get("relay_until")))
    if s.reserve_peer_seen() == "down":
        return MainStatus(peer=name, dot="down", variant="down", at=_at(s.reserve_down_since()))
    if not s.reserve_online():
        # сессия была и оборвалась — «недоступен» скажет проба; не было ни разу — так и говорим
        return MainStatus(peer=name, dot="wait",
                          variant="offline" if s.reserve_peer_state().get("session_at") else "never")
    ok, why = s.reserve_directions()["out"]
    pkg = s.rsv_get("rsv_pkg_sent")
    if ok and not pkg.get("at"):
        ok, why = False, NO_DATA
    if not ok:
        return MainStatus(peer=name, dot="wait", variant="not_ready", why=str(why or ""))
    return MainStatus(peer=name, dot="ready", variant="ready", at=_at(pkg.get("at")))

"""events_quorum.py — часть пакета reserve (см. __init__): шаблоны событий
кворума резерва (`evt_reserveQuorum_*`).

Слова — прежних функций текста (`quorum`, `quorum_why`): шаблон достаёт
значения из полей события и зовёт их, пояс показа — из `Shown.tz`. Разные
слова разным вариантам и адресатам — разные шаблоны; причина нехватки голосов
и причина отключённого кворума приходят кодами, слова по ним — в `quorum_why`.

Выдача аварийного кода — не событие: это ответ интерфейса нажавшему кнопку, и
текст несёт сам код, а секрета в событии нет.
"""
from __future__ import annotations

from typing import Any, Callable, Iterable, Mapping, cast

from awgbot.proto import events as ev
from awgbot.render.events import Shown, template

from .quorum import (code_open_failed, code_window_closed, code_wrong, quorum_enabled, quorum_enabled_peer, quorum_fenced,
                     quorum_manual_dns, quorum_tie_candidate, quorum_tie_leader, quorum_tie_over, quorum_tie_peer,
                     quorum_unfenced)
from .quorum_why import need_primary, need_reserve, off_words


def _s(s: Shown, name: str) -> str:
    """Строковое поле; необязательного нет — пусто."""
    value = s.get(name)
    return "" if value is None else str(value)


def _i(s: Shown, name: str) -> int:
    return int(cast(int, s.fields[name]))


def _names(s: Shown, name: str) -> list[str]:
    return [str(x) for x in cast(Iterable[object], s.fields[name])]


def _info(s: Shown) -> dict[str, Any] | None:
    """Справка о трафике спорного сервера: её нет — нет и числа устройств на связи."""
    if s.get("online") is None:
        return None
    return {"hs": s.fields["online"], "flow": bool(s.get("flow")), "at": _s(s, "info_at")}


# ── запрос аварийного кода и его исходы ─────────────────────────────────────

@template(ev.evt_reserveQuorum_code_needed, variants=["at_reserve"])
def _code_needed_at_reserve(s: Shown) -> str:
    peer = _s(s, "peer")
    return need_reserve(_s(s, "reason"), peer, _s(s, "since"), _i(s, "no"), _i(s, "voters"), _i(s, "threshold"),
                        bool(s.fields["peer_told"]), off_words(_s(s, "off"), peer), bool(s.fields["same_admin"]),
                        tz=s.tz)


@template(ev.evt_reserveQuorum_code_needed, variants=["at_reserve_same"])
def _code_needed_at_reserve_same(s: Shown) -> str:
    # оба сервера ведёт один человек: те же слова, что у запроса на резерве, в его «одном лице»
    peer = _s(s, "peer")
    return need_reserve(_s(s, "reason"), peer, _s(s, "since"), _i(s, "no"), _i(s, "voters"), _i(s, "threshold"),
                        bool(s.fields["peer_told"]), off_words(_s(s, "off"), peer), True, tz=s.tz)


@template(ev.evt_reserveQuorum_code_needed, variants=["at_primary"])
def _code_needed_at_primary(s: Shown) -> str:
    return need_primary(_s(s, "reason"), _s(s, "peer"), _s(s, "me"), _s(s, "since"), _i(s, "no"), _i(s, "voters"),
                        _i(s, "threshold"), off_words(_s(s, "off")), tz=s.tz)


def _window_closed(why: str) -> Callable[[Shown], str]:
    def text(s: Shown) -> str:
        return code_window_closed(_s(s, "peer"), why, _s(s, "me"))
    return text


for _why in ("taken", "link", "seen", "quorum"):
    template(ev.evt_reserveQuorum_code_window_closed, variants=[_why])(_window_closed(_why))


@template(ev.evt_reserveQuorum_code_wrong)
def _code_wrong(s: Shown) -> str:
    return code_wrong(_i(s, "left"))


@template(ev.evt_reserveQuorum_code_open_failed)
def _code_open_failed(s: Shown) -> str:
    return code_open_failed(_s(s, "peer"), _s(s, "reason"))


@template(ev.evt_reserveQuorum_take_blocked, variants=["manual_dns"])
def _take_blocked_manual_dns(s: Shown) -> str:
    return quorum_manual_dns(_s(s, "peer"), _s(s, "me"), _s(s, "since"), _i(s, "no"), _i(s, "voters"),
                             bool(s.fields["linked"]), tz=s.tz)


# ── голосование и кворум ────────────────────────────────────────────────────

@template(ev.evt_reserveQuorum_enabled, roles=["admin"])
def _enabled(s: Shown) -> str:
    gateways = [str(g["name"]) for g in cast(Iterable[Mapping[str, object]], s.fields["gateways"])]
    return quorum_enabled(_s(s, "peer"), gateways, _s(s, "me"))


@template(ev.evt_reserveQuorum_enabled, roles=["peer_admin"])
def _enabled_peer(s: Shown) -> str:
    return quorum_enabled_peer(_s(s, "me"))


@template(ev.evt_reserveQuorum_fenced)
def _fenced(s: Shown) -> str:
    return quorum_fenced(_s(s, "server"), _i(s, "yes"), _i(s, "voters"), _s(s, "since"), tz=s.tz)


@template(ev.evt_reserveQuorum_unfenced)
def _unfenced(s: Shown) -> str:
    return quorum_unfenced(_s(s, "server"), _i(s, "yes"), _i(s, "voters"))


# ── ничья ───────────────────────────────────────────────────────────────────

@template(ev.evt_reserveQuorum_tie, variants=["candidate"], roles=["admin"])
def _tie_candidate(s: Shown) -> str:
    return quorum_tie_candidate(_s(s, "peer"), _s(s, "since"), _names(s, "see"), _names(s, "no"), _info(s),
                                _s(s, "info_by"), bool(s.fields["peer_told"]), tz=s.tz)


@template(ev.evt_reserveQuorum_tie, variants=["candidate"], roles=["peer_admin"])
def _tie_peer(s: Shown) -> str:
    return quorum_tie_peer(_s(s, "peer"), _s(s, "since"), _names(s, "see"), _names(s, "no"), _info(s),
                           _s(s, "info_by"), tz=s.tz)


@template(ev.evt_reserveQuorum_tie, variants=["leader"])
def _tie_leader(s: Shown) -> str:
    # справка лидера — своя: чьих слов она, не говорится
    return quorum_tie_leader(_s(s, "me"), _s(s, "peer"), _s(s, "since"), _names(s, "see"), _names(s, "no"), _info(s),
                             tz=s.tz)


def _tie_over(outcome: str) -> Callable[[Shown], str]:
    def text(s: Shown) -> str:
        # «сюда» у переезда — со стороны кандидата; лидер говорит о себе (`mine`) — без «сюда»
        return quorum_tie_over(_s(s, "server"), _i(s, "yes"), _i(s, "voters"), outcome, mine=bool(s.get("mine")))
    return text


for _outcome in ("moved", "stayed", "fenced"):
    template(ev.evt_reserveQuorum_tie_over, variants=[_outcome])(_tie_over(_outcome))

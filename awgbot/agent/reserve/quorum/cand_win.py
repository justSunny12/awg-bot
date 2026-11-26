"""cand_win.py — окно аварийного кода автомата `quorum_cand`: предусловия, счёт попыток, открытие и закрытие окна с
событиями о них. Чистые функции над данными строки и снимком фактов; правила окна — `cand_code.py`.

Кому сказано об открытии, окно помнит (`CodeWin.told`): закрытие говорится только тем, кому говорилось открытие.
Эпизод окна — момент, с которого его считают (`since` первого открытия): повторное открытие в том же эпизоде своему
администратору запрос не повторяет, администратору второго сервера — повторяет (код снова нужен от него).
"""
from __future__ import annotations

from dataclasses import replace
from typing import Final

from awgbot.agent.quorum.model import Timing, threshold
from awgbot.agent.reserve.fsm.table import Emit
from awgbot.agent.reserve.quorum import cand_moves as m
from awgbot.agent.reserve.quorum.cand_model import CODE_WINDOW_S, CandData, CandFacts, CandTick, CodeClosed, CodeWin
from awgbot.agent.reserve.res.model import CodeBy
from awgbot.proto.types import Moment

CODE_NEEDED: Final = "evt_reserveQuorum_code_needed"
CODE_SHUT: Final = "evt_reserveQuorum_code_window_closed"
CODE_BAD: Final = "evt_reserveQuorum_code_wrong"
CODE_FAILED: Final = "evt_reserveQuorum_code_open_failed"
ZONE_FREE: Final = ("idle", "relaying")
SAID_SHUT: Final = ("taken", "link", "seen", "quorum")   # закрытия, о которых говорится: остальные — ход самого окна


# ── охраны ───────────────────────────────────────────────────────────────────
def live(tries: tuple[Moment, ...], now: Moment) -> tuple[Moment, ...]:
    """Попытки в окне счёта: ровно на его краю попытка уже не в счёт."""
    return tuple(at for at in tries if m.secs(now, at) < CODE_WINDOW_S)


def zone_free(x: CandFacts) -> bool:
    return x.inn.state in ZONE_FREE


def can_open(d: CandData, x: CandFacts) -> bool:
    return not d.code.open and not d.code.pending and zone_free(x)


def tie_told(d: CandData) -> bool:
    return d.tie is not None and d.tie.told


def reach(x: CandFacts) -> bool:
    """Администратору второго сервера можно сказать отдельно: он известен, открывал бота этого сервера, и это не тот
    же человек, что ведёт оба сервера."""
    return x.peer_admin and x.peer_admin_open and not (x.peer_admin and x.same_admin)


def maj(t: CandTick, x: CandFacts) -> bool:
    """«Нет» набрало большинство — счётом, а не сроком; один голосующий большинства не даёт."""
    return x.v >= 2 and len(t.tally.no) >= threshold(x.v)


def want(t: CandTick, x: CandFacts) -> bool:
    """Код нужен вне решения: сам не вижу, никто не видит, большинства «нет» нет, зона свободна."""
    return x.own == "uns" and not t.tally.yes and not maj(t, x) and zone_free(x)


def normal(x: CandFacts) -> bool:
    """Кворум её линии работает: окну по линку места нет."""
    return x.active and not x.off and not x.blind


def code_ok(x: CandFacts) -> bool:
    # закрытое окно — не запрет открыть его
    return x.code_block in (None, "code_closed")


def link_ok(x: CandFacts) -> bool:
    """Запасному окну по линку ящик кода и запись вручную не мешают, а пакет нужен."""
    return x.code_block in (None, "code_closed", "manual_dns") or (x.code_block == "no_data" and x.pkg)


def link_off(x: CandFacts) -> str:
    """Почему её кворум не решает — полем события окна по линку."""
    if x.off:
        return x.off[0].code
    return "blind" if x.blind else "other"


def up_s(x: CandFacts) -> int:
    return (x.timing or Timing()).up_s


# ── открытие и закрытие ──────────────────────────────────────────────────────
def need(x: CandFacts, since: Moment, n: int, v: int, off: str | None = None) -> dict[str, object]:
    """Поля запроса кода. Причина: кворум её линии не решает — `off`; голосует один — `alone`; голосов мало —
    `short`."""
    reason = "off" if off is not None or v == 0 else "alone" if v < 2 else "short"
    return {"peer": x.peer, "me": m.me_name(x), "since": since, "no": n, "voters": v,
            "threshold": threshold(v) if v else 0, "reason": reason, "off": off}


def opened(d: CandData, x: CandFacts, now: Moment, *, by: CodeBy, since: Moment, n: int, v: int,
           off: str | None = None) -> tuple[CodeWin, tuple[Emit, ...]]:
    """Открыть окно: новое состояние окна и события запроса кода."""
    fields = need(x, since, n, v, off)
    tries = live(d.code.tries, now)
    same = x.peer_admin and x.same_admin
    far = reach(x)
    both = m.emit(CODE_NEEDED, "at_reserve_same", **fields, peer_told=True)
    theirs = m.emit(CODE_NEEDED, "at_primary", **fields)
    if d.code.episode == since:
        # администратор второго сервера открыл бота уже после первого открытия — ему говорится сейчас
        told = d.code.told or far
        win = replace(d.code, open=True, by=by, told=told, closed=None, closed_at=None, tries=tries)
        if told and same:
            return win, (both,)
        return win, ((theirs,) if told and far else ())
    win = CodeWin(open=True, since=since, episode=since, by=by, told=same or far, tries=tries)
    if same:
        return win, (both,)
    mine = m.emit(CODE_NEEDED, "at_reserve", **fields, peer_told=far, same_admin=False)
    return win, ((mine, theirs) if far else (mine,))


def closed(d: CandData, x: CandFacts, now: Moment, why: CodeClosed, *,
           quiet: bool = False) -> tuple[CodeWin, tuple[Emit, ...]]:
    """Закрыть окно: эпизод и «сказано» целы — повторное открытие читает их."""
    win = replace(d.code, open=False, closed=why, closed_at=now, tries=live(d.code.tries, now))
    if d.code.told and x.peer_admin and not quiet and why in SAID_SHUT:
        return win, (m.emit(CODE_SHUT, why, peer=x.peer, me=x.me),)
    return win, ()


__all__ = ["CODE_BAD", "CODE_FAILED", "CODE_NEEDED", "CODE_SHUT", "ZONE_FREE", "can_open", "closed", "code_ok", "link_off",
           "link_ok", "live", "maj", "need", "normal", "opened", "reach", "tie_told", "up_s", "want", "zone_free"]

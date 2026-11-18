"""record.py — запись пробы: её виды для договора, закрытие с событием итога, занятая и брошенная запись.

Закрывает запись тот, кто узнал итог (операция, постановка таблицы, такт), — и тем же шагом выпускает
событие итога: «подтверждено» (`evt_firewall_change_confirmed`) или «не применено» (`evt_firewall_rolled_back`
вариантом `expired`, `cut`, `cancelled`). Вызывающий держит замок записи.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Final, Literal, cast

from awgbot.agent.firewall._core import Core
from awgbot.agent.firewall.model import By, Channel, Outcome, Trial, TrialEnd, TrialKind
from awgbot.agent.firewall.store import Rec
from awgbot.agent.kernel.clock import STORE_TZ
from awgbot.proto import events as ev
from awgbot.proto.types import Moment

CONFIRMED: Final = "confirmed"
ROLLED: Final = "rolled"
EXPIRED: Final = "expired"
CUT: Final = "cut"
CONFIRMING: Final = "confirming"
STARTING: Final = "starting"                             # запись занята началом пробы, пробная таблица ещё не встала
START_GRACE_S: Final = 20                                # столько занятая запись без пробы в ядре — идущий старт
SLACK_S: Final = 2                                       # проба, снятая за столько до срока, — «срок вышел»

_VARIANT: Final[dict[str, Literal["expired", "cut", "cancelled"]]] = {EXPIRED: "expired", CUT: "cut",
                                                                      ROLLED: "cancelled"}


def by_rec(by: By) -> dict[str, str]:
    out: dict[str, str] = {"channel": str(by.channel)}
    if by.user:
        out["user"] = by.user
    return out


def _by(raw: object) -> By:
    d = raw if isinstance(raw, dict) else {}
    channel: Channel = "chat" if d.get("channel") == "chat" else "terminal"
    return By(channel=channel, user=str(d.get("user") or "")[:32])


def _kind(rec: Rec) -> TrialKind:
    if rec.get("kind") in ("on", "list"):
        return cast(TrialKind, rec["kind"])
    return "on" if rec.get("was") is None else "list"


def _list(raw: object) -> list[str] | None:
    return [str(x) for x in raw] if isinstance(raw, list) else None


def moment(epoch: float) -> Moment:
    """Секунды эпохи записи — моментом в поясе хранения."""
    return Moment(datetime.fromtimestamp(float(epoch), STORE_TZ).isoformat(timespec="seconds"))


def trial_of(rec: Rec) -> Trial:
    return Trial(id=int(rec["id"]), kind=_kind(rec), allow=_list(rec.get("allow")) or [], was=_list(rec.get("was")),
                 seconds=int(rec.get("seconds") or 0), until=moment(float(rec.get("until") or 0)),
                 by=_by(rec.get("by")))


def end_of(rec: Rec) -> TrialEnd:
    ended_by = rec.get("ended_by")
    outcome = str(rec.get("outcome") or CUT)
    return TrialEnd(id=int(rec["id"]),
                    outcome=cast(Outcome, outcome if outcome in (CONFIRMED, ROLLED, EXPIRED, CUT) else CUT),
                    kind=_kind(rec), allow=_list(rec.get("allow")) or [], was=_list(rec.get("was")),
                    now=_list(rec.get("now")), by=_by(rec.get("by")),
                    ended_by=_by(ended_by) if ended_by else None, until=moment(float(rec.get("until") or 0)))


def starting(rec: Rec | None) -> bool:
    return rec is not None and rec.get("phase") == STARTING


def live(c: Core) -> Rec | None:
    """Запись идущей пробы; занятая началом (пробная таблица ещё не встала) — не проба."""
    rec = c.store.trial()
    return None if starting(rec) else rec


def abandoned(c: Core, rec: Rec) -> bool:
    """Занятая запись, чей старт не дошёл до пробной таблицы и уже не дойдёт (процесс упал)."""
    return starting(rec) and c.epoch() - float(rec.get("at") or 0) > START_GRACE_S


def drop_claim(c: Core, tid: int) -> None:
    """Убрать занятую запись `tid`, если она ещё занята этим стартом: пробы не было — итога нет."""
    with c.store.tx(immediate=True):
        cur = c.store.trial()
        if cur is not None and int(cur["id"]) == tid and starting(cur):
            c.store.trial_put(None)


def own(c: Core, rec: Rec) -> bool:
    """Подтверждение было начато, и настройки уже его: фильтр включён со списком пробы."""
    return bool(rec.get("phase") == CONFIRMING and c.enabled() and c.allow() == list(rec.get("allow") or []))


def by_term(c: Core, rec: Rec) -> str:
    """Проба снята без подтверждения: по сроку или раньше него."""
    return EXPIRED if c.epoch() >= float(rec.get("until") or 0) - SLACK_S else CUT


def ended(c: Core, rec: Rec) -> str:
    """Проба кончилась без этого модуля: подтверждение было начато и настройки уже её — подтверждена
    (процесс упал между настройкой и постановкой; таблицу по настройкам доставит сверка); иначе — по сроку
    или раньше него."""
    return CONFIRMED if own(c, rec) else by_term(c, rec)


def close(c: Core, rec: Rec, outcome: str, by: By | None = None, *, off: bool = False) -> TrialEnd:
    """Закрыть запись и выпустить событие итога (вызывающий держит замок записи). `now` — что действует по
    настройкам на этот момент: пробу могло снять действие, само сменившее фильтр. `off` — пробу сняло
    выключение фильтра: фильтр выключается, вход снаружи после неё открыт со всех адресов."""
    done: Rec = {k: v for k, v in rec.items() if k not in ("phase", "at")}
    if by is not None:
        done["ended_by"] = by_rec(by)
    if off:
        done["off"] = True
    done["now"] = None if off or not c.enabled() else c.allow()
    done["outcome"] = outcome
    c.store.last_put(done)
    c.store.trial_put(None)
    _say(c, done)
    return end_of(done)


def _say(c: Core, done: Rec) -> None:
    tid = int(done["id"])
    fields: dict[str, Any]
    if done.get("outcome") == CONFIRMED:
        by = _by(done.get("by"))
        fields = {"trial": tid, "allow": [str(a) for a in done.get("allow") or []], "by_channel": by.channel}
        if done.get("was") is not None:
            fields["was"] = [str(a) for a in done["was"]]
        if by.user:
            fields["by_user"] = by.user
        c.events.emit(ev.evt_firewall_change_confirmed, "", fields)
        return
    fields = {"trial": tid}
    back = done.get("now")
    if back:
        fields["returned"] = [str(a) for a in back]
    ended_by = done.get("ended_by")
    if isinstance(ended_by, dict) and ended_by.get("channel"):
        fields["ended_by"] = _by(ended_by).channel
    c.events.emit(ev.evt_firewall_rolled_back, _VARIANT.get(str(done.get("outcome")), "cut"), fields)


__all__ = ["CONFIRMED", "CONFIRMING", "CUT", "EXPIRED", "ROLLED", "STARTING", "abandoned", "by_rec", "by_term",
           "close", "drop_claim", "end_of", "ended", "live", "moment", "own", "starting", "trial_of"]

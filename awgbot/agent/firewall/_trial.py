"""_trial.py — политика пробы фильтра входа.

Пока проба идёт, настройки не меняются: «фильтр включён» и новый список лежат
только в записи о пробе, а в ядре стоит пробная таблица на срок (срок держит
служба хоста и по нему сама возвращает принятую). Исходов четыре, и у каждого
один конец — записи об идущей пробе больше нет:

  confirmed  человек подтвердил, пока проба шла: настройки записаны, таблица
             стала принятой
  rolled     человек сказал «откатить сейчас» или выключил фильтр: проба снята,
             настройки прежние; в итоге — кто снял (`ended_by`)
  expired    срок вышел без подтверждения: служба хоста вернула принятую сама
  cut        принятая таблица сменилась по другой причине, и проба снята
             вместе с этим: фильтр не включён, пробовать надо заново

Подтверждение пишет в запись отметку `phase: "confirming"` ДО записи настроек:
после неё любая постановка, снявшая пробу (своя, наблюдателя настроек в
соседнем потоке, сверка после падения процесса), закрывает запись итогом
«подтверждена», а не «оборвана».
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Final, cast

from awgbot.agent.firewall import _put
from awgbot.agent.firewall._ports import Refused
from awgbot.agent.firewall.model import (NOT_ACCEPTED, TRIAL_GONE, TRIAL_RUNNING, By, Channel, Outcome, RolledBack,
                                         Trial, TrialEnd, TrialKind)
from awgbot.agent.firewall.store import Rec
from awgbot.proto.errors import ApiError

if TYPE_CHECKING:
    from awgbot.agent.firewall.ops import Firewall

CONFIRMED: Final = "confirmed"
ROLLED: Final = "rolled"
EXPIRED: Final = "expired"
CUT: Final = "cut"
CONFIRMING: Final = "confirming"
SLACK_S: Final = 2                                       # проба, снятая за столько до срока, — «срок вышел»

# канал действия в записи — словами прежних сборок: их читают и прежние тексты итога
_STORED: Final[dict[Channel, str]] = {"terminal": "ssh", "chat": "bot", "api": "api"}
_CHANNEL: Final[dict[str, Channel]] = {v: k for k, v in _STORED.items()}


def by_rec(by: By) -> dict[str, str]:
    out = {"channel": _STORED[by.channel]}
    if by.user:
        out["user"] = by.user
    return out


def _by(raw: object) -> By:
    d = raw if isinstance(raw, dict) else {}
    return By(channel=_CHANNEL.get(str(d.get("channel") or ""), "terminal"), user=str(d.get("user") or "")[:32])


def _kind(rec: Rec) -> TrialKind:
    if rec.get("kind") in ("on", "list"):
        return cast(TrialKind, rec["kind"])
    return "on" if rec.get("was") is None else "list"


def _list(raw: object) -> list[str] | None:
    return [str(x) for x in raw] if isinstance(raw, list) else None


def trial_of(fw: "Firewall", rec: Rec) -> Trial:
    until = datetime.fromtimestamp(float(rec.get("until") or 0), timezone.utc)
    return Trial(id=int(rec["id"]), kind=_kind(rec), allow=_list(rec.get("allow")) or [], was=_list(rec.get("was")),
                 seconds=int(rec.get("seconds") or 0), until=fw.clock.moment(until), by=_by(rec.get("by")),
                 msg=int(rec.get("msg") or 0))


def end_of(rec: Rec) -> TrialEnd:
    ended_by = rec.get("ended_by")
    return TrialEnd(id=int(rec["id"]), outcome=cast(Outcome, str(rec.get("outcome") or CUT)), kind=_kind(rec),
                    allow=_list(rec.get("allow")) or [], was=_list(rec.get("was")), now=_list(rec.get("now")),
                    by=_by(rec.get("by")), ended_by=_by(ended_by) if ended_by else None,
                    msg=int(rec.get("msg") or 0), told=bool(rec.get("told", True)))


def _epoch(fw: "Firewall") -> float:
    return fw.clock.now().timestamp()


def ended(fw: "Firewall", rec: Rec) -> str:
    """Проба кончилась без этого модуля. Подтверждение было начато и настройки
    уже её — подтверждена (процесс упал между настройкой и постановкой, срок
    вышел раньше повтора); иначе по сроку или раньше него."""
    if rec.get("phase") == CONFIRMING and fw.p.settings.enabled() \
            and fw.p.settings.allow() == list(rec.get("allow") or []):
        return CONFIRMED
    return EXPIRED if _epoch(fw) >= float(rec.get("until") or 0) - SLACK_S else CUT


def close(fw: "Firewall", rec: Rec, outcome: str, by: By | None = None) -> TrialEnd:
    """Закрыть запись (вызывающий держит замок записи). `now` — что действует
    по настройкам на этот момент: итог говорит «вернулось» по факту — пробу
    могло снять действие, само сменившее фильтр."""
    done = {k: v for k, v in rec.items() if k != "phase"}
    if by is not None:
        done["ended_by"] = by_rec(by)
    done["now"] = fw.p.settings.allow() if fw.p.settings.enabled() else None
    done["outcome"] = outcome
    done["told"] = False
    fw.store.last_put(done)
    fw.store.trial_put(None)
    return end_of(done)


def _left(fw: "Firewall") -> int:
    try:
        return int(fw.p.core.host_state().try_left)
    except Refused as e:
        raise fw.refusal(e) from None


def _try_end(fw: "Firewall") -> None:
    try:
        fw.p.core.host_try_end()
    except Refused as e:
        raise fw.refusal(e) from None


def _close_if_open(fw: "Firewall", trial: int, outcome: str, by: By | None = None) -> TrialEnd:
    """Закрыть пробу `trial`, если её ещё не закрыл другой; ответ — её итог."""
    with fw.store.tx(immediate=True):
        rec = fw.store.trial()
        if rec is not None and int(rec["id"]) == trial:
            return close(fw, rec, outcome, by)
        done = fw.store.last()
    if done is not None and int(done["id"]) == trial:
        return end_of(done)
    raise ApiError("failed", {"why": TRIAL_GONE})


def start(fw: "Firewall", allow: list[str], seconds: int, by: By) -> Trial:
    with fw.store.snapshot():
        rec = fw.store.trial()
    if rec is not None:
        if _left(fw) > 0:
            raise ApiError("failed", {"why": TRIAL_RUNNING})
        # прежняя кончилась, а запись осталась: закрывается здесь, её итог сообщит такт
        _close_if_open(fw, int(rec["id"]), ended(fw, rec))
    try:
        if not fw.p.core.host_state().accepted:
            fw.sync()                                    # пробе есть куда возвращаться
        base = fw.p.settings.allow()
        was = list(base) if fw.p.settings.enabled() else None
        fw.p.core.host_try(fw.spec(allow=allow, filter=True).host, int(seconds))
    except Refused as e:
        raise fw.refusal(e) from None
    with fw.store.tx(immediate=True):
        prev = fw.store.last()
        new: Rec = {"id": int((prev or {}).get("id") or 0) + 1, "until": _epoch(fw) + int(seconds),
                    "seconds": int(seconds), "allow": list(allow), "was": was, "base": list(base),
                    "kind": "on" if was is None else "list", "by": by_rec(by), "msg": 0}
        fw.store.trial_put(new)
    return trial_of(fw, new)


def attach(fw: "Firewall", trial: int, msg: int) -> bool:
    with fw.store.tx(immediate=True):
        rec = fw.store.trial()
        if rec is None or int(rec["id"]) != int(trial):
            return False
        fw.store.trial_put({**rec, "msg": int(msg or 0)})
    return True


def _gone(fw: "Firewall", trial: int) -> ApiError:
    """Пробы с этим номером нет; с номером закрытой — чем она кончилась."""
    done = fw.store.last()
    data: dict[str, object] = {"why": TRIAL_GONE}
    if trial and done is not None and int(done["id"]) == int(trial):
        data["outcome"] = str(done.get("outcome") or "")
    return ApiError("failed", data)


def confirm(fw: "Firewall", trial: int) -> TrialEnd:
    with fw.store.snapshot():
        rec = fw.store.trial()
        if rec is None or (trial and int(rec["id"]) != int(trial)):
            raise _gone(fw, trial)
    tid = int(rec["id"])
    if _left(fw) <= 0:
        return _close_if_open(fw, tid, ended(fw, rec))
    settings = fw.p.settings
    prev_allow, prev_enabled = settings.allow(), settings.enabled()
    if "base" in rec and prev_allow != list(rec.get("base") or []):
        # список в настройках за время пробы правили: таблицу это могло не задеть, и служба
        # хоста пробу не сняла, — но подтверждение записало бы список поверх той правки
        _try_end(fw)
        return _close_if_open(fw, tid, CUT)
    with fw.store.tx(immediate=True):
        cur = fw.store.trial()
        if cur is None or int(cur["id"]) != tid:
            raise _gone(fw, tid)
        fw.store.trial_put({**cur, "phase": CONFIRMING})   # до настроек: постановка в окне — «подтверждена»
    settings.put(allow=list(rec.get("allow") or []), enabled=True)
    try:
        _put.put(fw, fw.spec().host)
        fw.p.core.host_try_end()                         # принятая совпала с пробной — постановка была пустой
    except Refused as e:
        # принятой таблица не стала — и настройки не должны говорить, что стала; проба идёт
        # дальше (срок у службы хоста): подтверждение можно повторить
        settings.put(allow=prev_allow, enabled=prev_enabled)
        with fw.store.tx(immediate=True):
            cur = fw.store.trial()
            if cur is not None and int(cur["id"]) == tid:
                fw.store.trial_put({k: v for k, v in cur.items() if k != "phase"})
        raise ApiError("failed", {"why": NOT_ACCEPTED, "name": e.name, "detail": e.detail or e.why}) from None
    return _close_if_open(fw, tid, CONFIRMED)


def rollback(fw: "Firewall", trial: int, by: By) -> RolledBack:
    with fw.store.snapshot():
        rec = fw.store.trial()
        if rec is None or (trial and int(rec["id"]) != int(trial)):
            done = fw.store.last()
            if done is not None and (not trial or int(done["id"]) == int(trial)):
                return RolledBack(end=end_of(done), fresh=False)   # кончилась раньше: ничего не откатывается
            raise ApiError("failed", {"why": TRIAL_GONE})
    tid = int(rec["id"])
    if _left(fw) <= 0:
        return RolledBack(end=_close_if_open(fw, tid, ended(fw, rec)), fresh=True)
    _try_end(fw)
    return RolledBack(end=_close_if_open(fw, tid, ROLLED, by), fresh=True)


def cancel(fw: "Firewall", by: By) -> TrialEnd | None:
    """Снять идущую пробу, потому что фильтр выключают целиком; пробы нет — `None`."""
    with fw.store.snapshot():
        rec = fw.store.trial()
    if rec is None:
        return None
    tid = int(rec["id"])
    if _left(fw) <= 0:
        # срок уже вышел, такт об этом ещё не сказал: исход — по факту, но назван и тот, кто выключил
        return _close_if_open(fw, tid, ended(fw, rec), by)
    _try_end(fw)
    return _close_if_open(fw, tid, ROLLED, by)


def tick(fw: "Firewall") -> list[TrialEnd]:
    with fw.store.snapshot():
        rec = fw.store.trial()
    if rec is not None:
        try:
            left = int(fw.p.core.host_state().try_left)
        except Refused:
            left = 1                                     # не узнать — не «кончилась»: решит следующий такт
        if left <= 0:
            _close_if_open(fw, int(rec["id"]), ended(fw, rec))
    with fw.store.snapshot():
        done = fw.store.last()
    return [end_of(done)] if done is not None and not done.get("told", True) else []


def told(fw: "Firewall", trial: int) -> bool:
    with fw.store.tx(immediate=True):
        done = fw.store.last()
        if done is None or int(done["id"]) != int(trial) or done.get("told", True):
            return False
        fw.store.last_put({**done, "told": True})
    return True

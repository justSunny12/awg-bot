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
«подтверждена», а не «оборвана»; повтор подтверждения после падения идёт
сразу к постановке; откат и выключение возвращают настройки к прежним.

Кто сообщает итог. Итог, который операция вернула вызывающему (подтверждение,
откат, выключение), сообщает вызывающий: запись закрывается с `told = true`.
Итог, который узнала постановка, такт или начало следующей пробы, не получил
никто: запись закрывается с `told = false`, и такт отдаёт его, пока его не
назовут доставленным. Неотданные итоги прежних проб не затираются следующей:
они едут в записи последней (`untold`).
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Callable, Final, cast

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
UNTOLD_KEEP: Final = 4                                   # сколько неотданных итогов прежних проб держать

# канал действия в записи — словами прежних сборок: их читают и прежние тексты итога
_STORED: Final[dict[Channel, str]] = {"terminal": "ssh", "chat": "bot", "api": "api"}
_CHANNEL: Final[dict[str, Channel]] = {v: k for k, v in _STORED.items()}

Judge = Callable[[Rec], str]                             # итог по свежей записи — под замком записи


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


def _own(fw: "Firewall", rec: Rec) -> bool:
    """Подтверждение было начато, и настройки уже его: фильтр включён со списком пробы."""
    return bool(rec.get("phase") == CONFIRMING and fw.p.settings.enabled()
                and fw.p.settings.allow() == list(rec.get("allow") or []))


def by_term(fw: "Firewall", rec: Rec) -> str:
    """Проба снята без подтверждения: по сроку или раньше него."""
    return EXPIRED if _epoch(fw) >= float(rec.get("until") or 0) - SLACK_S else CUT


def ended(fw: "Firewall", rec: Rec) -> str:
    """Проба кончилась без этого модуля. Подтверждение было начато и настройки
    уже её — подтверждена (процесс упал между настройкой и постановкой, срок
    вышел раньше повтора): настройки — правда, таблицу по ним доставит сверка.
    Иначе — по сроку или раньше него."""
    return CONFIRMED if _own(fw, rec) else by_term(fw, rec)


def _untold_of(done: Rec | None) -> list[Rec]:
    """Неотданные итоги прежних проб, которые несёт запись последней."""
    if done is None:
        return []
    return [e for e in done.get("untold") or [] if isinstance(e, dict) and e.get("id")]


def close(fw: "Firewall", rec: Rec, outcome: str, by: By | None = None, *, told: bool = False) -> TrialEnd:
    """Закрыть запись (вызывающий держит замок записи). `now` — что действует
    по настройкам на этот момент: итог говорит «вернулось» по факту — пробу
    могло снять действие, само сменившее фильтр. `told` — итог уходит
    вызывающему в ответе, сообщит он сам."""
    done = {k: v for k, v in rec.items() if k != "phase"}
    if by is not None:
        done["ended_by"] = by_rec(by)
    done["now"] = fw.p.settings.allow() if fw.p.settings.enabled() else None
    done["outcome"] = outcome
    done["told"] = bool(told)
    old = fw.store.last()
    untold = _untold_of(old)
    if old is not None and not old.get("told", True):
        untold.append({k: v for k, v in old.items() if k != "untold"})   # неотданный итог прошлой не затирается
    if untold:
        done["untold"] = untold[-UNTOLD_KEEP:]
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


def _take(fw: "Firewall", trial: int, outcome: str | Judge, by: By | None = None) -> tuple[TrialEnd, bool]:
    """Итог пробы `trial` — вызывающему: (итог, `fresh` — сообщить его должен он).
    Запись открыта — закрывается здесь (итог считается под замком, по свежей
    записи) с `told = true`. Уже закрыта другим — её итог; он ещё не отдан —
    отдаётся этим ответом и помечается отданным."""
    with fw.store.tx(immediate=True):
        rec = fw.store.trial()
        if rec is not None and int(rec["id"]) == trial:
            what = outcome(rec) if callable(outcome) else outcome
            return close(fw, rec, what, by, told=True), True
        done = fw.store.last()
        if done is not None and int(done["id"]) == trial:
            fresh = not done.get("told", True)
            if fresh:
                fw.store.last_put({**done, "told": True})
            return end_of({**done, "told": True}), fresh
        for e in _untold_of(done):
            if done is not None and int(e["id"]) == trial:
                fw.store.last_put({**done, "untold": [x for x in _untold_of(done) if int(x["id"]) != trial]})
                return end_of({**e, "told": True}), True
    raise ApiError("failed", {"why": TRIAL_GONE})


def _close_untold(fw: "Firewall", trial: int, outcome: str | Judge) -> None:
    """Закрыть пробу `trial`, если её ещё не закрыл другой; итог не получает никто — его отдаст такт."""
    with fw.store.tx(immediate=True):
        rec = fw.store.trial()
        if rec is not None and int(rec["id"]) == trial:
            close(fw, rec, outcome(rec) if callable(outcome) else outcome)


def start(fw: "Firewall", allow: list[str], seconds: int, by: By) -> Trial:
    with fw.store.snapshot():
        rec = fw.store.trial()
    if rec is not None:
        if _left(fw) > 0:
            raise ApiError("failed", {"why": TRIAL_RUNNING})
        # прежняя кончилась, а запись осталась: закрывается здесь, её итог отдаст такт
        _close_untold(fw, int(rec["id"]), lambda r: ended(fw, r))
    try:
        st = fw.p.core.host_state()
        if int(st.try_left) > 0:
            # проба в ядре без записи: её начал другой процесс, запись ещё не легла — вторая
            # постановка молча подменила бы его таблицу
            raise ApiError("failed", {"why": TRIAL_RUNNING})
        if not st.accepted:
            fw.sync()                                    # пробе есть куда возвращаться
        base = fw.p.settings.allow()
        was = list(base) if fw.p.settings.enabled() else None
        fw.p.core.host_try(fw.spec(allow=allow, filter=True).host, int(seconds))
    except Refused as e:
        raise fw.refusal(e) from None
    with fw.store.tx(immediate=True):
        if fw.store.trial() is not None:
            raise ApiError("failed", {"why": TRIAL_RUNNING})   # запись другого легла, пока шла постановка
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


def _before(rec: Rec) -> tuple[list[str], bool]:
    """Настройки до пробы по её записи: список и был ли включён фильтр."""
    return list(rec.get("base") or rec.get("was") or []), rec.get("was") is not None


def _unconfirm(fw: "Firewall", rec: Rec) -> None:
    """Подтверждение было начато и настройки уже его, а пробу снимают без
    подтверждения (откат, выключение): настройки — к тем, что были до пробы,
    иначе «отменена» говорилось бы при включённом фильтре."""
    if _own(fw, rec):
        allow, enabled = _before(rec)
        fw.p.settings.put(allow=allow, enabled=enabled)


def confirm(fw: "Firewall", trial: int) -> TrialEnd:
    with fw.store.snapshot():
        rec = fw.store.trial()
        if rec is None or (trial and int(rec["id"]) != int(trial)):
            raise _gone(fw, trial)
    tid = int(rec["id"])
    if _left(fw) <= 0:
        return _take(fw, tid, lambda r: ended(fw, r))[0]
    settings = fw.p.settings
    if _own(fw, rec):
        # повтор после падения между настройкой и постановкой: настройки уже записаны —
        # сразу к постановке; прежние значения — из записи пробы
        prev_allow, prev_enabled = _before(rec)
    else:
        prev_allow, prev_enabled = settings.allow(), settings.enabled()
        if "base" in rec and prev_allow != list(rec.get("base") or []):
            # список в настройках за время пробы правили: таблицу это могло не задеть, и служба
            # хоста пробу не сняла, — но подтверждение записало бы список поверх той правки
            _try_end(fw)
            return _take(fw, tid, CUT)[0]
        with fw.store.tx(immediate=True):
            cur = fw.store.trial()
            if cur is None or int(cur["id"]) != tid:
                raise _gone(fw, tid)
            fw.store.trial_put({**cur, "phase": CONFIRMING})   # до настроек: постановка в окне — «подтверждена»
        settings.put(allow=list(rec.get("allow") or []), enabled=True)
    try:
        _put.put(fw, fw.spec().host)
    except Refused as e:
        with fw.store.tx(immediate=True):
            cur = fw.store.trial()
            mine = cur is not None and int(cur["id"]) == tid
        if not mine:
            # запись уже закрыл другой (постановка наблюдателя настроек, такт на сроке) — по отметке,
            # итогом «подтверждена»: настройки остаются её, таблицу доставит сверка
            return _take(fw, tid, CONFIRMED)[0]
        # принятой таблица не стала — и настройки не должны говорить, что стала (сначала они, потом
        # отметка: закрывающий в этом окне не сочтёт пробу подтверждённой); проба идёт дальше
        # (срок у службы хоста): подтверждение можно повторить
        settings.put(allow=prev_allow, enabled=prev_enabled)
        with fw.store.tx(immediate=True):
            cur = fw.store.trial()
            if cur is not None and int(cur["id"]) == tid:
                fw.store.trial_put({k: v for k, v in cur.items() if k != "phase"})
        raise ApiError("failed", {"why": NOT_ACCEPTED, "code": e.code, "host_why": e.why, "detail": e.detail,
                                  "op": e.op}) from None
    try:
        fw.p.core.host_try_end()                         # принятая совпала с пробной — постановка была пустой
    except Refused:
        pass                                             # таблица уже принята: пробу снимет срок, итог тот же
    return _take(fw, tid, CONFIRMED)[0]


def rollback(fw: "Firewall", trial: int, by: By) -> RolledBack:
    closed = 0
    with fw.store.snapshot():
        rec = fw.store.trial()
        if rec is None or (trial and int(rec["id"]) != int(trial)):
            done = fw.store.last()
            if done is None or (trial and int(done["id"]) != int(trial)):
                raise ApiError("failed", {"why": TRIAL_GONE})
            closed = int(done["id"])
    if closed:
        # кончилась раньше: ничего не откатывается — её итог; его ещё никто не получил
        # (закрыла постановка или такт не успел) — он отдаётся этим ответом
        end, fresh = _take(fw, closed, CUT)
        return RolledBack(end=end, fresh=fresh)
    assert rec is not None
    tid = int(rec["id"])
    if _left(fw) <= 0:
        end, fresh = _take(fw, tid, lambda r: ended(fw, r))
        return RolledBack(end=end, fresh=fresh)
    _unconfirm(fw, rec)
    _try_end(fw)
    end, fresh = _take(fw, tid, ROLLED, by)
    return RolledBack(end=end, fresh=fresh)


def cancel(fw: "Firewall", by: By) -> TrialEnd | None:
    """Снять идущую пробу, потому что фильтр выключают целиком; пробы нет — `None`."""
    with fw.store.snapshot():
        rec = fw.store.trial()
    if rec is None:
        return None
    tid = int(rec["id"])
    if _left(fw) <= 0:
        # срок уже вышел, такт об этом ещё не сказал: исход — по факту, но назван и тот, кто выключил
        return _take(fw, tid, lambda r: ended(fw, r), by)[0]
    _unconfirm(fw, rec)
    _try_end(fw)
    return _take(fw, tid, ROLLED, by)[0]


def tick(fw: "Firewall") -> list[TrialEnd]:
    with fw.store.snapshot():
        rec = fw.store.trial()
    if rec is not None:
        try:
            left = int(fw.p.core.host_state().try_left)
        except Refused:
            left = 1                                     # не узнать — не «кончилась»: решит следующий такт
        if left <= 0:
            _close_untold(fw, int(rec["id"]), lambda r: ended(fw, r))
    with fw.store.snapshot():
        done = fw.store.last()
    if done is None:
        return []
    out = [end_of({**e, "told": False}) for e in _untold_of(done)]
    if not done.get("told", True):
        out.append(end_of(done))
    return out


def told(fw: "Firewall", trial: int) -> bool:
    with fw.store.tx(immediate=True):
        done = fw.store.last()
        if done is None:
            return False
        if int(done["id"]) == int(trial):
            if done.get("told", True):
                return False
            fw.store.last_put({**done, "told": True})
            return True
        rest = [e for e in _untold_of(done) if int(e["id"]) != int(trial)]
        if len(rest) == len(_untold_of(done)):
            return False
        fw.store.last_put({**done, "untold": rest})
    return True

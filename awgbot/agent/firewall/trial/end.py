"""end.py — конец пробы рукой: подтверждение, «откатить сейчас», снятие выключением фильтра.

Подтверждение пишет в запись отметку `phase: "confirming"` ДО записи настроек: после неё любая постановка,
снявшая пробу (своя, соседнего процесса, сверка после падения), закрывает запись итогом «подтверждена», а
не «оборвана»; повтор подтверждения после падения идёт сразу к постановке; откат и выключение возвращают
настройки к прежним. Номер пробы обязателен: чужая кнопка идущую пробу не трогает.

Срок вышел, а принятая таблица в ядро не вернулась, — сначала она (`fw.host_try_end`): итог говорит
«возвращено прежнее», и это должно быть правдой. Не вернулась — отказ службы хоста, запись живёт.
"""
from __future__ import annotations

from typing import Callable, Union

from awgbot.agent.firewall import put as fw_put
from awgbot.agent.firewall._core import Core, failed
from awgbot.agent.firewall.model import NOT_ACCEPTED, TRIAL_GONE, By, TrialEnd
from awgbot.agent.firewall.store import Rec
from awgbot.agent.firewall.trial import record
from awgbot.agent.kernel.host import HostRefused
from awgbot.proto.errors import ApiError

Judge = Callable[[Rec], str]                             # итог по свежей записи — под замком записи


def left(c: Core) -> int:
    """Секунд до конца пробы (по службе хоста); кончилась без возврата принятой — сначала возврат."""
    st = c.host.state()
    n = int(st.try_left)
    if n <= 0 and st.try_over:
        c.host.try_end()
    return n


def take(c: Core, trial: int, outcome: Union[str, Judge], by: By | None = None, *, off: bool = False) -> TrialEnd:
    """Итог пробы `trial`: запись открыта — закрывается здесь (итог считается под замком, по свежей
    записи); уже закрыта другим — её итог."""
    with c.store.tx(immediate=True):
        rec = c.store.trial()
        if rec is not None and int(rec["id"]) == trial and not record.starting(rec):
            what = outcome(rec) if callable(outcome) else outcome
            return record.close(c, rec, what, by, off=off)
        done = c.store.last()
        if done is not None and int(done["id"]) == trial:
            return record.end_of(done)
    raise failed(TRIAL_GONE)


def gone(c: Core, trial: int) -> ApiError:
    """Пробы с этим номером нет; с номером закрытой — чем она кончилась."""
    done = c.store.last()
    data: dict[str, object] = {}
    if done is not None and int(done["id"]) == int(trial):
        data["outcome"] = str(done.get("outcome") or "")
    return failed(TRIAL_GONE, **data)


def _before(rec: Rec) -> tuple[list[str], bool]:
    """Настройки до пробы по её записи: список и был ли включён фильтр."""
    return list(rec.get("base") or rec.get("was") or []), rec.get("was") is not None


def _unconfirm(c: Core, rec: Rec) -> None:
    """Подтверждение было начато и настройки уже его, а пробу снимают без подтверждения: настройки — к тем,
    что были до пробы (иначе «отменена» говорилась бы при включённом фильтре)."""
    if record.own(c, rec):
        allow, enabled = _before(rec)
        c.put(allow=allow, enabled=enabled)


def _yield_settings(c: Core, rec: Rec, done: Rec, prev_allow: list[str], prev_enabled: bool) -> None:
    """Пробу в окне подтверждения снял сосед (откат, выключение), не видевший настроек подтверждения: если
    в настройках всё ещё оно — вернуть прежние; пробу сняло выключение фильтра — выключенным."""
    if c.enabled() and c.allow() == list(rec.get("allow") or []):
        c.put(allow=prev_allow, enabled=False if done.get("off") else prev_enabled)


def confirm(c: Core, trial: int) -> TrialEnd:
    with c.store.snapshot():
        rec = record.live(c)
        if rec is None or int(rec["id"]) != int(trial):
            raise gone(c, trial)
    tid = int(rec["id"])
    if left(c) <= 0:
        return take(c, tid, lambda r: record.ended(c, r))
    if record.own(c, rec):
        # повтор после падения между настройкой и постановкой: настройки уже записаны — сразу к постановке
        prev_allow, prev_enabled = _before(rec)
    else:
        prev_allow, prev_enabled = c.allow(), c.enabled()
        if "base" in rec and prev_allow != list(rec.get("base") or []):
            # список в настройках за время пробы правили: подтверждение записало бы список поверх той правки
            c.host.try_end()
            return take(c, tid, record.CUT)
        with c.store.tx(immediate=True):
            cur = c.store.trial()
            if cur is None or int(cur["id"]) != tid:
                raise gone(c, tid)
            c.store.trial_put({**cur, "phase": record.CONFIRMING})   # до настроек: постановка в окне — «подтверждена»
        c.put(allow=list(rec.get("allow") or []), enabled=True)
        # между отметкой и настройками сосед мог снять пробу: настроек подтверждения он не видел и их не
        # возвращал — настройки назад и её итог
        with c.store.tx(immediate=True):
            cur = c.store.trial()
            done = c.store.last() if cur is None or int(cur["id"]) != tid else None
        if done is not None and int(done.get("id") or 0) == tid and done.get("outcome") != record.CONFIRMED:
            _yield_settings(c, rec, done, prev_allow, prev_enabled)
            return take(c, tid, record.CONFIRMED)
    try:
        fw_put.put(c, c.spec().host)
    except HostRefused as e:
        with c.store.tx(immediate=True):
            cur = c.store.trial()
            mine = cur is not None and int(cur["id"]) == tid
        if not mine:
            # запись уже закрыл другой (постановка соседа, такт на сроке) — по отметке, итогом «подтверждена»
            return take(c, tid, record.CONFIRMED)
        # принятой таблица не стала — и настройки не должны говорить, что стала (сначала они, потом отметка);
        # проба идёт дальше (срок у службы хоста): подтверждение можно повторить
        c.put(allow=prev_allow, enabled=prev_enabled)
        with c.store.tx(immediate=True):
            cur = c.store.trial()
            if cur is not None and int(cur["id"]) == tid:
                c.store.trial_put({k: v for k, v in cur.items() if k != "phase"})
        r = e.refusal
        raise failed(NOT_ACCEPTED, op=r.op, code=r.code, host_why=r.why, detail=r.detail) from None
    try:
        c.host.try_end()                                 # принятая совпала с пробной — постановка была пустой
    except HostRefused:
        pass                                             # таблица уже принята: пробу снимет срок, итог тот же
    end = take(c, tid, record.CONFIRMED)
    if end.outcome != record.CONFIRMED:
        # запись в окне постановки закрыл сосед не подтверждением: настройки — как он их оставил, принятая
        # таблица — по ним (отказ — не беда: вернёт сверка)
        with c.store.snapshot():
            done = c.store.last()
        if done is not None and int(done.get("id") or 0) == tid:
            _yield_settings(c, rec, done, prev_allow, prev_enabled)
        try:
            fw_put.put(c, c.spec().host)
        except HostRefused:
            pass
    return end


def rollback(c: Core, trial: int, by: By) -> TrialEnd:
    with c.store.snapshot():
        rec = record.live(c)
        done = c.store.last()
    if rec is None or int(rec["id"]) != int(trial):
        if done is not None and int(done["id"]) == int(trial):
            return record.end_of(done)                   # кончилась раньше: ничего не откатывается
        raise failed(TRIAL_GONE)
    tid = int(rec["id"])
    if left(c) <= 0:
        return take(c, tid, lambda r: record.ended(c, r))
    _unconfirm(c, rec)
    c.host.try_end()
    return take(c, tid, record.ROLLED, by)


def cancel(c: Core, by: By) -> TrialEnd | None:
    """Снять идущую пробу, потому что фильтр выключают целиком; пробы нет — `None`."""
    with c.store.snapshot():
        rec = record.live(c)
    if rec is None:
        return None
    tid = int(rec["id"])
    if left(c) <= 0:
        # срок уже вышел, а такт об этом ещё не сказал: исход — по факту, но назван и тот, кто выключил
        return take(c, tid, lambda r: record.ended(c, r), by, off=True)
    _unconfirm(c, rec)
    c.host.try_end()
    return take(c, tid, record.ROLLED, by, off=True)


__all__ = ["cancel", "confirm", "gone", "left", "rollback", "take"]

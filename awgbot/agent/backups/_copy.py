"""_copy.py — копия кнопкой, месячная копия, копия по отметке «нужна копия» и закрытие по доставке.

Без ключевой фразы копий нет вовсе — ни кнопкой, ни по расписанию, ни по отметке. Копия ждёт, пока идёт
подключение шлюза, смена ключей линка или приглашение пары (`_slots.busy`): на диске промежуточные ключи.

Доставка. При канале «почта» (ящик настроен) письмо шлёт само снятие; ушло — копия доставлена сразу, и в
чат о ней не идёт ничего (события `evt_backup_done` нет: так и в выпуске 4.2.0 — письмо и есть доставка).
Иначе копию в чат везёт тот, кто показывает: копию кнопкой — по ответу `make`, копию такта — по событию
`evt_backup_done` (`evt_backup_partial`, если базы в ней нет). Доставку закрывает `delivered` (у копий
такта — действие «после доставки» их события): месячная копия закрывает свой месяц, копия по отметке —
свою отметку, любая доставленная — отметку, поставленную не позже её снятия. Отказ чата насовсем
(`refused`) закрывает месяц месячной копии и отметку копии по отметке, но отметку «нужна копия», которую
месячная копия лишь покрыла бы, оставляет: изменение так и не попало в чат — копию по нему снимет такт
отметки. Какая это была копия, модуль знает по моменту снятия — памятью процесса: перезапуск до доставки
её забывает, месяц остаётся не закрытым, и догон на старте снимет копию заново. Копия, отданная на
доставку, второй раз не отдаётся:
её событие ждёт в очереди по своему сроку (и при выключенном адаптере Telegram — без повторов).
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Final, Mapping, Sequence

from awgbot.agent.backups import _archive, _mail, _prints, _slots, _time
from awgbot.agent.backups._ctx import Ctx
from awgbot.agent.backups.jobs import MONTHLY
from awgbot.agent.backups.model import ENABLED, HOST, NO_PHRASE, Made
from awgbot.agent.backups.store import EVENT, EVENT_FILE, MONTH, NOKEY, PHRASE, PRINTS
from awgbot.agent.kernel.host import HostRefused
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Moment, sys_text

log = logging.getLogger("awgbot.agent.backups")

SETTLE_S: Final = 600                      # с последнего события до копии по отметке
RETRY_S: Final = 3600                      # месячная копия собрана, но не доставлена — проверить снова
BUSY_S: Final = (180, 240)                 # копия ждёт подключения или смены ключей: 300 с ± 40 %


def _ref(slot: int, name: str) -> dict[str, Any]:
    return {"id": int(slot), "name": str(name)}


def fields(made: Made) -> dict[str, Any]:
    """Поля события снятой копии из ответа о ней."""
    cap = made.caption
    with_gw = [w for w in cap.why if w.gateway is not None]
    return {"at": made.made_at, "names": list(made.names), "mailed": made.mailed_to is not None,
            "gateways": [_ref(g.slot, g.name) for g in cap.gateways], "labels": [g.label for g in cap.gateways],
            "offline": [_ref(o.gateway.slot, o.gateway.name) for o in cap.offline],
            "offline_seen": [o.seen for o in cap.offline], "offline_keep": [o.keep_at for o in cap.offline],
            "why": [w.kind for w in cap.why],
            "why_slots": [_ref(w.gateway.slot, w.gateway.name) for w in with_gw if w.gateway is not None],
            "why_labels": [w.gateway.label for w in with_gw if w.gateway is not None]}


def _emit(ctx: Ctx, made: Made) -> None:
    ctx.events.emit(ev.evt_backup_partial if made.partial else ev.evt_backup_done, "", fields(made))


def _host_refused(ctx: Ctx, e: HostRefused, *, once: bool) -> None:
    """Служба хоста не отдала файлы копии — копии нет: событие с файлом и словом errno текстом системы;
    у копии по отметке (такт идёт раз в пять минут) — один раз на причину."""
    os_text = sys_text(" ".join(x for x in (e.refusal.path, e.refusal.detail or e.refusal.why) if x))
    log.warning("копия не снята: служба хоста не отдала файлы (%s)", os_text or e)
    if once:
        if ctx.live.host_told == (os_text or "-"):
            return
        ctx.live.host_told = os_text or "-"
    fields_: dict[str, Any] = {"reason": HOST}
    if os_text:
        fields_["os"] = os_text
    ctx.events.emit(ev.evt_backup_refused, "", fields_)


def _write(ctx: Ctx, why: Sequence[Mapping[str, Any]], made_at: Moment) -> tuple[Made, Path]:
    w = _archive.write(ctx)
    if not w.partial:
        stored = ctx.store.get_json(PRINTS)
        seen = stored.get("seen") or w.prints
        ctx.store.put_json(PRINTS, {"copy": w.prints, "seen": _prints.settled(seen, w.prints)})
    made = Made(names=[w.path.name], partial=w.partial, made_at=made_at, caption=_slots.caption(ctx, why))
    ctx.live.host_told = ""
    return made, w.path


def _deliver(ctx: Ctx, made: Made, path: Path) -> Made:
    """Письмо, если выбрана почта; ответ — с его исходом."""
    if _mail.channel(ctx) != "email":
        return made
    return _mail.mailed(made, _mail.send(ctx, made, [path]))


# ── кнопкой ──────────────────────────────────────────────────────────────────

def make(ctx: Ctx) -> Made:
    if not ctx.store.get(PHRASE):
        raise ApiError("failed", {"why": NO_PHRASE})
    made_at = ctx.clock.moment()
    try:
        made, path = _write(ctx, [], made_at)
    except _archive.NoPhrase:
        raise ApiError("failed", {"why": NO_PHRASE}) from None
    except HostRefused as e:
        r = e.refusal                                  # ключ `why` занят кодом отказа: причина службы хоста — `host_why`
        raise ApiError("failed", {"why": HOST, "op": r.op, "code": r.code, "host_why": r.why, "detail": r.detail,
                                  "path": r.path}) from None
    made = _deliver(ctx, made, path)
    if made.mailed_to is not None:
        covered(ctx, made_at)
    return made


# ── доставка ─────────────────────────────────────────────────────────────────

def covered(ctx: Ctx, made_at: str) -> None:
    """Доставлена копия, снятая в `made_at`: отметка, поставленная не позже, закрыта."""
    due = ctx.store.get_json(EVENT)
    if not due.get("at"):
        return
    try:
        if ctx.clock.parse(made_at).timestamp() >= ctx.clock.parse(str(due["at"])).timestamp():
            ctx.store.drop(EVENT)
            ctx.store.drop(EVENT_FILE)
    except ValueError:
        return


def event_done(ctx: Ctx, at: str) -> None:
    """Копия по отметке `at` доставлена или отвергнута насовсем: отметка снимается, если с тех пор новых
    событий не было (иначе следующая копия — по ним)."""
    if str(ctx.store.get_json(EVENT).get("at") or "") == str(at):
        ctx.store.drop(EVENT)
    ctx.store.drop(EVENT_FILE)


def _month_done(ctx: Ctx, month: str) -> None:
    with ctx.live.lock:
        for made_at, ym in list(ctx.live.months.items()):
            if ym <= month:
                ctx.live.months.pop(made_at, None)
    if ctx.store.get(MONTH) < month:
        ctx.store.put(MONTH, month)


def delivered(ctx: Ctx, made_at: str, refused: bool) -> None:
    with ctx.live.lock:
        month = ctx.live.months.get(made_at)
        event_at = ctx.live.events.pop(made_at, None)
    if event_at is not None:
        event_done(ctx, event_at)
        return
    if month is not None:
        _month_done(ctx, month)
    if not refused:
        covered(ctx, made_at)


def missed_told(ctx: Ctx, month: str) -> None:
    if ctx.store.get(NOKEY) < month:
        ctx.store.put(NOKEY, month)


# ── месячная ─────────────────────────────────────────────────────────────────

def monthly(ctx: Ctx, catchup: bool) -> None:
    if not ctx.conf.get(ENABLED):
        return
    ym, last = _time.month_of(ctx), ctx.store.get(MONTH)
    if last and last >= ym:                            # сделано; новее «сейчас» — пояс сменился на западный
        return
    if catchup and not _time.planned_passed(ctx):
        return                                         # назначенный момент ещё впереди — такт своё сделает
    if not last:
        ctx.store.put(MONTH, ym)                       # первый запуск — только запоминает месяц
        return
    with ctx.live.lock:
        pending = ym in ctx.live.months.values()
    if pending:
        return                                         # копия месяца ждёт доставки событием
    held = _slots.busy(ctx)
    if held is not None:
        log.info("месячная копия: ждёт конца %s", held.kind)
        ctx.timer.after(MONTHLY, BUSY_S[0], jitter=BUSY_S[1])
        return
    made_at = ctx.clock.moment()
    try:
        made, path = _write(ctx, [], made_at)
    except _archive.NoPhrase:
        log.warning("месячная копия %s не снята — ключевая фраза не задана", ym)
        if ctx.store.get(NOKEY) < ym:
            ctx.events.emit(ev.evt_backup_missed, "", {"month": ym, "has_gateways": bool(ctx.slots.list())})
        return
    except HostRefused as e:
        _host_refused(ctx, e, once=False)
        return
    made = _deliver(ctx, made, path)
    if made.mailed_to is not None:
        _month_done(ctx, ym)
        covered(ctx, made_at)
        return
    with ctx.live.lock:
        ctx.live.months[made_at] = ym
    if ctx.telegram.adapter().on:
        ctx.timer.after(MONTHLY, RETRY_S)
    _emit(ctx, made)


# ── по отметке ───────────────────────────────────────────────────────────────

def _mark(ctx: Ctx) -> None:
    """Сверка отпечатков: новые события — в отметку (момент — сейчас). Сначала чтение, запись — только когда
    есть что записать (пустая транзакция записи будила бы чужие такты)."""
    stored = ctx.store.get_json(PRINTS)
    copy = stored.get("copy")
    if not copy:
        return                                         # что в последней копии — не известно: отметок нет
    seen = stored.get("seen") or copy
    now = _prints.current(ctx)
    found = _prints.changes(seen, now)
    settled = _prints.settled(seen, now)
    if not found and settled == seen:
        return
    with ctx.store.tx(immediate=True):
        if found:
            due = ctx.store.get_json(EVENT)
            items = [w for w in (due.get("why") or []) if isinstance(w, dict)]
            for w in found:
                if w not in items:
                    items.append(w)
            ctx.store.put_json(EVENT, {"at": ctx.clock.moment(), "why": items[-_prints.WHY_MAX:]})
        ctx.store.put_json(PRINTS, {"copy": copy, "seen": settled})


def _due(ctx: Ctx) -> dict[str, Any] | None:
    """Отметка, по которой пора снимать копию; рано, нет или копия ждёт — `None`."""
    due = ctx.store.get_json(EVENT)
    if not due.get("at"):
        return None
    try:
        age = ctx.clock.now().timestamp() - ctx.clock.parse(str(due["at"])).timestamp()
    except ValueError:
        age = SETTLE_S
    if age < SETTLE_S or _slots.busy(ctx) is not None:
        return None
    return due


def _kept(ctx: Ctx, at: str) -> tuple[Made, Path] | None:
    """Копия, снятая по этой отметке прошлым тактом и ещё не доставленная, — та же (не собирать новую)."""
    kept = ctx.store.get_json(EVENT_FILE)
    path = Path(str(kept.get("path") or ""))
    if kept.get("at") != at or not kept.get("made_at") or not path.name or not path.is_file():
        return None
    why = [w for w in (ctx.store.get_json(EVENT).get("why") or []) if isinstance(w, dict)]
    made = Made(names=[path.name], partial=bool(kept.get("partial")), made_at=Moment(str(kept["made_at"])),
                caption=_slots.caption(ctx, why))
    return made, path


def event_tick(ctx: Ctx) -> None:
    if not ctx.conf.get(ENABLED):
        ctx.store.drop(EVENT)                          # копии выключили после события — отметка прочь
        return
    if ctx.store.get(PHRASE):
        _mark(ctx)
    due = _due(ctx)
    if due is None:
        return
    at = str(due["at"])
    if ctx.live.event_sent == at:
        return                                         # копия по этой отметке ждёт доставки событием
    got = _kept(ctx, at)
    if got is None:
        made_at = ctx.clock.moment()
        why = [w for w in (due.get("why") or []) if isinstance(w, dict)]
        try:
            made, path = _write(ctx, why, made_at)
        except _archive.NoPhrase:
            return
        except HostRefused as e:
            _host_refused(ctx, e, once=True)
            return
        ctx.store.put_json(EVENT_FILE, {"at": at, "path": str(path), "made_at": made_at, "partial": made.partial})
    else:
        made, path = got
    made = _deliver(ctx, made, path)
    if made.mailed_to is not None:
        event_done(ctx, at)
        return
    with ctx.live.lock:
        ctx.live.events[made.made_at] = at
    ctx.live.event_sent = at
    _emit(ctx, made)


__all__ = ["MONTHLY", "covered", "delivered", "event_tick", "fields", "make", "missed_told", "monthly"]

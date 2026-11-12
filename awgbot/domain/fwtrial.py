"""fwtrial.py — проба фильтра входа для команды терминала: прежние подписи над
модулем файервола агента.

Пробу, её запись и одну постановку таблицы ведёт модуль агента
(`awgbot.agent.firewall`); команда терминала, пока проба не переведена на сокет
агента, собирает его у себя над той же базой, что и бот: запись пробы читают и
закрывают оба процесса, «прочитал — решил — записал» модуль делает под замком
записи. Здесь — прежние имена и ответы для `tools/firewall*.py`: кортеж
(исход, запись), `TrialBusy`, отказ службы хоста — `GuardError` прежними
словами.

Исходов четыре, и у каждого один и тот же конец — записи об идущей пробе нет:

  confirmed  человек подтвердил, пока проба шла: настройки записаны, таблица
             стала принятой
  rolled     человек сказал «откатить сейчас» или выключил фильтр: проба снята,
             настройки прежние; в записи итога — кто снял (`ended_by`)
  expired    срок вышел без подтверждения: служба хоста вернула принятую сама
  cut        принятая таблица сменилась по другой причине (переезд резерва,
             подключение шлюза и подобное), и проба снята вместе с этим

Итог, который команда получила здесь, она сообщает в чат сама: итог в ответе
модуль закрывает сообщённым, а итог, взятый у такта (`poll`), отмечается здесь —
такт бота их не повторит.
"""
from __future__ import annotations

from typing import Any, Callable, Sequence, TypeVar

from awgbot.agent.firewall.store import LAST, TRIAL as KEY
from awgbot.common import config
from awgbot.infra import nftguard

__all__ = ["KEY", "LAST", "SECONDS", "TrialBusy", "accepted", "announced", "attach", "cancel", "confirm", "current",
           "last", "module", "place", "poll", "record", "remove", "rollback", "start"]

SECONDS = nftguard.ROLLBACK_SECONDS
CONFIRMED, ROLLED, EXPIRED, CUT, NONE = "confirmed", "rolled", "expired", "cut", "none"
SSH, BOT = "ssh", "bot"          # каналы действия (`by["channel"]`); слова для человека — notices.firewall.CHANNELS
CLI = "cli:root"                 # актор команды терминала: от root, кто под sudo — именем в записи

T = TypeVar("T")


class TrialBusy(Exception):
    """Проба уже идёт — вторая рядом не начинается."""


def module(db: Any, admin_ips: Sequence[str] = (), transit_links: Sequence[str] = (),
           channel_extra: Sequence[int] = ()) -> Any:
    """Модуль файервола над базой `db` с фактами из базы, названными вызывающим.
    Базы нет (`None`, бот ещё не стартовал) — ядро над её путём: запись пробы
    оно открывает, только если постановка сняла идущую пробу, а пробы без базы
    не бывает."""
    from awgbot.agent.firewall.ops import Firewall
    from awgbot.agent.kernel.clock import Clock
    from awgbot.agent.kernel.db import Kernel
    from awgbot.domain.services import agentports_firewall
    from awgbot.util import timeutil
    ports = agentports_firewall.ports_for(db, admin=lambda: list(admin_ips), transit=lambda: list(transit_links),
                                          channel_extra=lambda: list(channel_extra))
    kernel = db._kernel if db is not None else Kernel(config.DB_PATH)
    return Firewall(kernel, clock=Clock(now=lambda: timeutil.now()), ports=ports, actor=lambda: CLI)


def _run(fn: Callable[[], T]) -> T:
    """Вызов модуля; отказ службы хоста — `GuardError` прежними словами."""
    from awgbot.domain.services import agentports_firewall
    from awgbot.proto.errors import ApiError
    try:
        return fn()
    except ApiError as e:
        if agentports_firewall.is_refusal(e):
            raise agentports_firewall.guard_error(e) from None
        raise


def _why(e: Exception) -> str:
    return str((getattr(e, "data", None) or {}).get("why") or "")


def _by(by: dict[str, str] | None) -> Any:
    """Кто действует — словами прежних записей (`{"channel": "ssh", "user": …}`)."""
    from awgbot.agent.firewall.model import By
    if by is None:
        return None
    if str(by.get("channel") or "").strip().lower() == BOT:
        return By(channel="chat", user="")
    return By(channel="terminal", user=str(by.get("user") or "")[:32])


def record(fw: Any, end: Any) -> dict[str, Any]:
    """Запись кончившейся пробы прежней формы — для текстов итога: из хранилища
    (последняя или среди неотданных итогов прежних проб); её там уже нет —
    собранная из итога."""
    from awgbot.agent.firewall import _trial
    done = fw.store.last() or {}
    for rec in (done, *(done.get("untold") or [])):
        if isinstance(rec, dict) and int(rec.get("id") or 0) == int(end.id):
            return {k: v for k, v in rec.items() if k != "untold"}
    return {"id": end.id, "kind": end.kind, "allow": list(end.allow), "was": end.was, "now": end.now,
            "by": _trial.by_rec(end.by), "msg": end.msg, "outcome": end.outcome, "told": end.told,
            **({"ended_by": _trial.by_rec(end.ended_by)} if end.ended_by is not None else {})}


def _fresh(fw: Any, end: Any) -> dict[str, Any]:
    """Запись пробы, кончившейся этим вызовом, так, как её отдавали прежде: без исхода."""
    return {k: v for k, v in record(fw, end).items() if k not in ("outcome", "told")}


def _store(db: Any) -> Any:
    from awgbot.agent.firewall.store import Store
    return Store(db._kernel)


def current(db: Any) -> dict[str, Any] | None:
    """Идущая проба или None."""
    return _store(db).trial()


def last(db: Any) -> dict[str, Any] | None:
    """Последняя закончившаяся проба: её номер, исход и сообщение в чате."""
    return _store(db).last()


def start(db: Any, allow: Sequence[str], seconds: int, admin_ips: Sequence[str],
          transit_links: Sequence[str] = (), channel_extra: Sequence[int] = (), *,
          by: dict[str, str] | None = None) -> dict[str, Any]:
    """Начать пробу: таблица с фильтром и вайтлистом `allow` — в ядро на `seconds`
    секунд. Настройки не трогаются. Проба уже идёт — `TrialBusy`. `by` — кто
    начал: канал и пользователь (`{"channel": "ssh", "user": "root"}`). Ответ —
    запись пробы."""
    from awgbot.agent.firewall import _trial
    from awgbot.agent.firewall.model import TRIAL_RUNNING, By
    from awgbot.proto.errors import ApiError
    fw = module(db, admin_ips, transit_links, channel_extra)
    try:
        _run(lambda: _trial.start(fw, list(allow), int(seconds), _by(by) or By(channel="terminal", user="")))
    except ApiError as e:
        if _why(e) == TRIAL_RUNNING:
            raise TrialBusy() from None
        raise
    rec = fw.store.trial()
    assert rec is not None
    return rec


def attach(db: Any, rec: dict[str, Any], msg_id: int) -> None:
    """Запомнить сообщение о начале пробы: когда придёт итог, его уберут из чата."""
    from awgbot.agent.firewall import _trial
    _trial.attach(module(db), int(rec.get("id") or 0), int(msg_id or 0))


def confirm(db: Any, admin_ips: Sequence[str], transit_links: Sequence[str] = (),
            channel_extra: Sequence[int] = (), trial_id: int = 0) -> tuple[str, dict[str, Any] | None]:
    """Подтвердить идущую пробу. `trial_id` — номер пробы с кнопки (0 — идущая,
    какая есть: команда терминала). (исход, запись): `confirmed` — настройки
    записаны, таблица принята; `expired`/`cut` — проба уже кончилась, фильтр не
    включён; `none` — пробы не было или идёт уже другая, не с этим номером."""
    from awgbot.agent.firewall import _trial
    from awgbot.agent.firewall.model import TRIAL_GONE
    from awgbot.proto.errors import ApiError
    fw = module(db, admin_ips, transit_links, channel_extra)
    try:
        end = _run(lambda: _trial.confirm(fw, int(trial_id)))
    except ApiError as e:
        if _why(e) == TRIAL_GONE:
            return NONE, None
        raise
    return end.outcome, _fresh(fw, end)


def rollback(db: Any, trial_id: int = 0, *,
             by: dict[str, str] | None = None) -> tuple[str, dict[str, Any] | None]:
    """«Откатить сейчас». `trial_id` — номер пробы с кнопки (0 — идущая, какая
    есть). `by` — кто отменил, той же формы, что у `start`: остаётся в записи
    итога (`ended_by`), если проба снята этим вызовом. Проба с этим номером уже
    кончилась — её исход и её запись: ничего не откатывается. (исход, запись)."""
    from awgbot.agent.firewall import _trial
    from awgbot.agent.firewall.model import TRIAL_GONE
    from awgbot.proto.errors import ApiError
    fw = module(db)
    try:
        rb = _run(lambda: _trial.rollback(fw, int(trial_id), _by(by)))
    except ApiError as e:
        if _why(e) == TRIAL_GONE:
            return NONE, None
        raise
    if not rb.fresh:
        return rb.end.outcome, record(fw, rb.end)
    return rb.end.outcome, _fresh(fw, rb.end)


def announced(rec: dict[str, Any] | None) -> bool:
    """Запись — о пробе, кончившейся раньше этого вызова (её итог уже сообщён):
    `rollback` вернул её вместо идущей. Ложь — проба кончилась этим вызовом."""
    return rec is None or "outcome" in rec


def cancel(db: Any, *, by: dict[str, str] | None = None) -> tuple[str, dict[str, Any]] | None:
    """Снять идущую пробу, потому что фильтр выключают целиком. `by` — кто
    выключает (как у `rollback`). (исход, запись) или None, если пробы не было —
    прошлую, в отличие от `rollback`, не вспоминает."""
    from awgbot.agent.firewall import _trial
    fw = module(db)
    end = _run(lambda: _trial.cancel(fw, _by(by)))
    if end is None:
        return None
    return end.outcome, _fresh(fw, end)


def poll(db: Any) -> tuple[str, dict[str, Any]] | None:
    """Такт: проба числится, а в службе хоста её уже нет — срок вышел или её сняла
    другая постановка; или итог пробы ещё никому не сообщён. (исход, запись) или
    None, если сообщать не о чем. Служба хоста не ответила — `GuardError`."""
    from awgbot.agent.firewall import _tell
    from awgbot.domain.services import agentports_firewall
    fw = module(db)
    with agentports_firewall.watch() as calls:
        ends = _tell.tick(fw)
    got = agentports_firewall.refused(calls)
    if got is not None:
        raise nftguard.GuardError(agentports_firewall.words(got.op, got.code, got.why, got.detail))
    if not ends:
        return None
    rec = _fresh(fw, ends[0])
    fw.told(ends[0].id)                              # итог сообщает команда — такт его не повторит
    return ends[0].outcome, rec


def accepted() -> bool:
    """Есть ли у службы хоста принятая таблица (без неё пробу не начать: возвращаться не к чему)."""
    from awgbot.agent.firewall.ops import Refused
    from awgbot.domain.services import agentports_firewall
    if config.GUEST:
        return False
    try:
        return bool(agentports_firewall.core().host_state().accepted)
    except Refused as e:
        raise nftguard.GuardError(agentports_firewall.words(e.op, e.code, e.why, e.detail)) from None


def place(db: Any, admin_ips: Sequence[str] = (), transit_links: Sequence[str] = ()) -> bool:
    """Таблица по текущим настройкам — принятая. True — она изменилась."""
    from awgbot.agent.firewall import _put
    fw = module(db, admin_ips, transit_links)
    return bool(_run(lambda: _put.put_or_refuse(fw, fw.spec().host)).changed)


def remove(db: Any, transit_links: Sequence[str] = ()) -> list[str]:
    """Снять фильтр; вход снаружи становится открыт всем (доступ не теряется).
    Таблица остаётся в форме только с NAT: без маскарада пользователи потеряли
    бы интернет — «выключить файервол» этого не обещает. Настройку не пишет."""
    from awgbot.agent.firewall import _put
    fw = module(db, (), transit_links)
    try:
        _run(lambda: _put.put_or_refuse(fw, fw.spec(filter=False).host))
    except nftguard.GuardError as e:
        return [f"NAT-only форма не применена: {e}"]
    return ["фильтр снят, выход пользователей в интернет (NAT) оставлен"]

"""fwtrial.py — проба фильтра входа: включить его или сузить вайтлист так, чтобы
ошибка в адресах не заперла сервер.

Пока проба идёт, настройки не меняются: «фильтр включён» и новый вайтлист
лежат только в записи о пробе, а в ядре стоит пробная таблица на срок
(`nftguard.try_apply` — срок держит core и по нему сам возвращает принятую).
Исходов четыре, и у каждого один и тот же конец — записи о пробе больше нет:

  confirmed  человек подтвердил, пока проба шла: настройки записаны, таблица
             стала принятой
  rolled     человек сказал «откатить сейчас»: проба снята, настройки прежние;
             в записи итога — кто отменил (`ended_by`: канал и пользователь)
  expired    срок вышел без подтверждения: core вернул принятую сам
  cut        принятая таблица сменилась по другой причине (переезд резерва,
             подключение шлюза и подобное), и проба снята вместе с этим:
             фильтр не включён, пробовать надо заново

Подтвердить можно, только пока проба идёт: после её конца в ядре уже принятая
таблица без пробуемых правил, и «вход работает» ничего о них не говорит.

Запись — в состоянии базы: её пишет тот процесс, что начал пробу (команда
терминала), а исход может узнать другой (кнопка в чате, такт).
"""
from __future__ import annotations

import json
import time
from typing import Any, Sequence

from awgbot.common import settings
from awgbot.infra import nftguard

KEY = "fw_trial"                 # идущая проба
LAST = "fw_trial_last"           # чем кончилась последняя: по ней отвечают запоздавшей кнопке
SECONDS = nftguard.ROLLBACK_SECONDS
CONFIRMED, ROLLED, EXPIRED, CUT, NONE = "confirmed", "rolled", "expired", "cut", "none"
SSH, BOT = "ssh", "bot"          # каналы действия (`by["channel"]`); слова для человека — notices.firewall.CHANNELS


class TrialBusy(Exception):
    """Проба уже идёт — вторая рядом не начинается."""


def _load(db: Any, key: str) -> dict[str, Any] | None:
    raw = db.get_state(key) or ""
    try:
        got = json.loads(raw) if raw else None
    except ValueError:
        return None
    return got if isinstance(got, dict) and got.get("id") else None


def current(db: Any) -> dict[str, Any] | None:
    """Идущая проба или None."""
    return _load(db, KEY)


def last(db: Any) -> dict[str, Any] | None:
    """Последняя закончившаяся проба: её номер, исход и сообщение в чате."""
    return _load(db, LAST)


def start(db: Any, allow: Sequence[str], seconds: int, admin_ips: Sequence[str],
          transit_links: Sequence[str] = (), channel_extra: Sequence[int] = (), *,
          by: dict[str, str] | None = None) -> dict[str, Any]:
    """Начать пробу: таблица с фильтром и вайтлистом `allow` — в ядро на `seconds`
    секунд. Настройки не трогаются. Проба уже идёт — `TrialBusy`. `by` — кто
    начал: канал и пользователь (`{"channel": "ssh", "user": "root"}`); в записи
    остаётся и прежний список (`was`; None — фильтра не было, вход был открыт
    всем) — из них собираются сообщения о пробе и её итоге; `base` — список в
    настройках на начало пробы, каким бы ни был фильтр: по нему подтверждение
    видит, что список за это время правили."""
    if current(db) is not None:
        if nftguard.try_left() > 0:
            raise TrialBusy()
        # прежняя кончилась, а запись осталась: закрыть её должен был вызывающий (`poll`) — он же
        # сообщает её итог; здесь она закрывается молча, чтобы новая проба не упёрлась в старую запись
        poll(db)
    spec = nftguard.build_spec(admin_ips, channel_extra, transit_links, ssh_allow=list(allow), filter=True)
    nftguard.try_apply(spec, int(seconds))
    prev = last(db)
    base = list(settings.get("app.firewall.ssh_allow", []) or [])
    was = list(base) if nftguard.enabled() else None
    rec = {"id": int((prev or {}).get("id") or 0) + 1, "until": time.time() + int(seconds), "seconds": int(seconds),
           "allow": list(allow), "was": was, "base": base, "kind": "on" if was is None else "list",
           "by": dict(by or {}), "msg": 0}
    db.set_state(KEY, json.dumps(rec, ensure_ascii=False))
    return rec


def attach(db: Any, rec: dict[str, Any], msg_id: int) -> None:
    """Запомнить сообщение о начале пробы: когда придёт итог, его уберут из чата."""
    cur = current(db)
    if cur is not None and cur.get("id") == rec.get("id"):
        cur["msg"] = int(msg_id or 0)
        db.set_state(KEY, json.dumps(cur, ensure_ascii=False))


def confirm(db: Any, admin_ips: Sequence[str], transit_links: Sequence[str] = (),
            channel_extra: Sequence[int] = (), trial_id: int = 0) -> tuple[str, dict[str, Any] | None]:
    """Подтвердить идущую пробу. `trial_id` — номер пробы с кнопки (0 — идущая,
    какая есть: команда терминала). (исход, запись): `confirmed` — настройки
    записаны, таблица принята; `expired`/`cut` — проба уже кончилась, фильтр не
    включён; `none` — пробы не было или идёт уже другая, не с этим номером."""
    rec = current(db)
    if rec is None or (trial_id and int(rec.get("id") or 0) != int(trial_id)):
        return NONE, None
    if nftguard.try_left() <= 0:
        return _finish(db, rec, _ended(rec)), rec
    if "base" in rec and list(settings.get("app.firewall.ssh_allow", []) or []) != list(rec.get("base") or []):
        # список в настройках за время пробы правили (из чата): таблицу это могло не задеть, и core
        # пробу не снял, — но подтверждение записало бы список поверх той правки
        nftguard.try_end()
        return _finish(db, rec, CUT), rec
    prev_allow = list(settings.get("app.firewall.ssh_allow", []) or [])
    prev_enabled = bool(settings.get("app.firewall.enabled", False))
    settings.set_value("app.firewall.ssh_allow", list(rec.get("allow") or []))
    settings.set_value("app.firewall.enabled", True)
    try:
        # другая таблица — проба снята, и это итог подтверждения, а не обрыв
        with nftguard.accepting_trial():
            nftguard.apply(nftguard.build_spec(admin_ips, channel_extra, transit_links))
    except nftguard.GuardError:
        # принятой таблица не стала — и настройки не должны говорить, что стала; проба идёт
        # дальше (срок у core): подтверждение можно повторить, не выйдет — вернётся прежнее
        settings.set_value("app.firewall.ssh_allow", prev_allow)
        settings.set_value("app.firewall.enabled", prev_enabled)
        raise
    nftguard.try_end()                               # принятая совпала с пробной — постановка была пустой
    return _finish(db, rec, CONFIRMED), rec


def rollback(db: Any, trial_id: int = 0, *,
             by: dict[str, str] | None = None) -> tuple[str, dict[str, Any] | None]:
    """«Откатить сейчас». `trial_id` — номер пробы с кнопки (0 — идущая, какая
    есть). `by` — кто отменил, той же формы, что у `start`: остаётся в записи
    итога (`ended_by`), если проба снята этим вызовом. Проба с этим номером уже
    кончилась — её исход и её запись: ничего не откатывается. (исход, запись)."""
    rec = current(db)
    if rec is None or (trial_id and int(rec.get("id") or 0) != int(trial_id)):
        done = last(db)
        if done is not None and (not trial_id or int(done.get("id") or 0) == int(trial_id)):
            return str(done.get("outcome") or NONE), done
        return NONE, None
    if nftguard.try_left() <= 0:
        return _finish(db, rec, _ended(rec)), rec
    nftguard.try_end()
    return _finish(db, rec, ROLLED, by), rec


def announced(rec: dict[str, Any] | None) -> bool:
    """Запись — о пробе, кончившейся раньше этого вызова (её итог уже сообщён):
    `rollback` вернул её вместо идущей. Ложь — проба кончилась этим вызовом."""
    return rec is None or "outcome" in rec


def cancel(db: Any, *, by: dict[str, str] | None = None) -> tuple[str, dict[str, Any]] | None:
    """Снять идущую пробу, потому что фильтр выключают целиком. `by` — кто
    выключает (как у `rollback`). (исход, запись) или None, если пробы не было —
    прошлую, в отличие от `rollback`, не вспоминает."""
    rec = current(db)
    if rec is None:
        return None
    if nftguard.try_left() <= 0:
        # срок уже вышел, такт об этом ещё не сказал: исход — по факту, но сообщение о выключении
        # фильтра всё равно называет того, кто выключил
        return _finish(db, rec, _ended(rec), by), rec
    nftguard.try_end()
    return _finish(db, rec, ROLLED, by), rec


def poll(db: Any) -> tuple[str, dict[str, Any]] | None:
    """Такт: проба числится, а в core её уже нет — срок вышел или её сняла
    другая постановка. (исход, запись) или None, если сообщать не о чем."""
    rec = current(db)
    if rec is None or nftguard.try_left() > 0:
        return None
    return _finish(db, rec, _ended(rec)), rec


def _ended(rec: dict[str, Any]) -> str:
    """Проба кончилась без нас: по сроку или раньше него."""
    return EXPIRED if time.time() >= float(rec.get("until") or 0) - 2 else CUT


def _finish(db: Any, rec: dict[str, Any], outcome: str, by: dict[str, str] | None = None) -> str:
    """Закрыть запись. `now` — что действует по настройкам на этот момент (список
    адресов; None — фильтр выключен): итог говорит «возвращено» по факту, а не по
    тому, что было до пробы, — пробу могло снять действие, само сменившее фильтр.
    `by` — кто снял пробу своим действием (`ended_by`); не назван — поля нет."""
    if by:
        rec["ended_by"] = dict(by)
    rec["now"] = list(settings.get("app.firewall.ssh_allow", []) or []) if nftguard.enabled() else None
    db.set_state(LAST, json.dumps({**rec, "outcome": outcome}, ensure_ascii=False))
    db.set_state(KEY, "")
    return outcome

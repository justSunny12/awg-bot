"""_nudge.py — повтор после поломки на шлюзе и отложенное до перезапуска обвязки (свои списки и записи SMB).

Сервер за сессию один и тот же канон (записи SMB) второй раз не шлёт. Отказ
из-за поломки на шлюзе (нет места, диск только для чтения) чинят руками, и
после починки шлюз ждал бы переподключения канала. Поэтому через
`_NUDGE_AFTER_S` после отказа агент сам просит повтор — и дальше не чаще
того же интервала, пока отказ не снят.
"""
from __future__ import annotations

import json
from typing import Any, Callable, Final

from awgbot.agent.gw.host._ports import StateDb, Times
from awgbot.agent.kernel.clock import Clock
from awgbot.common.gwchan.gwchecks import WRITE_ERROR

_NUDGE_AFTER_S: Final = 600


def nudge_note(db: StateDb, times: Times, clock: Clock, key: str, err: str, os_word: str = "") -> None:
    """Запомнить время отказа (нового) или снять, если отказа нет. `os_word` — слово
    errno поломки записи (`ENOSPC`): причину по нему, а не по словам `err`, узнаёт
    тот, кто показывает; у прежнего отказа с тем же текстом оно дописывается, время
    отказа остаётся."""
    note = ""
    if err:
        cur = db.get_state_json(key, {})
        if cur.get("err") != err:
            cur = {"err": err, "since": times.to_iso(clock.now()), "asked": "", "os": os_word}
        elif os_word and cur.get("os") != os_word:
            cur = {**cur, "os": os_word}
        else:
            return
        note = json.dumps(cur)
    db.set_state(key, note)


def noted_os(note: Any, err: str) -> str:
    """Слово errno из записи об отказе (`nudge_note`), если она — об отказе с текстом `err`;
    запись о другом отказе или без слова — пусто."""
    return str(note.get("os") or "") if err and isinstance(note, dict) and note.get("err") == err else ""


def nudge_due(db: StateDb, times: Times, clock: Clock, key: str) -> bool:
    """Пора ли просить повтор: отказ стоит дольше интервала и с прошлой
    просьбы прошёл интервал. Только для поломки на шлюзе («непредвиденная
    ошибка…»: нет места, диск только для чтения) — её чинят руками, и после
    починки то же присланное применится. Отказ по содержимому (проверка
    строк, dnsmasq --test) или из-за обвязки повтором не лечится, и просьба
    каждые 10 минут была бы маячком в туннеле."""
    cur = db.get_state_json(key, {})
    if not str(cur.get("err") or "").startswith(WRITE_ERROR):
        return False
    now = clock.now()
    try:
        since = times.parse_iso(cur.get("since") or "")
        asked = times.parse_iso(cur["asked"]) if cur.get("asked") else None
    except ValueError:
        return False
    if times.elapsed(since, now) < _NUDGE_AFTER_S:
        return False
    if asked is not None and times.elapsed(asked, now) < _NUDGE_AFTER_S:
        return False
    cur["asked"] = times.to_iso(now)
    db.set_state(key, json.dumps(cur))
    return True


def nudge_on_fact(db: StateDb, times: Times, clock: Clock, key: str, prefix: str, fact: Callable[[], bool]) -> bool:
    """Пора ли просить повтор по факту: отказ с началом `prefix` снимается не
    починкой руками, а событием на шлюзе (обвязка встала, файлы легли) — оно
    наступило (`fact`), значит, то же присланное теперь применится. Просьба —
    сразу, не дожидаясь интервала от отказа, и дальше не чаще интервала, пока
    отказ стоит: сервер за сессию тот же канон второй раз сам не пришлёт."""
    cur = db.get_state_json(key, {})
    if not str(cur.get("err") or "").startswith(prefix) or not fact():
        return False
    now = clock.now()
    try:
        asked = times.parse_iso(cur["asked"]) if cur.get("asked") else None
    except ValueError:
        return False
    if asked is not None and times.elapsed(asked, now) < _NUDGE_AFTER_S:
        return False
    cur["asked"] = times.to_iso(now)
    db.set_state(key, json.dumps(cur))
    return True


def defer_for_reassert(db: StateDb, throttled: Callable[[str], bool], why: str, key: str, payload: Any,
                       noun: str) -> str:
    """Обвязка старого образца (обновление агента положило новые скрипты, а
    юнит их не запускал): перевыставить обвязку — не чаще раза в 10 минут —
    и отложить присланное под key до повтора на тике; сервер второй раз за
    сессию то же не пришлёт. Возвращает текст ошибки для панели."""
    fixed = throttled(why)
    db.set_state(key, json.dumps(payload, ensure_ascii=False))
    return f"{noun} — обвязка перевыставляется" if fixed else f"{noun} — обвязка перевыставится в ближайшие минуты"

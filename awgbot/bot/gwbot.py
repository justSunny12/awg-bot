"""gwbot.py — есть ли у шлюза слота свой бот: по ответу экраны сервера решают,
куда отправить человека — в чат бота шлюза или к команде на самом шлюзе.

Бота нет, когда так решил администратор (кнопкой «Без бота» при подключении
или «🚫 Убрать бота шлюза») или когда шлюз новой формы канала прислал снимок
без адаптера Telegram. Шлюз новой формы, от которого снимка ещё не было, —
с ботом: «нет данных» не превращается в «бота нет», иначе карточка слота
отправила бы человека к команде, пока бот шлюза жив.

Убрать бота можно только у шлюза новой формы: шлюз прежнего выпуска раздела
«без бота» не поймёт и своего бота не потеряет.
"""
from __future__ import annotations

import asyncio
from typing import Any, Iterable

from awgbot.common.gwchan import gwsnapshot, id1


def speaks_id1(caps: Iterable[str] | None) -> bool:
    """Шлюз говорит новой формой канала (назвал её в последнем hello)."""
    return id1.CAP in set(caps or ())


def without_bot(off: bool, caps: Iterable[str] | None, snap: Any) -> bool:
    """Решение администратора — или шлюз новой формы со снимком без бота. Решение записано, а
    шлюз на связи прежней формой (раздел «без бота» ему не дойдёт, его бот жив) — шлюз с ботом;
    возможности ещё неизвестны (не подключался) — действует решение."""
    caps = list(caps or [])
    if off:
        return not caps or speaks_id1(caps)
    if not speaks_id1(caps) or not isinstance(snap, dict) or not isinstance(snap.get("adapters"), list):
        return False
    return gwsnapshot.bot_of(snap) is None


def _read(services: Any, slot: int) -> tuple[bool, list[str], dict]:
    """(решение «без бота», возможности, снимок) слота; чего у сервисов нет — пусто."""
    off = getattr(services, "gateway_bot_is_off", None)
    caps = getattr(services, "gwlink_agent_caps", None)
    snap = getattr(services, "gwlink_snapshot", None)
    return (bool(off(slot)) if off else False, list(caps(slot) or []) if caps else [],
            dict(snap(slot) or {}) if snap else {})


def _no_bot(services: Any, slot: int) -> bool:
    return without_bot(*_read(services, int(slot)))


def _removable(services: Any, slot: int) -> bool:
    off, caps, snap = _read(services, int(slot))
    return speaks_id1(caps) and not without_bot(off, caps, snap)


async def no_bot(services: Any, slot: int) -> bool:
    """У шлюза слота своего бота нет (см. шапку)."""
    return await asyncio.to_thread(_no_bot, services, slot)


async def removable(services: Any, slot: int) -> bool:
    """«🚫 Убрать бота шлюза» слоту доступна: шлюз новой формы и бот у него есть —
    не убран решением и не отсутствует по снимку (иначе «Сервис» предлагал бы убрать
    бота, которого карточка того же шлюза называет отсутствующим)."""
    return await asyncio.to_thread(_removable, services, slot)


async def mark(services: Any, st: dict) -> dict:
    """Состояние слота для экранов — с пометкой no_bot (её читают тексты карточки)."""
    st["no_bot"] = await no_bot(services, st["gateway"].id)
    return st


async def no_bot_names(services: Any) -> frozenset[str]:
    """Имена шлюзов без бота (подпись слота, как её пишут сервисы) — для строк,
    которые приходят именами без номера слота. Одно имя у шлюза с ботом и у
    шлюза без — имя считается шлюзом с ботом: строка остаётся прежней."""
    def _names() -> frozenset[str]:
        with_bot, without = set(), set()
        for gw in services.db.gateways():
            (without if _no_bot(services, gw.id) else with_bot).add(services._gw_display(gw))
        return frozenset(without - with_bot)
    return await asyncio.to_thread(_names)

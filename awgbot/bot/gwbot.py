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
    """Решение администратора — или шлюз новой формы со снимком без бота (правило — общее с
    уведомлениями сервера: `gwsnapshot.without_bot`)."""
    return gwsnapshot.without_bot(off, caps, snap)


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


def _attn(services: Any, slot: int) -> int | None:
    """Сколько уведомлений ждёт прочтения на шлюзе слота — по полю принятого снимка (его кладёт
    шлюз без своего канала). Поля нет, оно не целое больше нуля или снимок не прочитан — `None`:
    «не узнать» — не «ноль», строки в карточке нет."""
    read = getattr(services, "gwlink_snapshot", None)
    if read is None:
        return None
    try:
        snap = read(int(slot))
    except Exception:                                     # noqa: BLE001 — отказ чтения: строки нет
        return None
    got = snap.get("attn") if isinstance(snap, dict) else None
    if not isinstance(got, int) or isinstance(got, bool) or got <= 0:
        return None
    return got


async def mark(services: Any, st: dict) -> dict:
    """Состояние слота для экранов — с пометкой no_bot и числом непрочитанного на шлюзе `attn`
    (если оно известно; их читают тексты карточки)."""
    slot = st["gateway"].id
    st["no_bot"] = await no_bot(services, slot)
    n = await asyncio.to_thread(_attn, services, slot)
    if n is not None:
        st["attn"] = n
    return st

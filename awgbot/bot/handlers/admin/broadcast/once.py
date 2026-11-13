"""once.py — часть пакета broadcast (см. __init__): дни объявления с продлением — один раз.

Продление пишется до рассылки, а рассылка идёт долго: перезапуск посреди неё
оставляет администратору «рассылаю» без отчёта, и он собирает объявление
заново. Отметка «дни этой рассылки начислены» лежит в базе и пишется той же
транзакцией, что и продление: повтор той же рассылки (те же профили, те же
дни) в пределах суток уходит с теми же шапками, а дней не добавляет. Конец
рассылки отметку снимает — следующее объявление с теми же днями тем же людям
уже новое продление. Сутки — потолок на случай, когда оборванную рассылку так и
не повторили: давняя отметка не должна съесть настоящее продление.
"""
from __future__ import annotations

import dataclasses
import json
from datetime import datetime, timedelta, timezone
from typing import Final

KEY: Final = "broadcast_extended"
FRESH: Final = timedelta(days=1)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    return None if value is None else value.isoformat()


def _when(value: object) -> datetime | None:
    return None if value is None else datetime.fromisoformat(str(value))


def _mark(sel, days: int, plan) -> str:
    return json.dumps({"targets": sorted(int(c) for c in sel), "days": int(days), "at": _now().isoformat(),
                       "plan": {str(int(e.client.id)): [_iso(e.old_end), _iso(e.new_end), bool(e.from_now)]
                                for e in plan if e.client is not None}})


def _given(raw: str | None, sel, days: int) -> dict | None:
    """План начисленного продления той же рассылки; нет такой отметки — `None`."""
    try:
        mark = json.loads(raw or "null")
        if not isinstance(mark, dict):
            return None
        if mark.get("targets") != sorted(int(c) for c in sel) or mark.get("days") != int(days):
            return None
        age = _now() - datetime.fromisoformat(str(mark.get("at") or ""))
        plan = mark.get("plan")
    except (ValueError, TypeError):
        return None
    if not timedelta(0) <= age < FRESH or not isinstance(plan, dict):
        return None
    if not all(isinstance(e, list) and len(e) == 3 for e in plan.values()):
        return None
    return plan


def _restore(services, sel, days: int, plan: dict) -> list:
    """Шапки того продления: план с нынешними профилями (свежими из базы), даты —
    начисленные тогда; профиль, которого в отметке нет, — без шапки."""
    out = []
    for e in services.extension_plan(sel, days):
        got = plan.get(str(int(e.client.id))) if e.client is not None else None
        if got is None:
            continue
        old, new, from_now = got
        out.append(dataclasses.replace(e, old_end=_when(old), new_end=_when(new), from_now=bool(from_now)))
    return out


def extend(services, sel, days: int) -> tuple[list, list]:
    """Продлить отмеченным на `days` дней, если эта рассылка их ещё не дала.
    Ответ — (план с датами для шапок, уведомления держателям); повтор — план
    начисленного тогда, уведомлений нет: доступ этим вызовом не менялся."""
    db = services.db
    with db.transaction(immediate=True):
        plan = _given(db.get_state(KEY), sel, days)
        if plan is not None:
            return _restore(services, sel, days, plan), []
        got, notes = services.extend_days(sel, days)
        db.set_state(KEY, _mark(sel, days, got))
    return got, notes


def done(services) -> None:
    """Рассылка дошла до конца: следующее такое же объявление — новое продление."""
    services.db.set_state(KEY, "")


# ── мост для отправки, переведённой на агента ───────────────────────────────
# Продление пишется прежним слоем: вокруг него — отметка «дни начислены» той же транзакцией и
# уведомления держателям, у которых вернулся доступ. Отправка объявления берёт сервисы не из рук
# обработчика, а из данных события (bot/screens/bridge), как переходы на прежние экраны.

async def extended(sel, days: int) -> tuple[list, list]:
    """`extend` над сервисами текущего события — вне потока событий."""
    from awgbot.bot.handlers.admin import broadcast as pkg       # `call` пакета — его подменяют тесты
    from awgbot.bot.screens import bridge
    return await pkg.call(extend, bridge.get("services"), sel, days)


async def finished() -> None:
    """`done` над сервисами текущего события — вне потока событий."""
    from awgbot.bot.handlers.admin import broadcast as pkg
    from awgbot.bot.screens import bridge
    await pkg.call(done, bridge.get("services"))

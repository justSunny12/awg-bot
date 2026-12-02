"""names.py — суточный такт имён Telegram-аккаунтов: имена в ссылках на людей у тех, кто давно не писал боту.

Кто пишет боту, у того имя обновляется по каждому сообщению без единого запроса к Telegram. Здесь — молчащие:
кого сверять, выбирает агент (`identity.stale` — сверенные раньше недели назад или никогда, старые первыми),
бот спрашивает Telegram по одному (`get_chat`) и отдаёт имя агенту (`identity.label_refresh`). Один вызов
`stale` за такт с наибольшим пределом выборки: остаток сверх него — следующим суткам. Экраны Telegram не
спрашивают никогда.

Отказ Telegram (бот заблокирован, аккаунт удалён) — строка журнала, остаётся прежнее имя, дальше следующий.
Агент не ответил — строка журнала, до следующего такта: без агента имя некуда записать.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, tzinfo
from typing import TYPE_CHECKING, Any, Final

from awgbot.agent.identity import api as identity_api
from awgbot.bot.agent import SELF, Link, acting
from awgbot.bot.store import expiry
from awgbot.bot.ticks import Daily

if TYPE_CHECKING:
    from aiogram import Bot

log = logging.getLogger(__name__)

PROVIDER: Final = "telegram"
MAX_AGE: Final = timedelta(days=7)      # имя старше — переспросить у Telegram
LIMIT: Final = 500                      # наибольший предел выборки `identity.stale`
LABEL_MAX: Final = 128
HANDLE_MAX: Final = 64
AT: Final = (4, 30)
SPREAD_S: Final = 1800                  # 04:30 + до 30 минут
STARTUP: Final = (0.0, 0.0)             # на старте — сразу


def _name(chat: Any) -> tuple[str, str]:
    """(имя, короткое имя) из ответа `get_chat`: полное имя, иначе имя и фамилия, иначе короткое имя."""
    first = str(getattr(chat, "first_name", "") or "")
    last = str(getattr(chat, "last_name", "") or "")
    handle = str(getattr(chat, "username", "") or "").strip()
    # полное имя aiogram без имени — строка «None»: брать его только при имени
    full = str(getattr(chat, "full_name", "") or "") if first else ""
    name = full or " ".join(x for x in (first, last) if x) or handle
    return name.strip()[:LABEL_MAX], handle[:HANDLE_MAX]


async def refresh(bot: Bot, link: Link, *, now: datetime) -> int:
    """Один проход: имена давних привязок Telegram. Ответ — скольким обновлено."""
    identity: Any = link.of(identity_api.Api, "identity")
    with acting(SELF):
        try:
            refs = await identity.stale(PROVIDER, before=expiry.iso(now - MAX_AGE), limit=LIMIT)
        except Exception as e:                                   # noqa: BLE001 — до следующего такта
            log.warning("имена Telegram-аккаунтов: агент не отдал список (%s) — до следующего такта",
                        type(e).__name__)
            return 0
        done = 0
        for ref in refs:
            try:
                uid = int(ref.subject)
            except ValueError:
                continue                                         # не номер аккаунта — у Telegram его не спросить
            try:
                chat = await bot.get_chat(uid)
            except Exception as e:                               # noqa: BLE001 — остаётся прежнее имя
                log.info("имя Telegram-аккаунта %d не получено (%s)", uid, type(e).__name__)
                continue
            label, handle = _name(chat)
            if not label:
                continue
            try:
                if await identity.label_refresh(PROVIDER, ref.subject, label, handle):
                    done += 1
            except Exception as e:                               # noqa: BLE001 — без агента писать некуда
                log.warning("имена Telegram-аккаунтов: агент не принял имя (%s) — остаток до следующего такта",
                            type(e).__name__)
                break
    if done:
        log.info("имена Telegram-аккаунтов обновлены: %d", done)
    return done


def tick(bot: Bot, link: Link) -> Daily:
    """Такт имён: на старте и раз в сутки в 04:30 + до 30 минут по поясу показа."""
    async def job(now: datetime, tz: tzinfo) -> None:
        await refresh(bot, link, now=now)
    return Daily("tg_names", AT, SPREAD_S, STARTUP, job)


__all__ = ["LIMIT", "MAX_AGE", "refresh", "tick"]

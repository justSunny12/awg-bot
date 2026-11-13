"""backupnow.py — «💾 Сделать сейчас» сервера AWG над клиентом агента.

Копия — операциями модуля копий от нажавшего. Шаги и слова — прежние:

- состояние копий одним чтением: фразы нет — всплывашка «без ключевой фразы копию не сделать» (без
  «Готовлю…»), копия ждёт подключения шлюза, смены ключей линка или приглашения второго сервера —
  всплывашка, копия после них;
- «Готовлю резервную копию…» — ответом на нажатие, затем снятие копии (`make`); фраза пропала между
  чтением и снятием — та же строка, что всплывашка; иной отказ — строкой;
- канал — почта: письмо с копией (`mail`: подпись прежними словами и отметка события — в теле),
  ушло — «отправлена на <ящик>», не ушло — словами почты, в чат файл не идёт;
- канал — чат: каждый файл копии (`open`) — документом с подписью; не принял Telegram — строка с
  причиной, остальные файлы идут; дошёл хоть один — отметка события закрыта (`make_delivered`).

Каждое нажатие — новая копия, как прежде: действия идут без ключа повтора. Тот же ключ (раздел после
копии часто перерисовывается теми же байтами, и сообщение не меняется) отдал бы прежний исход — второе
нажатие не сняло бы копию и не отправило бы письмо.

Раздел после копии рисует вызывающий (`True` в ответе), как прежде: после письма и после файлов в чат;
после всплывашки и строки отказа снятия — нет.
"""
from __future__ import annotations

import logging
import os
from typing import Any, Final

from aiogram.types import BufferedInputFile

from awgbot.agent.backups.model import MAIL, NO_PHRASE
from awgbot.bot import keyboards as kb
from awgbot.bot import texts
from awgbot.bot.agent import AgentDown, ApiError, ids
from awgbot.bot.errors import error_line, error_text, spoken
from awgbot.bot.screens.profiles import bot_name
from awgbot.bot.texts.settings.backup import BACKUP_PREPARING, backup_busy_toast, backup_no_phrase, copy_caption

log = logging.getLogger("awgbot.settings")

EMAIL: Final = "email"


def _why(e: ApiError) -> str:
    return str(e.data.get("why") or "") if e.name == "failed" else ""


async def _read(agent: Any, name: str) -> bytes:
    """Файл копии по имени — дескриптором от модуля копий; читается целиком (копия — мегабайты)."""
    fd = await agent.backups.open(name)
    with os.fdopen(fd, "rb") as f:
        return f.read()


async def run(cb: Any, agent: Any) -> bool:
    """«💾 Сделать сейчас» (см. шапку); `True` — раздел перерисовать."""
    with ids.scope(ids.actor(), None):             # без ключа повтора — см. шапку
        return await _run(cb, agent)


async def _run(cb: Any, agent: Any) -> bool:
    st = await agent.backups.state()
    no_key = backup_no_phrase(st.has_slots)
    if not st.encryption:
        # копия только шифрованная, фразы нет — отказ всплывашкой, без «Готовлю…»
        await cb.answer(no_key, show_alert=True)
        return False
    if st.busy is not None:
        # идёт смена ключей линка (на диске .next/.prev), подключение или приглашение — копия после них
        await cb.answer(backup_busy_toast(st.busy.kind, st.busy.name), show_alert=True)
        return False
    await cb.answer(BACKUP_PREPARING)
    try:
        made = await agent.backups.make()
    except ApiError as e:
        if _why(e) == NO_PHRASE:
            await cb.message.answer(no_key, reply_markup=kb.hide_only())
            return False
        log.warning("бэкап сейчас: копия не собрана: %s %s", e.name, e.data, exc_info=not spoken(e))
        await cb.message.answer(error_line(e))     # сырой текст чужого исключения человеку не идёт
        return False
    if st.channel == EMAIL:
        try:
            to = await agent.backups.mail(made.made_at, made.names)
        except ApiError as e:
            if _why(e) != MAIL:
                raise
            await cb.message.answer(error_line(e, "🔴"))
            return True
        await cb.message.answer(texts.backup_mailed(to, len(made.names)), reply_markup=kb.hide_only())
        return True
    caption = copy_caption(made.caption, made.partial, await bot_name(cb.bot))
    sent = False
    for name in made.names:
        try:
            raw = await _read(agent, name)
            await cb.message.answer_document(BufferedInputFile(raw, filename=name), caption=caption or None)
            sent = True
        except AgentDown:
            raise
        except Exception as e:                     # noqa: BLE001 — сказать, а не молчать
            log.warning("бэкап сейчас: файл не отправлен: %s", e)
            reason = error_text(e) if isinstance(e, ApiError) else str(e)
            await cb.message.answer(texts.backup_not_sent(reason), reply_markup=kb.hide_only())
    if sent:
        await agent.backups.make_delivered(made.made_at)   # копия по событию уже не нужна
    return True


__all__ = ["run"]

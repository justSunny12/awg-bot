"""
handlers/fleet.py — набор обновлений в чате бота сервера AWG: одно живое
сообщение хода без звука, которое правится по ходу и закрывается итогом
(готово, набор откатился, откат не прошёл) с кнопками, — и то, что кнопкам
набора (handlers/fleetacts, над клиентом агента) пока даёт прежний слой.

Ход ведёт домен (domain/fleet) по тактам канала (runtime/linkserver/upd.py);
живое сообщение правит такт по номеру сообщения (`fleet_show` — крючок
слушателя канала, вне события чата). Мостом для кнопок:
  • текст живого сообщения нового хода — в нём причины хода и шлюзов словами,
    а план агента несёт причину неудачи ступени сервера без её данных (имя
    второго сервера, слова сбоя, данные проверки архива), и слов по нему не
    собрать теми же байтами;
  • такт набора сразу после кнопки — команды шлюзам уходят через слушатель
    канала в процессе сервера, у агента для бота такого действия нет;
  • снятие кнопки «В меню» у прежних окон итога — счёт снятий общий со стартом
    процесса (handlers/common).
Сервисы мост берёт из данных события (bot/screens/bridge), а не из рук
обработчика: переведённый обработчик о прежнем слое не знает.
"""
from __future__ import annotations

import logging
from typing import Any

from awgbot.bot import keyboards as kb
from awgbot.bot.handlers.common import call, dismiss_update_reports
from awgbot.bot.screens import bridge
from awgbot.bot.texts import fleet as ft

log = logging.getLogger("awgbot.fleet")


def _live(plan, services) -> str:
    """Ход обновления — живое сообщение, которое остаётся следом: ссылки на
    карточки шлюзов с «-n» (живое меню к этому времени уже ниже)."""
    from awgbot.bot import links
    return links.mark_new(ft.fleet_live(plan, bot_username=_user(services)))


def _user(services) -> str:
    return getattr(services, "bot_username", "") or ""


async def fleet_show(bot, services, out=None) -> None:
    """Живое сообщение хода — по текущему ходу; итог — с кнопками; затем
    уведомления такта (догон, откат сервера)."""
    run = await call(services.fleet_run)
    msg = run.get("msg") or []
    # итог прошлого хода не перерисовывается тактами вне хода (догон,
    # следование): только идущий ход и его последний такт
    active = run.get("state") in ("running", "rolling_back")
    if len(msg) == 2 and (out is None or (out.live and (active or out.final))):
        plan = await call(services.fleet_run_plan)
        state = run.get("state") or ""
        final = state not in ("running", "rolling_back")
        markup = kb.fleet_final(retry=state in ("rolled_back", "rollback_failed")) if final else None
        try:
            await bot.edit_message_text(_live(plan, services), chat_id=msg[0],
                                        message_id=msg[1], reply_markup=markup)
        except Exception as e:                            # noqa: BLE001 — не изменилось или удалено
            if "not modified" not in str(e):
                log.info("набор: живое сообщение не правится: %s", e)
        if final:
            await call(services.remember_update_report, msg[0], msg[1])
    if out is not None and out.notes:
        from awgbot.bot.notifier import send_notifications
        await send_notifications(bot, list(out.notes))


# ── мост кнопок набора (handlers/fleetacts) ─────────────────────────────────

def _legacy() -> Any:
    return bridge.get("services")


async def live_text() -> str:
    """Текст живого сообщения хода, который только что начался (план хода — с тегом хода)."""
    services = _legacy()
    return _live(await call(services.fleet_run_plan), services)


async def tick() -> None:
    """Такт набора сейчас, не дожидаясь расписания: шаг сервера, команды шлюзам, живое сообщение."""
    from awgbot.runtime.linkserver import upd as fleet_upd
    await fleet_upd.fleet_run_tick(_legacy())


async def dismiss_reports(bot) -> None:
    """Снять кнопку «В меню» у всех прошлых окон итога обновления (тексты остаются)."""
    await dismiss_update_reports(bot, _legacy())


__all__ = ["dismiss_reports", "fleet_show", "live_text", "tick"]

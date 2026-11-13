"""movebridge.py — что кнопки хода переезда, возврата и гостевого экземпляра (move, c9wait, guest)
ещё берут у прежнего слоя.

  • Живое сообщение хода правит такт автомата: исполнитель кортежей (действие «live») зовёт
    `refresh_live(bot, services)` вне события — клиента агента и актора у такта нет. Сборка прежняя:
    данные хода телом, а ход кончился — сообщение больше не правится (отметка в состоянии хода
    снимается здесь же).
  • Свой адрес сервера в диалогах возврата («запись вернётся на …»): тело резолвит его и запоминает
    последний удачный в состоянии записи (на случай, когда резолв не удастся) — чтение договора его
    не отдаёт. В событии — телом на сервисах из данных события (bot/screens/bridge); вне события
    сервисов нет — адреса нет, фразы о записи в диалоге тоже.
  • Экран «не ждать», карточка резерва гостевого экземпляра и корень его «⚙️ Настроек» вне события
    (реестр экранов без события) — прежней сборкой; в событии — над агентом (c9wait, guest).

Модуль уходит вместе с прежними сборками: адрес — когда тело перестанет писать при чтении, живое
сообщение — когда такт хода заговорит событием.
"""
from __future__ import annotations

import logging

from awgbot.bot.handlers.common import call
from awgbot.bot.keyboards import reserve as rkb
from awgbot.bot.screens import bridge
from awgbot.bot.texts.reserve import c9wait as ct, guest as gt, section as st_t

log = logging.getLogger("awgbot.handlers.settings")


async def refresh_live(bot, services) -> None:
    """Такт автомата: перерисовать живое сообщение хода, если оно есть."""
    d = await call(services.reserve_move_live)
    msg = d.get("msg") or []
    if len(msg) != 2:
        return
    done = d.get("state") in ("away", "home")
    try:
        # итог — с кнопкой назад в раздел: сообщение хода было живым меню, без кнопок админ в тупике
        await bot.edit_message_text(st_t.move_live(d), chat_id=int(msg[0]), message_id=int(msg[1]),
                                    reply_markup=rkb.after_move() if done else None)
    except Exception as e:                                # noqa: BLE001 — не изменилось, удалено
        if "not modified" not in str(e):
            log.info("резерв: живое сообщение хода не поправлено: %s", e)
    if done:
        # ход закончен — сообщение больше не правим
        await call(services.rsv_update, "rsv_out", msg=[])


async def own_ip() -> str:
    """Свой адрес сервера для диалогов возврата у основы — телом, как прежний диалог."""
    found = bridge.get("services")
    if found is None:
        return ""
    return str(await call(found.reserve_own_ip) or "")


async def guest_own_ip(record: str) -> str:
    """Адрес основы для диалога возврата у гостевого экземпляра: есть запись — телом; отказ
    резолва или состояния — пусто, как у прежней карточки."""
    found = bridge.get("services")
    if found is None or not record:
        return ""
    try:
        return str(await call(found.reserve_own_ip) or "")
    except Exception:                                     # noqa: BLE001 — как у прежней карточки: адреса нет
        return ""


async def c9_screen(services):
    """(text, markup) экрана «не ждать» вне события; отметки нет — пояснение и только «Назад»."""
    v = await call(services.reserve_c9_wait_view)
    name = await call(services.reserve_peer_name)
    return ct.screen_text(v, name), rkb.c9_wait(can_drop=bool(v))


async def guest_screen(services):
    """(text, markup) карточки резерва гостевого экземпляра вне события."""
    d = await call(services.guest_screen_data)
    return gt.card_text(d), rkb.guest_card(can_return=bool(await call(services.guest_can_return)))


async def settings_root_text(services) -> str:
    """Текст корня «⚙️ Настроек» на резерве — карточка резерва (Т-РГ3); GUEST.root_text. В событии —
    над агентом, вне события — прежней сборкой."""
    agent = bridge.get("agent")
    if agent is not None:
        from .guest import root_text
        return await root_text(agent)
    return gt.settings_text(await call(services.guest_screen_data))


__all__ = ["c9_screen", "guest_own_ip", "guest_screen", "own_ip", "refresh_live", "settings_root_text"]

"""events.py — события канала пары в чат: подключился / заново / с двух адресов
(хвосты Т-Р2), код у принявшего (Т-Р6), не совпал, отказ, срок, итог (Т-Р8)
и аварийный код (Т-Р18) со звуком, сообщение с кодом — удаляется через
10 минут."""
from __future__ import annotations

from html import escape
import asyncio
import logging

from awgbot.bot import keyboards as kb
from awgbot.bot.keyboards import reserve as rkb
from awgbot.bot.texts.reserve import notices, pairing as pt, section as st_t
from awgbot.common import config
from awgbot.domain.services import ServiceError

from . import codemsg
from .codemsg import CODE_TTL, _delete_later
from .livemsg import edit_live as _edit

log = logging.getLogger("awgbot.handlers.settings")


async def send_code(bot, services, *, renewed_why: str = "") -> None:
    """Аварийный код — отдельным сообщением со звуком, удаляется через 10 минут (после сопряжения и
    по такту; кнопки «🆘 Аварийный код» берут код у агента — codes.py)."""
    code = await asyncio.to_thread(services.reserve_code)
    if not code:
        return
    email = bool(await asyncio.to_thread(getattr(services, "email_configured", lambda: False)))
    sent = await codemsg.post(bot, config.ADMIN_ID, code, email=email, why=renewed_why)
    if sent is None:
        return
    await asyncio.to_thread(services.reserve_code_shown)
    asyncio.get_running_loop().create_task(_delete_later(bot, sent.chat.id, sent.message_id))


async def on_event(bot, services, event: str, st: dict, extra: dict) -> None:
    role = str((st or {}).get("role") or "inviter")
    if event in ("connected", "reconnected", "two", "old"):
        await _edit(bot, st, pt.invite_message(st, str(st.get("token") or "")), rkb.invite_message(str(st.get("id") or "")))
        return
    if event == "code":
        await _edit(bot, st, pt.code_message(str(st.get("peer_name") or "второго сервера"), str(extra.get("code") or "")),
                    rkb.accept_message())
        return
    if event == "wrong":
        # код остаётся на экране: пригласивший опечатался, диктовать нужно тот же
        await _edit(bot, st, pt.code_message(str(st.get("peer_name") or "второго сервера"), str(extra.get("code") or "")) + "\n\n"
                    + pt.code_wrong(int(extra.get("left") or 0)), rkb.accept_message())
        return
    if event == "linked":
        peer = st or {}
        name, bot_user = str(peer.get("name") or "резерв"), str(peer.get("bot_username") or "")
        inv_msg = extra.get("msg")
        if not inv_msg or not await _edit(bot, {"msg": inv_msg}, notices.linked(name, bot_user), rkb.final()):
            await bot.send_message(config.ADMIN_ID, notices.linked(name, bot_user), reply_markup=kb.hide_only())
        await send_code(bot, services)
        return
    if event == "no_answer":
        await _edit(bot, st, pt.no_answer(str(extra.get("host") or ""), int(extra.get("port") or 0)), rkb.accept_message())
        return
    if event == "refused":
        said = str(extra.get("text") or "")
        # отказ со своими словами (пригласившего нужно обновить): слова причины, а не общие по коду —
        # по коду `old` они говорили бы о версии ЭТОГО сервера
        text = f"⛔ {escape(said)}" if said else notices.refused_by_inviter(str(extra.get("why") or ""))
        await _edit(bot, st, text, rkb.final())
        return
    if event == "expired":
        text = pt.invite_expired(st) if role == "inviter" else notices.refused_by_inviter("expired")
    elif event == "cancel":
        text = pt.INVITE_CANCELLED if role == "inviter" else notices.refused_by_inviter("cancel")
    elif event == "code_refused":
        text = pt.CODE_REFUSED if role == "inviter" else notices.refused_by_inviter("code")
    elif event == "replaced":
        text = pt.INVITE_STALE if role == "inviter" else notices.refused_by_inviter("replaced")
    else:
        text = notices.refused_by_inviter(event)
    await _edit(bot, st, text, rkb.final())


def make_on_event(bot, services):
    async def _on_event(event: str, st: dict, extra: dict) -> None:
        try:
            await on_event(bot, services, event, st or {}, extra or {})
        except ServiceError as e:
            log.info("резерв: событие «%s»: %s", event, e)
    return _on_event


__all__ = ["CODE_TTL", "make_on_event", "on_event", "send_code", "st_t"]

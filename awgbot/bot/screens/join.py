"""join.py — сообщение подключения шлюза над модулем слотов агента.

Тексты сообщения подключения (`bot/texts/routing/join.py`) читают запись сопряжения словарём прежней
сборки: `slot`, `id`, `kind`, `state`, `name`, `version`, `kit`, `expires`, `endpoints`, `hosts`
(адрес → имя хоста), `msg`, `bot` («off» — без бота) и `ref` — имя слота ссылкой на его карточку, пока
строка слота есть. Здесь этот словарь собирается из вида записи договора (`slots.join`, ответы команды,
кода и отмены) — те же ключи и значения, тексты не меняются.

Сообщение подключения — обычное сообщение, не живое меню: его правит ход сопряжения по номеру, и
навигация по боту не снимает с него «✏️ Ввести код».
"""
from __future__ import annotations

import logging
from typing import Any

from awgbot.agent.slots.join.model import JoinRec
from awgbot.render import words as _words

log = logging.getLogger("awgbot.handlers.settings")


def legacy(rec: JoinRec, bot: str = "") -> dict[str, Any]:
    """Запись сопряжения словарём прежней сборки; `bot` — имя бота для ссылки на карточку слота."""
    st: dict[str, Any] = {
        "slot": int(rec.slot), "id": str(rec.join), "kind": rec.kind, "state": rec.state, "name": rec.name,
        "version": rec.version, "kit": rec.kit, "expires": rec.expires, "endpoints": list(rec.endpoints),
        "hosts": {h.addr: h.host for h in rec.hosts},
        "msg": [] if rec.msg is None else [int(rec.msg.chat), int(rec.msg.message)],
    }
    if rec.no_bot:
        st["bot"] = "off"
    st["ref"] = _words.linked(_words.gw_ref(rec.name, "", slot=int(rec.slot) if rec.row else 0), bot)
    return st


async def edit_msg(bot: Any, st: dict[str, Any], text: str, markup: Any = None) -> None:
    """Поправить сообщение подключения записи `st`; его нет (удалено, не изменилось) — ничего."""
    msg = st.get("msg") or []
    if len(msg) != 2:
        return
    try:
        await bot.edit_message_text(text, chat_id=int(msg[0]), message_id=int(msg[1]), reply_markup=markup)
    except Exception as e:                                # noqa: BLE001 — удалено, не изменилось
        if "not modified" not in str(e):
            log.info("сопряжение: сообщение подключения не поправлено: %s", e)


__all__ = ["edit_msg", "legacy"]

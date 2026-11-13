"""gwjoinhook.py — правка сообщения подключения шлюза по ходу сопряжения: крючок слушателя канала.

Слушатель канала зовёт крючок вне события бота (шлюз подключился, заново, с двух адресов, прежним
агентом; срок вышел, не доведено, возврат не удался; готово; итог отмены и кода, повторённый тактом):
клиента агента и актора здесь нет, поэтому запись, команда и итог читаются прежним слоем, как при
сборке процесса. Сообщение подключения правится по номеру — это не уведомление: второе сообщение без
звука о незавершённом подключении и о неудачном возврате теперь выпускает событием само тело модуля
сопряжения, крючок только правит сообщение. Слушателю крючок ставит сборка процесса (`set_on_join`).
"""
from __future__ import annotations

from awgbot.bot import keyboards as kb
from awgbot.bot.handlers.common import call
from awgbot.bot.screens import join as view
from awgbot.bot.texts.routing import join as jt
from awgbot.render import words as _words


async def _with_ref(services, st: dict) -> dict:
    """Запись с именем-ссылкой на карточку слота (если строка слота есть)."""
    if not st:
        return st
    slot = int(st.get("slot") or 0)
    has_row = await call(services.db.gateway, slot) is not None if slot else False
    ref = _words.linked(_words.gw_ref(str(st.get("name") or ""), "", slot=slot if has_row else 0),
                        getattr(services, "bot_username", "") or "")
    return {**st, "ref": ref}


async def on_join_event(bot, services, event: str, st: dict, extra: dict) -> None:
    """Шлюз подключился, заново, с двух адресов; срок вышел; не доведено;
    готово; возврат после неудачного — по причине закрытия."""
    st = await _with_ref(services, st)
    if event in ("connected", "reconnected", "two", "version"):
        if st.get("state") == "accepted":
            # код уже верный (перезапуск сервера, сессия заново) — сообщение не
            # откатывается к команде
            await view.edit_msg(bot, st, jt.join_accepted(st), kb.gwjoin_final())
            return
        # токена в записи нет — команда собирается заново из конфигов линка
        cmd = await call(services.gwjoin_command_for, st)
        if not cmd:
            return
        await view.edit_msg(bot, st, jt.join_message(st, cmd, event=event),
                            kb.gwjoin_message(st["slot"], st["id"], replace=st.get("kind") != "new"))
        return
    final = {"expired": jt.join_expired, "stuck": jt.join_stuck, "stale": jt.join_stale,
             "cancel": jt.join_cancelled, "code": jt.join_refused}.get(event)
    if final is not None:
        await view.edit_msg(bot, st, final(st), kb.gwjoin_final())
        return
    if event == "revert_failed":
        # такт не вернул линк под токен — честно, один раз; повторы — молча
        await view.edit_msg(bot, st, jt.join_revert_failed(st, str(extra.get("err") or "")), kb.gwjoin_final())
        return
    if event == "done":
        version, bot_name = await call(services.gwjoin_done_info, int(st["slot"]))
        await view.edit_msg(bot, st, jt.join_done(st, version, bot_name), kb.gwjoin_final())


__all__ = ["on_join_event"]

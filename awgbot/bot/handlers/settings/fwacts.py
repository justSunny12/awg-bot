"""fwacts.py — действия раздела «🛡 SSH-доступ» сервера AWG над клиентом агента: фильтр снаружи,
снятие адреса из списка, подтверждение и откат проверки входа.

Из чата всё применяется сразу, без пробы со сроком: чат от SSH не зависит, и любое действие
отменяется той же кнопкой. Пробу начинает команда терминала (`awg-bot firewall setup`); под её
сообщением в чате два действия — confirm («Подтвердить») и rollback («Откатить сейчас»), кнопки
несут номер пробы; те же действия есть в терминале. Итог пробы приходит новым сообщением со звуком и
с одной кнопкой «Скрыть», сообщение о её начале при этом уходит. Кнопка отката, нажатая после конца
пробы, ничего не откатывает: сообщение тихо правится тем, чем проба кончилась на самом деле. Кнопки
под сообщением прежнего выпуска (без номера пробы) идущую пробу не трогают.

Каждое действие — операция модуля фильтра от нажавшего под ключом нажатия; что вокруг (слово шлюзам
об адресах администратора, «SMB в туннеле» за фильтром, своя правка настроек, итог пробы, снятой
выключением) модуль делает сам. Слова отказа — те, что говорил прежний слой: отказ модуля — реестром
отказов (bot/texts/refusals/firewall.py); отказ службы хоста — её словами по данным отказа, у
включения и подтверждения — как есть, у прочих — «Не вышло: …». Раздел после действия — одной пачкой
(bot/screens/firewall).

Регистрируется на роутер раздела настроек раньше общего `do_action`; место в порядке держит импорт
этого файла из inputs.py.
"""
from __future__ import annotations

import logging
from typing import Any

from aiogram import F
from aiogram.types import CallbackQuery
from awgbot.agent.firewall.model import ABSENT, TRIAL_GONE
from awgbot.bot import keyboards as kb
from awgbot.bot import texts, ui
from awgbot.bot.callbacks import SetCB
from awgbot.bot.errors import error_text, spoken
from awgbot.bot.handlers.common import edit
from awgbot.bot.inputs import parse_uint
from awgbot.bot.screens import firewall as fws
from awgbot.bot.texts.refusals import firewall as fwwords
from awgbot.bot.texts.settings.firewall import TRIAL_NONE, trial_confirm_toast, trial_end_text, trial_rollback_toast
from awgbot.proto.errors import ApiError

from ._router import router

log = logging.getLogger("awgbot.handlers.settings")

SEC = "fw"
NONE = "none"                    # итога нет: проверка уже кончилась, а чем — этой кнопке не отдаётся
# отказ службы хоста у этих действий прежний слой говорил её словами как есть (они шли его отказом со
# словами); у прочих — сбоем действия, «Не вышло: …»
_PLAIN = frozenset({"on", "confirm"})


def _gone(e: ApiError) -> bool:
    return e.name == "failed" and e.data.get("why") == TRIAL_GONE


def _said(e: ApiError, key: str) -> str:
    """Слова отказа действия `key` для всплывашки (см. шапку); отказ без слов — наверх."""
    found = fwwords.host(e.name, e.data)
    if found is not None:
        if key in _PLAIN:
            return found
        log.warning("firewall %s: %s", key, found)
        return f"Не вышло: {found}"
    if not spoken(e):
        raise e
    return error_text(e)


async def _view(cb: CallbackQuery, agent: Any) -> dict[str, Any]:
    return await fws.view(agent, await fws.bot_name(cb.bot))


async def _remove(agent: Any, entry: str) -> None:
    """Убрать адрес действием модуля. Такого адреса в списке уже нет — модуль отказывает до правки, и
    итог для человека тот же, что у снятого: адреса в списке нет."""
    try:
        await agent.firewall.allow_remove([entry])
    except ApiError as e:
        if not (e.name == "failed" and e.data.get("why") == ABSENT):
            raise


@router.callback_query(SetCB.filter((F.sec == SEC) & (F.act == "do")))
async def firewall_action(cb: CallbackQuery, callback_data: SetCB, agent):
    """Кнопки раздела и проверки входа (см. шапку)."""
    key, val = callback_data.key, callback_data.val
    if key in ("confirm", "rollback"):
        await _trial(cb, agent, key, parse_uint(val) or 0)
        return
    try:
        if key == "on":
            await agent.firewall.enable()
            await cb.answer(texts.FIREWALL_ON_ALERT, show_alert=True)
        elif key == "off":
            await agent.firewall.disable()
            await cb.answer("Фильтр снят")
        elif key == "del":
            # val — номер записи в списке (см. keyboards.settings_firewall). Список мог измениться с
            # момента отрисовки: тогда честно скажем, а не удалим соседа по сдвинувшемуся номеру.
            st = await _view(cb, agent)
            allow = st.get("raw_allow", [])
            num, _dot, tag = (val or "").partition(".")
            idx = parse_uint(num)
            if idx is None or idx >= len(allow) or tag != kb.entry_tag(allow[idx]):   # без метки — не наша кнопка
                await cb.answer(ui.Toast.list_changed, show_alert=True)
                await edit(cb, *fws.parts(st, cb.message.chat.id))
                return
            entry = allow[idx]
            await _remove(agent, entry)
            await cb.answer(ui.toast(f"{entry} убран"))
        else:
            await cb.answer(ui.Toast.stale, show_alert=True)
            return
    except ApiError as e:
        await cb.answer(ui.toast(_said(e, key)), show_alert=True)
    await edit(cb, *fws.parts(await _view(cb, agent), cb.message.chat.id))


# ── кнопки под сообщением проверки входа ─────────────────────────────────────
def _not_mine(trial: int, done: Any) -> tuple[str, str, bool]:
    """Кнопка не идущей проверки: ничего не подтверждено. Проверка с этим номером кончилась — её
    настоящий итог (тихо); номера нет или итог не её — текста нет."""
    mine = done if trial and done is not None and int(done.id) == int(trial) else None
    return trial_confirm_toast(NONE), (trial_end_text(mine) if mine is not None else ""), False


async def _confirm(agent: Any, trial: int) -> tuple[str, str, bool]:
    """«✅ Подтвердить» — то же, что `awg-bot firewall confirm`: (всплывашка, итог, итог ещё не
    сообщался). Кнопка без номера проверки или с номером не идущей ничего не подтверждает: чужая кнопка
    идущую проверку не трогает."""
    if not trial:
        return _not_mine(trial, None)
    cur, done = await agent.batch(agent.firewall.trial.call(), agent.firewall.last.call())
    if cur is None or int(cur.id) != int(trial):
        return _not_mine(trial, done)
    try:
        # номер — и в само подтверждение: проверка могла смениться, пока ждали замок
        end = await agent.firewall.confirm(int(trial))
    except ApiError as e:
        if not _gone(e):
            raise
        return _not_mine(trial, await agent.firewall.last())
    # итог — в ответе этой кнопки: модуль закрыл его сообщённым, такт его не повторит
    return trial_confirm_toast(end.outcome), trial_end_text(end), True


async def _rollback(agent: Any, trial: int) -> tuple[str, str, bool]:
    """«↩️ Откатить сейчас»: (всплывашка, итог, итог ещё не сообщался — проверка кончилась этим нажатием
    или раньше без свидетелей). Проверка с этим номером кончилась раньше — её настоящий итог, ничего не
    откатывается: принятый фильтр остаётся. Номера нет — ничего не откатывается и текста нет."""
    if not trial:
        return trial_rollback_toast(NONE), "", False
    try:
        rb = await agent.firewall.rollback(int(trial))
    except ApiError as e:
        if not _gone(e):
            raise
        return trial_rollback_toast(NONE), TRIAL_NONE, False
    return trial_rollback_toast(rb.end.outcome), trial_end_text(rb.end), bool(rb.fresh)


async def _trial(cb: CallbackQuery, agent: Any, key: str, trial: int) -> None:
    try:
        toast, text, loud = await (_confirm(agent, trial) if key == "confirm" else _rollback(agent, trial))
    except ApiError as e:
        # проверка идёт дальше: её сообщение и кнопки остаются, подтверждение можно повторить
        await cb.answer(ui.toast(_said(e, key)), show_alert=True)
        return
    await cb.answer(toast)
    if not text:
        # кнопка без номера проверки — под сообщением прежнего выпуска: действия за ней нет
        try:
            await cb.message.edit_reply_markup(reply_markup=kb.hide_only())
        except Exception:                                 # noqa: BLE001
            pass
        return
    if not loud:
        # итог этой проверки уже приходил: под сообщением кнопка отката осталась по ошибке — оно тихо
        # заменяется итогом, ничего не откатывается
        await edit(cb, text, kb.hide_only())
        return
    # итог — новым сообщением со звуком (правка беззвучна); сообщение проверки — прочь
    await cb.message.answer(text, reply_markup=kb.hide_only())
    try:
        await cb.message.delete()
    except Exception:                                     # noqa: BLE001 — слишком старое: хотя бы без кнопок
        await edit(cb, text, kb.hide_only())


__all__ = ["firewall_action"]

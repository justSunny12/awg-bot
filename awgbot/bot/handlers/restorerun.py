"""restorerun.py — «♻️ Восстановить» и отказ от вопроса над клиентом агента.

Восстановление отложенной копии — операции модуля копий от нажавшего: что можно начинать
(`restore_ready`), подготовка (`restore_prepare`: выпуск копии, файл на месте восстановления), запуск
службой хоста (`restore_start`), отказ от отложенной копии (`restore_drop`). Шаги и слова — прежние:

- повтор, пока идёт подготовка или восстановление уже запущено, — «уже восстанавливаю» всплывашкой;
  флаг ставится до первого ожидания (обновления aiogram идут параллельно, и двойное нажатие иначе
  проходило бы проверку дважды) и живёт, пока процесс бота жив, если восстановление запущено;
- кнопка прежнего вопроса — «эта кнопка от прежнего файла», файла уже нет — «файл уже не у меня»,
  замок установки занят — «восстановление не запущено» строкой; всё это — до ответа на нажатие:
  подготовка с выпуском копии бывает дольше, чем Telegram ждёт ответа на нажатие;
- подготовка не прошла — «восстановление не запущено» словами отказа, вопрос остаётся живым и кнопку
  можно нажать снова. Поэтому подготовка идёт без ключа повтора: тот же ключ (то же сообщение
  вопроса, оно не перерисовывается) отдал бы прежний отказ, а не новую попытку; от двух подготовок
  сразу бережёт флаг выше и флаг процесса у агента;
- подготовлено — диалог закрыт, кнопка с вопроса снята, «восстанавливаю» сказано до запуска: запуск
  ставит службу хоста, а восстановление само остановит службу; ответ запуска приходит раньше;
- служба хоста запуск не приняла — следом «не запущено» её словами, и вопрос закрыт: отложенная копия
  с ключами на диске не задерживается.

Флаг «запущено» у бота — по клиенту агента (один на процесс бота), а не общий с прежним слоем: тот же
флаг агента (`restore_ready.running`) кнопка читает сама.
"""
from __future__ import annotations

import weakref
from typing import Any, Final

from awgbot.bot import texts, ui
from awgbot.bot.agent import ApiError, ids
from awgbot.bot.errors import error_text, spoken
from awgbot.bot.texts.settings.backup import restore_not_launched

FP_LEN: Final = 12                                 # отпечаток файла вопроса — начало sha256, как у договора
NO_FILE: Final = "no_file"
RUNNING: Final = "running"
LAUNCH: Final = "launch"

# восстановление этого процесса бота готовится или запущено — по клиенту агента процесса
_running: "weakref.WeakKeyDictionary[Any, bool]" = weakref.WeakKeyDictionary()


def _why(e: ApiError) -> str:
    return str(e.data.get("why") or "") if e.name == "failed" else ""


async def _said(cb: Any, e: ApiError) -> bool:
    """Отказ подготовки или запуска — строкой под вопросом; `False` — слов нет (наверх)."""
    why = _why(e)
    if why == RUNNING:
        await cb.message.answer(texts.RESTORE_ALREADY)
    elif why == NO_FILE:
        await cb.message.answer(ui.Toast.no_file)
    elif spoken(e):
        await cb.message.answer(restore_not_launched(error_text(e)))
    else:
        return False
    return True


async def run(cb: Any, agent: Any, state: Any, fp: str = "") -> None:
    """«♻️ Восстановить»: кнопка — того самого файла (отпечаток в кнопке и в данных вопроса)."""
    if _running.get(agent):
        await cb.answer(ui.toast(texts.RESTORE_ALREADY), show_alert=True)
        return
    _running[agent] = True
    launched = False
    try:
        data = await state.get_data()
        fp = fp or str(data.get("restore_fp") or "")
        ready = await agent.backups.restore_ready(fp) if len(fp) == FP_LEN else None
        if ready is not None and ready.running:
            await cb.answer(ui.toast(texts.RESTORE_ALREADY), show_alert=True)
            return
        if fp and data.get("restore_fp") and fp != data["restore_fp"]:
            await cb.answer(ui.toast(texts.RESTORE_OTHER_FILE), show_alert=True)   # вопрос о прежнем файле
            return
        if ready is None or not ready.file:
            await cb.answer(ui.Toast.no_file, show_alert=True)
            return
        if ready.install_busy:
            # замок установки занят (обновление, фиксация, откат): вопрос жив, нажать можно позже
            await cb.answer()
            await cb.message.answer(restore_not_launched(texts.RESTORE_INSTALL_BUSY))
            return
        launched = await _launch(cb, agent, state, fp)
    finally:
        if not launched:
            _running.pop(agent, None)             # не запустилось — кнопку можно нажать снова


async def _launch(cb: Any, agent: Any, state: Any, fp: str) -> bool:
    """Подготовка и запуск; `False` — не запустилось."""
    await cb.answer()
    try:
        with ids.scope(ids.actor(), None):         # без ключа повтора — см. шапку
            await agent.backups.restore_prepare(fp)
    except ApiError as e:
        if not await _said(cb, e):
            raise
        return False                               # вопрос остаётся живым
    await state.clear()                            # диалог закрыт фактом подготовки, не раньше
    try:
        await cb.message.edit_reply_markup(reply_markup=None)
    except Exception:                              # noqa: BLE001 — сообщение удалено или старое
        pass
    await cb.message.answer(texts.RESTORE_STARTED)
    try:
        await agent.backups.restore_start(fp)
    except ApiError as e:
        if _why(e) == LAUNCH:
            # служба хоста запуск не приняла: «восстанавливаю» уже сказано — следом сказать, что не запущено
            await cb.message.answer(restore_not_launched(error_text(e)))
            await agent.backups.restore_drop(fp)   # вопрос закрыт: файл с ключами на диске не задерживается
            return False
        if not await _said(cb, e):
            raise
        return False
    return True


async def drop(agent: Any, fp: str) -> None:
    """Отказ от вопроса: отложенная копия (и подготовленное из неё) — прочь."""
    if len(fp) == FP_LEN:
        await agent.backups.restore_drop(fp)


__all__ = ["FP_LEN", "drop", "run"]

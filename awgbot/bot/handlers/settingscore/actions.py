"""actions.py — часть пакета settingscore (см. __init__): тумблер, бэкап сейчас, канал бэкапа, парольная фраза."""
from __future__ import annotations

import logging
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, FSInputFile, Message
from awgbot.bot import keyboards as kb
from awgbot.bot import ui
from awgbot.bot import texts
from awgbot.bot.states import BackupPassphrase
from awgbot.bot.errors import error_line, spoken
from awgbot.bot.handlers.common import call
from .base import Hooks, ask

log = logging.getLogger("awgbot.settings")


# ── тумблер ──────────────────────────────────────────────────────────────────

async def toggle_bool(cb: CallbackQuery, services, hooks: Hooks, key: str, sec: str,
                      after_set=None) -> None:
    """Инвертировать bool в conf и перерисовать раздел. email_fallback без
    ящика не включается — предлагаем настроить, а не молча отказываем: правило
    у модуля настроек агента (отказ `NoMailbox`), здесь — та же проверка заранее.
    after_set(key) — что применить сразу после записи (у основного —
    реконсиляция маршрутизации). Значение читает и пишет модуль настроек агента."""
    from awgbot.bot.handlers.common import edit
    from awgbot.bot.sections import conf
    held_conf = await conf.read(services, [key])
    if key == "notifications.email_fallback" and not held_conf.get_bool(key, False) \
            and not await call(services.email_configured):
        await edit(cb, texts.email_not_configured(sec), hooks.email_offer_kb(sec))
        await cb.answer()
        return
    # дефолт тумблера — по ключу: у большинства «включено», но у ключей с
    # дефолтом «выключено» первое нажатие иначе записало бы «выкл»
    from awgbot.bot import sections
    d = sections.default(key)
    # Ключ приходит из кнопки: тумблер переворачивает только то, что уже тумблер
    # (или ещё не записано). Иначе нажатие с чужим ключом записало бы «вкл/выкл»
    # поверх строки, числа или целого раздела настроек.
    held = held_conf.get(key, None)
    words = ("1", "0", "true", "false", "yes", "no", "on", "off", "")       # так тумблер пишут в файле руками
    if held is not None and not isinstance(held, bool) and str(held).strip().lower() not in words:
        await cb.answer()
        return
    cur = held_conf.get_bool(key, True if d is None else bool(d))
    try:
        await conf.write(services, key, not cur)
    except conf.NoMailbox:
        # ящик отключили между проверкой и записью — тот же вопрос, что при проверке заранее
        await edit(cb, texts.email_not_configured(sec), hooks.email_offer_kb(sec))
        await cb.answer()
        return
    except conf.Invalid:
        await cb.answer()                                  # агент тумблером его не считает — как чужой ключ выше
        return
    except conf.Unwritable as e:
        await cb.answer(ui.toast(e), show_alert=True)
        return
    if after_set is not None:
        await after_set(key)
    await hooks.render(cb, services, sec)
    await cb.answer(texts.toggle_toast(key, not cur))      # итог — всплывашкой: «Тихие часы: вкл»


# ── резервные копии ──────────────────────────────────────────────────────────

async def backup_now(cb: CallbackQuery, services, hooks: Hooks) -> None:
    """«Бэкап сейчас» сервера AWG: в почту, если канал — почта, иначе файлами в чат.
    В событии с клиентом агента — операциями модуля копий (handlers/backupnow), раздел
    после — здесь; вне события — прежним слоем."""
    from awgbot.bot.screens import backups as bscreen
    agent = bscreen.agent_of_event()
    if agent is not None:
        from awgbot.bot.handlers import backupnow
        if await backupnow.run(cb, agent):
            await hooks.render(cb, services, "backup")
        return
    from awgbot.infra import mail
    from awgbot.domain.backup.crypto import BackupKeyMissing
    from awgbot.domain.notices import backup as nb
    no_key = nb.no_phrase_line(bool(await call(services.db.gateways)))
    if not await call(services.backup_encryption_enabled):
        # копия только шифрованная, фразы нет — отказ всплывашкой, без «Готовлю…»
        await cb.answer(no_key, show_alert=True)
        return
    busy = await call(services.backup_rekey_busy)
    if busy is not None:
        # идёт смена ключей линка: на диске .next/.prev — копия после неё
        await cb.answer(nb.rekey_wait_toast(busy.name, joining=busy.joining), show_alert=True)
        return
    from awgbot.bot.texts.settings.backup import BACKUP_PREPARING
    await cb.answer(BACKUP_PREPARING)
    from awgbot.render import timeutil as _tu
    made_at = _tu.to_iso(_tu.now())
    try:
        paths = await call(services.make_backup)
    except BackupKeyMissing:
        await cb.message.answer(no_key, reply_markup=kb.hide_only())
        return
    except Exception as e:                            # noqa: BLE001
        log.warning("бэкап сейчас: копия не собрана: %s", e, exc_info=not spoken(e))
        await cb.message.answer(error_line(e))         # сырой текст чужого исключения человеку не идёт
        return
    caption = await call(services.backup_caption)
    if await call(services.backup_channel) == "email":
        try:
            await call(services.email_send_backup, paths, caption)
            acc = await call(services.email_account)
            await cb.message.answer(texts.backup_mailed(acc.login if acc else "", len(paths)),
                                    reply_markup=kb.hide_only())
            await call(services.backup_event_covered, made_at)       # копия по событию уже не нужна
        except mail.MailError as e:
            await cb.message.answer(error_line(e, "🔴"))
        await hooks.render(cb, services, "backup")
        return
    sent = False
    for p in paths:
        try:
            await cb.message.answer_document(FSInputFile(p), caption=caption or None)
            sent = True
        except Exception as e:                        # noqa: BLE001 — сказать, а не молчать
            log.warning("бэкап сейчас: файл не отправлен: %s", e)
            await cb.message.answer(texts.backup_not_sent(str(e)), reply_markup=kb.hide_only())
    if sent:
        await call(services.backup_event_covered, made_at)       # копия по событию уже не нужна
    await hooks.render(cb, services, "backup")


async def set_backup_channel(cb: CallbackQuery, services, hooks: Hooks, val: str) -> None:
    """telegram | email; почта — только с настроенным ящиком и шифрованием. Пишет модуль
    настроек агента; ящик и фразу в событии с клиентом агента читает одной пачкой
    модулей почты и копий (`screens.backups`), вне события — прежний слой."""
    from awgbot.bot.sections import conf
    if val not in ("telegram", "email"):
        await cb.answer(ui.Toast.stale, show_alert=True)
        return
    if val == "email":
        from awgbot.bot.screens import backups as bscreen
        agent = bscreen.agent_of_event()
        if agent is not None:
            configured, encryption = await bscreen.channel_gate(agent)
        else:
            configured, encryption = await call(services.email_configured), None
        if not configured:
            from awgbot.bot.handlers.common import edit
            await edit(cb, texts.email_not_configured("backup"), hooks.email_offer_kb("backup"))
            await cb.answer()
            return
        if encryption is None:
            encryption = await call(services.backup_encryption_enabled)
        if not encryption:
            await cb.answer(texts.backup_needs_encryption(hooks.br), show_alert=True)
            return
    try:
        await conf.write(services, "app.scheduler.backup_channel", val)
    except conf.Invalid:
        await cb.answer(ui.Toast.stale, show_alert=True)
        return
    except conf.Unwritable as e:
        await cb.answer(ui.toast(e), show_alert=True)
        return
    await hooks.render(cb, services, "backup")
    await cb.answer(texts.cycle_toast("app.scheduler.backup_channel", val))


async def passphrase_start(cb: CallbackQuery, services, hooks: Hooks, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(BackupPassphrase.first)
    await ask(cb, services, state, texts.BACKUP_ASK_PASSPHRASE, "backup")
    await cb.answer()


async def _take_secret_message(message: Message) -> str:
    text = (message.text or "").strip()
    try:
        await message.delete()
    except Exception:                                  # noqa: BLE001
        pass
    return text

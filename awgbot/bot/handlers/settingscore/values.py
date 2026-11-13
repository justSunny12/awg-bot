"""values.py — часть пакета settingscore (см. __init__): ввод значения настройки с проверками.

Значения читает и пишет модуль настроек агента (`bot/sections/conf`). Проверки ввода
здесь — те же, что прежде, и со словами для человека; агент проверяет записываемое по
своей таблице ещё раз."""
from __future__ import annotations

from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from awgbot.bot import store
from awgbot.bot import ui
from awgbot.bot import texts
from awgbot.bot.callbacks import SetCB
from awgbot.bot.errors import error_line
from awgbot.bot.states import SettingsInput
from awgbot.bot.handlers.common import call, reask
from .base import Hooks, ask, after_input


# ── ввод значения ────────────────────────────────────────────────────────────

async def start_edit(cb: CallbackQuery, services, hooks: Hooks, state: FSMContext,
                     key: str, sec: str) -> bool:
    """Открыть ввод значения key; False — ключ неизвестен (старая клавиатура)."""
    from awgbot.bot import sections
    from awgbot.bot.sections import conf
    from awgbot.domain.services.traffic import bonus
    if sections.bounds(key) is None and key not in texts.SETTINGS_TEXT and key not in ("backup_when", bonus.SETTING):
        await cb.answer(ui.Toast.stale, show_alert=True)
        return False
    await state.set_state(SettingsInput.value)
    await state.update_data(key=key, sec=sec)
    if key == "email.resume_address":
        # магического «-» нет: «↩️ Сам ящик» — кнопка под приглашением
        from awgbot.bot.sections import email as email_sec
        from awgbot.bot.handlers.common import edit
        from awgbot.bot.screens import mail as mail_screen
        agent = mail_screen.agent_of_event()
        prompt = texts.email_ask_resume_address(await (mail_screen.resume_address(agent) if agent is not None
                                                       else call(services.email_resume_address)))
        await state.update_data(ctx_kind=f"set_{email_sec.ID}", ctx_ref=0, ask_msg=cb.message.message_id)
        await edit(cb, prompt, email_sec.resume_prompt_kb(hooks.br))
        await call(store.of(services).add_content_msg_id, cb.message.chat.id, cb.message.message_id)
        await cb.answer()
        return True
    elif key == bonus.SETTING:
        held = await conf.read(services, [key])
        prompt = texts.bonus_prompt(str(bonus.current(held).stored()))     # форма ввода: «10% 50»
    elif key == "backup_when":
        held = await conf.read(services, ["app.scheduler.backup_day", "app.scheduler.backup_hour"])
        prompt = texts.backup_when_prompt(held.get_int("app.scheduler.backup_day", 1),
                                          held.get_int("app.scheduler.backup_hour", 12))
    elif key == "app.client_config.dns1":
        held = await conf.read(services, [key, "app.client_config.dns2"])
        d1 = str(held.get(key, "") or "")
        d2 = str(held.get("app.client_config.dns2", "") or "")
        prompt = texts.settings_prompt(key, f"{d1}, {d2}" if d2 and d2 != d1 else d1)
    else:
        held = await conf.read(services, [key])
        cur = held.get(key, sections.default(key))
        k = sections.scale(key)
        if k != 1 and cur is not None:
            cur = max(1, -(-int(cur) // k))                  # вверх: 90 с — «2 мин»
        prompt = texts.settings_prompt(key, cur)
    await ask(cb, services, state, prompt, sec)
    await cb.answer()
    return True


def _validate_server_value(key: str, raw: str) -> tuple[bool, str]:
    """Проверки для правок раздела «Сервер». Пускать сюда что угодно нельзя:
    значение уезжает в КАЖДУЮ следующую ссылку, а сломанную ссылку человек
    увидит только при импорте — и без единого сообщения об ошибке."""
    import ipaddress
    import re as _re
    if not raw:
        return False, "пусто — значение обязательно"
    if key == "app.network.server_host":
        from awgbot.agent.settings.model import Text
        from awgbot.bot.inputs import ceiling
        if len(raw) > ceiling(Text):
            return False, "нужен IP или доменное имя"     # длиннее значения настройки договор не примет
        try:
            ipaddress.ip_address(raw)
            return True, ""
        except ValueError:
            pass
        if _re.fullmatch(r"[0-9.]+", raw):
            # «10.8.1.300» — это опечатка в адресе, а не доменное имя: цифры и
            # точки проходят проверку имени, и ссылка уехала бы в никуда.
            return False, "похоже на IP с опечаткой — проверь октеты"
        if _re.fullmatch(r"[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?"
                         r"(\.[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?)+", raw):
            return True, ""
        return False, "нужен IP или доменное имя"
    if key == "app.client_config.server_name":
        return (True, "") if len(raw) <= 64 else (False, "длинновато: не больше 64 символов")
    if key == "app.client_config.dns1":
        parts = [p for p in raw.replace(",", " ").split() if p]
        if not 1 <= len(parts) <= 2:
            return False, "один или два адреса"
        for p in parts:
            try:
                if "%" in p:                          # зона IPv6: в ней любые знаки, а значение идёт в конфиги
                    raise ValueError(p)
                ipaddress.ip_address(p)
            except ValueError:
                return False, f"«{p}» не IP-адрес"
        return True, ""
    return True, ""


async def _receive_text(message: Message, state: FSMContext, services, hooks: Hooks,
                        key: str, sec: str) -> None:
    from awgbot.bot.sections import conf
    raw = (message.text or "").strip()
    if key == "email.resume_address":
        from awgbot.infra import mail
        if not mail.is_address(raw):
            await reask(message, services, state, texts.EMAIL_BAD_ADDRESS)
            return
    elif key == "app.firewall.ssh_allow":
        # Вайтлист не «значение настройки», а список: пишет его модуль фильтра агента от
        # приславшего — он же проверяет каждый адрес, перевыставляет таблицу и даёт слово шлюзам
        # (bot/screens/firewall); бот лишь делит ввод на записи.
        import html
        from awgbot.bot.errors import spoken
        from awgbot.bot.screens import firewall as fws
        from awgbot.proto.errors import ApiError
        entries = fws.entries_of(raw)
        problem = fws.input_problem(entries)
        if problem is not None:
            # как строка отказа (`error_line`): экранировано без кавычек
            await reask(message, services, state, f"⚠️ {html.escape(problem, quote=False)}")
            return
        try:
            added = await fws.allow_add(fws.agent_of_event(), entries)
        except ApiError as e:
            if not spoken(e):
                raise
            await reask(message, services, state, error_line(e))
            return
        await state.clear()
        added = added or [raw]
        from awgbot.bot.lists.snapshot import snap_codes
        from awgbot.bot.texts.settings.inputs import SSH_ADDED_TITLE, SSH_SHOWN
        await after_input(message, services, hooks, sec,
                          texts.settings_ssh_allow_added(added, await snap_codes(
                              message, services, SSH_ADDED_TITLE, added, SetCB(sec="fw").pack(), SSH_SHOWN)))
        return
    else:
        ok, err = _validate_server_value(key, raw)
        if not ok:
            await reask(message, services, state, f"⚠️ {texts._e(err)}")
            return
    held = await conf.read(services, [key, "app.client_config.dns2"])
    old = str(held.get(key, "") or "")
    shown_new = raw
    dns2 = None                                           # (новое значение, прежнее) — для отката
    if key == "app.client_config.dns1":
        # В конфиге два поля, в UI одна строка. Второй адрес обязан
        # быть тем же, если назван один: стеки опрашивают список не
        # строго по порядку, и «публичный вторым номером» вернул бы
        # утечку резолва мимо нашего dnsmasq.
        parts = [x for x in raw.replace(",", " ").split() if x]
        old2 = str(held.get("app.client_config.dns2", "") or "")
        old = f"{old}, {old2}" if old2 and old2 != old else old
        dns2 = (parts[1] if len(parts) > 1 else parts[0], old2)
        raw = parts[0]
        shown_new = ", ".join(parts)
    elif key == "email.resume_address":
        # без алиаса код идёт на сам ящик; у сервера ящик — у модуля почты агента
        from awgbot.bot.screens import mail as mail_screen
        agent = mail_screen.agent_of_event()
        mailbox = await (mail_screen.mailbox(agent) if agent is not None else call(services.email_mailbox))
        old = old or mailbox
        shown_new = raw or mailbox
    try:
        # обе записи DNS — в одном try: отказ второй откатывает первую, пара
        # dns1/dns2 не остаётся разнородной
        if dns2 is not None:
            await conf.write(services, "app.client_config.dns2", dns2[0])
        try:
            await conf.write(services, key, raw)
        except conf.Refused:
            if dns2 is not None:
                await conf.write(services, "app.client_config.dns2", dns2[1])
            raise
    except conf.Refused as e:
        # отказ файла — его словами; отказ таблицы агента (проверка выше пропустила) — без причины
        await state.clear()
        await after_input(message, services, hooks, sec, ui.fail("Не сохранено", str(e)))
        return
    await state.clear()
    await after_input(message, services, hooks, sec, texts.settings_changed(key, old, shown_new))


async def _receive_backup_when(message: Message, state: FSMContext, services, hooks: Hooks,
                               sec: str) -> None:
    """«1 12» — день месяца и час автобэкапа одним приглашением."""
    from awgbot.bot.sections import conf
    parts = (message.text or "").split()
    try:
        day, hour = int(parts[0]), int(parts[1])
        if not (1 <= day <= 28 and 0 <= hour <= 23):
            raise ValueError
    except (ValueError, IndexError):
        await reask(message, services, state, texts.BACKUP_WHEN_BAD)
        return
    held = await conf.read(services, ["app.scheduler.backup_day", "app.scheduler.backup_hour"])
    old = (held.get_int("app.scheduler.backup_day", 1), held.get_int("app.scheduler.backup_hour", 12))
    try:
        await conf.write(services, "app.scheduler.backup_day", day)
        await conf.write(services, "app.scheduler.backup_hour", hour)
    except conf.Invalid:
        await reask(message, services, state, texts.BACKUP_WHEN_BAD)
        return
    except conf.Unwritable as e:
        await state.clear()
        await after_input(message, services, hooks, sec, ui.fail("Не сохранено", str(e)))
        return
    await state.clear()
    await after_input(message, services, hooks, sec,
                      texts.backup_when_changed(old, (day, hour)))


async def _receive_bonus(message: Message, state: FSMContext, services, hooks: Hooks, sec: str) -> None:
    """Бонус при исчерпании: «50», «10%», «10% 50» или «0» (выкл.)."""
    from awgbot.bot.sections import conf
    from awgbot.domain.services.traffic import bonus
    try:
        spec = bonus.parse(message.text or "")
    except ValueError:
        await reask(message, services, state, texts.BONUS_BAD)
        return
    old = bonus.screen_text(bonus.current(await conf.read(services, [bonus.SETTING])))
    try:
        await conf.write(services, bonus.SETTING, spec.stored())
    except conf.Invalid:
        await reask(message, services, state, texts.BONUS_BAD)
        return
    except conf.Unwritable as e:
        await state.clear()
        await after_input(message, services, hooks, sec, ui.fail("Не сохранено", str(e)))
        return
    await state.clear()
    await after_input(message, services, hooks, sec, texts.bonus_changed(old, bonus.screen_text(spec)))


async def receive_value(message: Message, state: FSMContext, services, hooks: Hooks,
                        default_sec: str) -> None:
    data = await state.get_data()
    key, sec = data.get("key"), data.get("sec", default_sec)
    await call(store.of(services).add_content_msg_id, message.chat.id, message.message_id)
    if key in texts.SETTINGS_TEXT:
        await _receive_text(message, state, services, hooks, key, sec)
        return
    if key == "backup_when":
        await _receive_backup_when(message, state, services, hooks, sec)
        return
    from awgbot.domain.services.traffic import bonus
    if key == bonus.SETTING:
        await _receive_bonus(message, state, services, hooks, sec)
        return
    from awgbot.bot import sections
    from awgbot.bot.sections import conf
    bounds = sections.bounds(key)
    if bounds is None:                        # рассинхрон state (не должен случаться)
        await state.clear()
        await after_input(message, services, hooks, sec)
        return
    lo, hi, _label, _unit = bounds
    raw = (message.text or "").strip()
    try:
        val = int(raw)
        if not (lo <= val <= hi):
            raise ValueError
    except ValueError:
        await reask(message, services, state, texts.settings_bad_value(key))
        return
    old = (await conf.read(services, [key])).get(key, sections.default(key))
    k = sections.scale(key)
    if k != 1 and old is not None:
        old = max(1, -(-int(old) // k))
    try:
        await conf.write(services, key, val * k)
    except conf.Invalid:
        await reask(message, services, state, texts.settings_bad_value(key))    # вне пределов агента — те же слова
        return
    except conf.Unwritable as e:
        await state.clear()
        await after_input(message, services, hooks, sec, ui.fail("Не сохранено", str(e)))
        return
    await state.clear()
    await after_input(message, services, hooks, sec, texts.settings_changed(key, old, val))

"""
mailwizard.py — мастер подключения почтового ящика, общий для обеих ролей.

Шаги: адрес → (серверы, если провайдер незнаком) → пароль → живая проверка →
сохранение. Регистрируется на роутер роли с двумя точками привязки: клавиатура
«Отмена» и done(message, services) — показать раздел после завершения (через
send_menu роли, чтобы прежний экран погас). Сообщение с паролем удаляется до
любой проверки — в чате он не остаётся; вопросы и ответы человека трекаются и
убираются при показе раздела, остаётся только итог.

Последний шаг у сервера — над модулем почты агента (bot/screens/mail.connect); у шлюза модуля почты
на проводе нет — его ящик ведёт прежний слой.
"""
from __future__ import annotations

from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from awgbot.agent.notify.mail.model import Host, Password
from awgbot.bot import store
from awgbot.bot import texts
from awgbot.bot.handlers.common import call, ask_next
from awgbot.bot.inputs import PORT_MAX, ceiling, parse_uint
from awgbot.bot.states import EmailSetup
from awgbot.infra import mail

# пределы договора модуля почты: длиннее агент ящик не примет — переспрос словами шага, а не отказ
HOST_MAX = ceiling(Host)
PASSWORD_MAX = ceiling(Password)


def _host_ok(v: str) -> bool:
    v = v.strip()
    return bool(v) and " " not in v and "." in v and len(v) <= HOST_MAX


def _host_port(v: str) -> tuple[str, int] | None:
    """«imap.example.com:993» → (host, port); без порта или с плохим — None."""
    v = v.strip()
    if ":" not in v:
        return None
    host, _, port = v.rpartition(":")
    if not _host_ok(host) or not _port_ok(port):
        return None
    return host, int(port)


def _port_ok(v: str) -> bool:
    return parse_uint(v, 1, PORT_MAX) is not None


def register(router, *, cancel_kb, done) -> dict:
    """cancel_kb() → InlineKeyboardMarkup; done(message, services, note) —
    корутина, показывающая раздел после завершения с итогом первой строкой.
    Возвращает обработчики по именам — для тестов."""

    async def _track(message: Message, services):
        await call(store.of(services).add_content_msg_id, message.chat.id, message.message_id)

    async def _finish(message: Message, state: FSMContext, services, password: str):
        data = await state.get_data()
        await state.clear()
        from awgbot.bot.screens import mail as mail_screen
        agent = mail_screen.agent_of_event()
        if agent is not None:
            # сервер: проверка, запись и проверка записанного — модулем почты агента от приславшего;
            # итог неудачной проверки до записи остаётся в данных диалога для шапки раздела
            await done(message, services, await mail_screen.connect(agent, state, data, password))
            return
        acc = mail.MailAccount(login=data["email_address"], password=password,
                               imap_host=data["imap_host"], imap_port=int(data["imap_port"]),
                               smtp_host=data["smtp_host"], smtp_port=int(data["smtp_port"]))
        ok, detail = await call(services.email_check, acc)
        if not ok:
            await done(message, services, texts.email_check_failed(detail))
            return
        await call(services.email_save, acc.login, acc.password, acc.imap_host, acc.imap_port,
                   acc.smtp_host, acc.smtp_port)
        await call(services.email_check)                  # запомнить «проверено сейчас»
        await done(message, services, texts.email_saved(acc.login, detail))

    @router.message(EmailSetup.address)
    async def address(message: Message, state: FSMContext, services):
        await _track(message, services)
        addr = (message.text or "").strip()
        if not mail.is_address(addr):
            await ask_next(message, services, state, texts.EMAIL_BAD_ADDRESS, cancel_kb())
            return
        await state.update_data(email_address=addr)
        provider = mail.detect_provider(addr)
        if provider:
            imap, ip, smtp, sp = provider
            await state.update_data(imap_host=imap, imap_port=ip, smtp_host=smtp, smtp_port=sp)
            await state.set_state(EmailSetup.password)
            await ask_next(message, services, state,
                              texts.email_ask_password(addr, provider), cancel_kb())
            return
        await state.set_state(EmailSetup.imap_host)
        await ask_next(message, services, state, texts.EMAIL_ASK_IMAP, cancel_kb())

    @router.message(EmailSetup.imap_host)
    async def imap_host(message: Message, state: FSMContext, services):
        """Сервер и порт одной строкой; голое имя (старый диалог) — порт
        следующим шагом."""
        await _track(message, services)
        v = (message.text or "").strip()
        hp = _host_port(v)
        if hp is not None:
            await state.update_data(imap_host=hp[0], imap_port=hp[1])
            await state.set_state(EmailSetup.smtp_host)
            await ask_next(message, services, state, texts.EMAIL_ASK_SMTP, cancel_kb())
            return
        if ":" in v or not _host_ok(v):                  # «host:99999» — переспрос, не имя
            await ask_next(message, services, state, texts.EMAIL_BAD_HOST, cancel_kb()); return
        await state.update_data(imap_host=v)
        await state.set_state(EmailSetup.imap_port)
        await ask_next(message, services, state, texts.EMAIL_ASK_IMAP_PORT, cancel_kb())

    @router.message(EmailSetup.imap_port)
    async def imap_port(message: Message, state: FSMContext, services):
        await _track(message, services)
        v = (message.text or "").strip()
        if not _port_ok(v):
            await ask_next(message, services, state, texts.EMAIL_BAD_PORT, cancel_kb()); return
        await state.update_data(imap_port=int(v))
        await state.set_state(EmailSetup.smtp_host)
        await ask_next(message, services, state, texts.EMAIL_ASK_SMTP, cancel_kb())

    @router.message(EmailSetup.smtp_host)
    async def smtp_host(message: Message, state: FSMContext, services):
        await _track(message, services)
        v = (message.text or "").strip()
        hp = _host_port(v)
        if hp is not None:
            await state.update_data(smtp_host=hp[0], smtp_port=hp[1])
            await state.set_state(EmailSetup.password)
            addr = (await state.get_data()).get("email_address", "")
            await ask_next(message, services, state, texts.email_ask_password(addr), cancel_kb())
            return
        if ":" in v or not _host_ok(v):
            await ask_next(message, services, state, texts.EMAIL_BAD_HOST, cancel_kb()); return
        await state.update_data(smtp_host=v)
        await state.set_state(EmailSetup.smtp_port)
        await ask_next(message, services, state, texts.EMAIL_ASK_SMTP_PORT, cancel_kb())

    @router.message(EmailSetup.smtp_port)
    async def smtp_port(message: Message, state: FSMContext, services):
        await _track(message, services)
        v = (message.text or "").strip()
        if not _port_ok(v):
            await ask_next(message, services, state, texts.EMAIL_BAD_PORT, cancel_kb()); return
        await state.update_data(smtp_port=int(v))
        await state.set_state(EmailSetup.password)
        addr = (await state.get_data()).get("email_address", "")
        await ask_next(message, services, state, texts.email_ask_password(addr), cancel_kb())

    @router.message(EmailSetup.password)
    async def password(message: Message, state: FSMContext, services):
        pw = (message.text or "").strip()
        try:
            await message.delete()                      # пароль в чате не оставляем
        except Exception:                                # noqa: BLE001
            pass
        if not pw:
            await ask_next(message, services, state, "⚠️ Пароль пустой. Пришли пароль ещё раз", cancel_kb())
            return
        if len(pw) > PASSWORD_MAX:
            await ask_next(message, services, state,
                           f"⚠️ Пароль длиннее {PASSWORD_MAX} знаков. Пришли пароль ещё раз", cancel_kb())
            return
        await _finish(message, state, services, pw)

    return {"address": address, "imap_host": imap_host, "imap_port": imap_port,
            "smtp_host": smtp_host, "smtp_port": smtp_port, "password": password}

"""Живые пути общих разделов агента шлюза для e2e-тестов.

Общие разделы («🔧 Сервис», «📈 Мониторинг», «📧 Почта», …) у агента ведёт
общий диспетчер `awgbot.bot.sections` — тот же, что зарегистрирован в
роутере роли (`sections.make_router(GATEWAY)`): колбэк → `resolve` →
`handle`; ввод значения — обработчик ядра диалогов (`settingscore`) с
крючками роли; «✖️ Отмена» под приглашением — общий `on_cancel_inline` с
ролью администратора. Тесты зовут их здесь, а не копиями прежних обёрток."""
from __future__ import annotations

from awgbot.bot.roles import GATEWAY


async def press(cb, data, services, state=None) -> None:
    """Нажатие кнопки общего раздела агента (`GwCB`): колбэк, который
    диспетчер не узнал, — ошибка теста, а не тихий пропуск."""
    from awgbot.bot import sections as secs
    packed = secs.resolve(GATEWAY, data.pack())
    assert packed is not None, f"колбэк {data.pack()} — не общий раздел агента"
    cb.data = data.pack()                          # как пришло бы от Telegram: обработчики читают его
    await secs.handle(cb, packed, services, state, GATEWAY)


async def type_value(message, state, services) -> None:
    """Ввод значения настройки после «✏️ …» — обработчиком ядра диалогов,
    как его регистрирует `sections.make_router(GATEWAY)`."""
    from awgbot.bot import sections as secs
    from awgbot.bot.handlers.settingscore import receive_value
    await receive_value(message, state, services, secs.hooks_for(GATEWAY), "root")


async def cancel(cb, data, services, state) -> None:
    """«✖️ Отмена» под приглашением к вводу (`CancelCB`) у агента."""
    from awgbot.bot.handlers.reply_commands import on_cancel_inline
    await on_cancel_inline(cb, data, state, services, role="admin")

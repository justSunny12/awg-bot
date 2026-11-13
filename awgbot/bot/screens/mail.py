"""mail.py — «✉️ E-mail» сервера AWG над клиентом агента: чтения раздела и действия с ящиком.

Раздел общий для обеих ролей (`bot/sections/email.py`), но модуль почты на проводе есть только у
сервера: у шлюза ящик ведёт его прежний слой. Поэтому раздел спрашивает здесь клиента агента
текущего события (`agent`), и только если у сборки есть модуль почты; иначе — прежний путь.

Тексты и клавиатура раздела читают ящик по прежним именам полей (`login`, `imap_host`, `imap_port`,
`smtp_host`, `smtp_port`) — ответ модуля `Box` с теми же именами, без пароля. Итог последней
проверки — прежней формы («ok» | «fail» | «», момент, ответ сервера).

Обходы агента. Раздел — одна пачка: ящик, итог проверки, куда слать код выхода из паузы и три
настройки, которые рисует клавиатура (аварийный выход, опрос, длина кода).

Проверка ящика до записи (шаг мастера) идёт прежним путём: прежняя обёртка запоминает её итог для
шапки раздела, а договор модуля — нет.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final

from awgbot.agent.notify.mail.model import NO_BOX, Box, CheckMark
from awgbot.bot.screens import bridge
from awgbot.bot.sections import conf
from awgbot.proto.errors import ApiError

MODULE: Final = "mail"                         # атрибут клиента агента: модуль почты сборки сервера
RESUME_ON: Final = "email.resume_enabled"
POLL: Final = "email.poll_interval_sec"
CODE_LEN: Final = "email.resume_code_len"
KEYS: Final = (RESUME_ON, POLL, CODE_LEN)


def agent_of_event() -> Any | None:
    """Клиент агента текущего события, если у сборки есть модуль почты; иначе (шлюз, вызов вне
    события) — `None`: раздел идёт прежним путём."""
    agent = bridge.get("agent")
    if agent is None or MODULE not in getattr(agent, "modules", ()):
        return None
    return agent


def last_of(mark: CheckMark) -> tuple[str, str, str]:
    """Итог проверки прежней формы: («ok» | «fail» | «», момент, ответ сервера)."""
    return ("" if mark.state == "none" else mark.state), (mark.at or ""), mark.detail


@dataclass(frozen=True)
class Section:
    """Что рисует раздел: ящик (`None` — не подключён или не до конца), итог проверки, адрес для
    кода выхода из паузы (свой адрес из настроек, иначе сам ящик) и настройки клавиатуры."""
    acc: Box | None
    last: tuple[str, str, str]
    address: str
    held: conf.Conf


async def section(agent: Any) -> Section:
    """Раздел одной пачкой (см. шапку)."""
    box, mark, where, values = await agent.batch(
        agent.mail.box.call(), agent.mail.last_check.call(), agent.mail.resume_where.call(),
        agent.settings.get.call(list(KEYS)))
    return Section(acc=box, last=last_of(mark), address=where.address,
                   held=conf.Conf({v.key: conf.decode(v) for v in values}))


async def mailbox(agent: Any) -> str:
    """Адрес самого ящика — он же адрес для кода по умолчанию; ящика нет — пусто."""
    box: Box | None = await agent.mail.box()
    return "" if box is None else box.login


async def resume_address(agent: Any) -> str:
    """Куда пользователь шлёт код выхода из паузы: свой адрес из настроек, иначе сам ящик."""
    where = await agent.mail.resume_where()
    return str(where.address)


async def check(agent: Any) -> bool:
    """Войти в записанный ящик по IMAP и SMTP; итог модуль запоминает сам. Ящика нет — неудача,
    как у прежней обёртки, а не отказ."""
    try:
        got = await agent.mail.check()
    except ApiError as e:
        if e.name == "failed" and e.data.get("why") == NO_BOX:
            return False
        raise
    return bool(got.ok)


__all__ = ["KEYS", "MODULE", "Section", "agent_of_event", "check", "last_of", "mailbox", "resume_address", "section"]

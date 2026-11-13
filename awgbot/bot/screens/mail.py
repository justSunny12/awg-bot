"""mail.py — «✉️ E-mail» сервера AWG над клиентом агента: чтения раздела и действия с ящиком.

Раздел общий для обеих ролей (`bot/sections/email.py`), но модуль почты на проводе есть только у
сервера: у шлюза ящик ведёт его прежний слой. Поэтому раздел спрашивает здесь клиента агента
текущего события (`agent`), и только если у сборки есть модуль почты; иначе — прежний путь.

Тексты и клавиатура раздела читают ящик по прежним именам полей (`login`, `imap_host`, `imap_port`,
`smtp_host`, `smtp_port`) — ответ модуля `Box` с теми же именами, без пароля. Итог последней
проверки — прежней формы («ok» | «fail» | «», момент, ответ сервера).

Обходы агента. Раздел — одна пачка: ящик, итог проверки, куда слать код выхода из паузы и три
настройки, которые рисует клавиатура (аварийный выход, опрос, длина кода).

Мастер подключения ящика (`connect`): проверка ящика до записи, запись и проверка записанного —
операции модуля почты от приславшего. Итог проверки до записи модуль не запоминает (договор запоминает
итог только записанного ящика), а шапка раздела прежде показывала последний ответ сервера, каким бы
ящиком ни входили: неудачный итог мастер держит в данных диалога (`DRAFT_CHECK`), и шапка берёт его,
пока он новее отметки модуля (`latest`).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Final, Mapping, Sequence

from awgbot.agent.notify.mail.model import NO_BOX, Box, CheckMark, Draft
from awgbot.bot import texts
from awgbot.bot.screens import bridge
from awgbot.bot.sections import conf
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Port

MODULE: Final = "mail"                         # атрибут клиента агента: модуль почты сборки сервера
RESUME_ON: Final = "email.resume_enabled"
POLL: Final = "email.poll_interval_sec"
CODE_LEN: Final = "email.resume_code_len"
KEYS: Final = (RESUME_ON, POLL, CODE_LEN)
DRAFT_CHECK: Final = "mail_draft_check"        # данные диалога: итог проверки ящика до записи («fail», момент, ответ)
CHECKED: Final = "IMAP и SMTP отвечают, вход выполнен"   # удачный вход — второй строкой итога «подключён»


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


async def section(agent: Any, draft: Sequence[str] | None = None) -> Section:
    """Раздел одной пачкой (см. шапку); `draft` — итог проверки до записи из данных диалога."""
    box, mark, where, values = await agent.batch(
        agent.mail.box.call(), agent.mail.last_check.call(), agent.mail.resume_where.call(),
        agent.settings.get.call(list(KEYS)))
    return Section(acc=box, last=latest(last_of(mark), draft), address=where.address,
                   held=conf.Conf({v.key: conf.decode(v) for v in values}))


def _moment(at: str) -> datetime | None:
    try:
        found = datetime.fromisoformat(at)
    except (TypeError, ValueError):
        return None
    return found if found.tzinfo is not None else found.replace(tzinfo=timezone.utc)


def latest(last: tuple[str, str, str], draft: Sequence[str] | None) -> tuple[str, str, str]:
    """Последний итог проверки: отметка модуля или итог проверки до записи — что позже. Отметки нет
    или её момент не прочитать — итог мастера: он снят в этом диалоге."""
    if not draft or len(draft) != 3:
        return last
    held = (str(draft[0]), str(draft[1]), str(draft[2]))
    if not last[0]:
        return held
    mine, theirs = _moment(held[1]), _moment(last[1])
    if mine is None:
        return last
    return held if theirs is None or mine > theirs else last


async def draft_of(state: Any) -> list[str] | None:
    """Итог проверки до записи из данных диалога `state`; нет диалога или итога — `None`."""
    if state is None:
        return None
    found = (await state.get_data()).get(DRAFT_CHECK)
    return list(found) if isinstance(found, (list, tuple)) else None


async def connect(agent: Any, state: Any, data: Mapping[str, Any], password: str) -> str:
    """Последний шаг мастера (см. шапку): ящик из данных диалога `data` и пароль — проверить до
    записи; не вошли — ничего не записано, итог проверки — в данные диалога; вошли — записать и
    проверить записанный (его итог запоминает модуль). Ответ — итог первой строкой раздела."""
    draft = Draft(login=data["email_address"], password=password, imap_host=data["imap_host"],
                  imap_port=Port(int(data["imap_port"])), smtp_host=data["smtp_host"],
                  smtp_port=Port(int(data["smtp_port"])))
    got = await agent.mail.check(draft)
    if not got.ok:
        at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        await state.update_data(**{DRAFT_CHECK: ["fail", at, got.detail]})
        return texts.email_check_failed(got.detail)
    await agent.mail.put(draft)
    await check(agent)                                  # запомнить «проверено сейчас»
    return texts.email_saved(draft.login, CHECKED)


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


__all__ = ["CHECKED", "DRAFT_CHECK", "KEYS", "MODULE", "Section", "agent_of_event", "check", "connect", "draft_of",
           "last_of", "latest", "mailbox", "resume_address", "section"]

"""mailsetup.py — мастер почтового ящика как предмет: память ответов, черновик над текущим вопросом, вопросы и разбор
ответов.

Ответы живут в данных диалога (вид `KIND`): адрес, серверы IMAP и SMTP (сервер и порт), код известного провайдера и
раздел, откуда начали. Какой вопрос сейчас — из них самих (`step`): первый неотвеченный, а отвечено всё — пароль. Провайдер
узнан по домену адреса — его серверы ставятся сразу, и вопрос — пароль; новый адрес сбрасывает серверы: они от него
зависят. «изменить» возвращает к своему вопросу, прочие ответы целы. Сервер без порта ждёт порта (`WAIT`) и в черновик не
идёт. Пароля в данных нет: он нужен одной проверке и записи.

Ответ разбирается здесь, по пределам договора (`Address`, `Host`, `Port`): негодное агенту не уходит. Формы — как у
прежнего выпуска: адрес — с «@», точкой в домене и без пробелов; сервер — с точкой и без пробелов.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final, get_args

from aiogram.fsm.state import State

from awgbot.agent.notify.mail.model import Address, Draft, Host, Password, Provider
from awgbot.bot import screens, ui
from awgbot.bot.inputs import parse_uint
from awgbot.bot.keyboards.settings import mailsetup as kb
from awgbot.bot.keyboards.settings import terms as sections
from awgbot.bot.states import EmailSetup
from awgbot.proto.types import Max, Min, Port
from awgbot.render.settings import mailsetup as words
from awgbot.render.settings import terms

KIND: Final = "mail_setup"               # вид диалога
BACK: Final = "mail_back"                # раздел, откуда начали: туда «Отмена» и исход
NOW: Final = "mail_now"                  # подключённый ящик при входе (пусто — не было)
ADDRESS: Final = "mail_address"
PROVIDER: Final = "mail_provider"        # код известного провайдера; пусто — домен незнаком
IMAP: Final = "mail_imap"                # [сервер, порт]
SMTP: Final = "mail_smtp"
WAIT: Final = "mail_wait"                # сервер, присланный без порта

FROM: Final = frozenset({sections.MAIL, sections.NOTIFY, sections.BACKUPS})
STATES: Final[dict[str, State]] = {kb.ADDRESS: EmailSetup.address, kb.IMAP: EmailSetup.imap_host,
                                   kb.IMAP_PORT: EmailSetup.imap_port, kb.SMTP: EmailSetup.smtp_host,
                                   kb.SMTP_PORT: EmailSetup.smtp_port, kb.PASSWORD: EmailSetup.password}
PORT_OF: Final = {kb.IMAP: kb.IMAP_PORT, kb.SMTP: kb.SMTP_PORT}               # сервер без порта → вопрос порта
SERVER_OF: Final = {kb.IMAP: IMAP, kb.IMAP_PORT: IMAP, kb.SMTP: SMTP, kb.SMTP_PORT: SMTP}
PORT_HI: Final = 65535                   # `Port` договора: 1…65535

Got = Mapping[str, Any]


def _bounds(t: Any) -> tuple[int, int]:
    marks = get_args(t)[1:]
    return next(a.n for a in marks if isinstance(a, Min)), next(a.n for a in marks if isinstance(a, Max))


ADDRESS_LEN: Final = _bounds(Address)
HOST_LEN: Final = _bounds(Host)
PASSWORD_LEN: Final = _bounds(Password)


def origin(val: str) -> str:
    """Откуда начали; пусто или чужое (кнопки прежних сообщений) — «E-mail»."""
    return val if val in FROM else sections.MAIL


def back(got: Got) -> str:
    return str(got.get(BACK) or sections.MAIL)


def kind(got: Got) -> str:
    """Вид реестра раздела, откуда начали."""
    return sections.kind(back(got))


def step(got: Got) -> str:
    """Первый неотвеченный вопрос."""
    if not got.get(ADDRESS):
        return kb.ADDRESS
    if not got.get(IMAP):
        return kb.IMAP
    return kb.PASSWORD if got.get(SMTP) else kb.SMTP


def _server(got: Got, key: str) -> tuple[str, int] | None:
    v = got.get(key)
    return None if not v else (str(v[0]), int(v[1]))


def addressed(address: str, p: Provider | None) -> dict[str, Any]:
    """Ответы после адреса: серверы известного провайдера или никаких — прежние от другого домена."""
    if p is None:
        return {ADDRESS: address, PROVIDER: "", IMAP: None, SMTP: None, WAIT: None}
    return {ADDRESS: address, PROVIDER: str(p.code), IMAP: [str(p.imap_host), int(p.imap_port)],
            SMTP: [str(p.smtp_host), int(p.smtp_port)], WAIT: None}


def host(got: Got) -> screens.Parts:
    """Черновик под слой вопроса: панели под слоем не бывает."""
    address = got.get(ADDRESS)
    return words.draft(sections.path((sections.MAIL, terms.MAIL)), str(address) if address else None,
                       _server(got, IMAP), _server(got, SMTP), *(kb.change(s) for s in kb.CHANGES)), ui.rows()


def ask(got: Got, at: str) -> tuple[str, ...]:
    """Слой ввода вопроса `at` без «Отмены»: её ставит показ."""
    if at == kb.ADDRESS:
        return words.ask_address(str(got.get(NOW) or ""))
    if at == kb.PASSWORD:
        return words.ask_password(str(got.get(PROVIDER) or ""))
    return {kb.IMAP: words.ask_imap, kb.IMAP_PORT: words.ask_imap_port, kb.SMTP: words.ask_smtp,
            kb.SMTP_PORT: words.ask_smtp_port}[at]()


def draft(got: Got, password: str) -> Draft:
    imap, smtp = _server(got, IMAP), _server(got, SMTP)
    assert imap is not None and smtp is not None           # пароль спрашивается, только когда серверы есть
    return Draft(login=str(got[ADDRESS]), password=password, imap_host=imap[0], imap_port=Port(imap[1]),
                 smtp_host=smtp[0], smtp_port=Port(smtp[1]))


# ── разбор ответов ───────────────────────────────────────────────────────────
def _blank(text: str) -> bool:
    return any(c.isspace() for c in text)


def address(text: str) -> str | None:
    """Адрес ящика; не похоже — `None`."""
    lo, hi = ADDRESS_LEN
    ok = "@" in text and "." in text.rsplit("@", 1)[-1] and not _blank(text) and lo <= len(text) <= hi
    return text if ok else None


def _host(text: str) -> bool:
    lo, hi = HOST_LEN
    return lo <= len(text) <= hi and "." in text and not _blank(text)


def server(text: str) -> tuple[str, int | None] | None:
    """«сервер:порт» → (сервер, порт); голое имя → (сервер, `None`): порт — следующим вопросом. Двоеточие с негодным
    портом — не имя, а переспрос (`None`)."""
    if ":" not in text:
        return (text, None) if _host(text) else None
    name, _, port = text.rpartition(":")
    got = parse_uint(port, 1, PORT_HI)
    return (name, got) if _host(name) and got is not None else None


def port(text: str) -> int | None:
    return parse_uint(text, 1, PORT_HI)


def password(text: str) -> tuple[str, str]:
    """(пароль, почему не годится — пусто, если годен). Края срезаны; пробелы внутри — часть пароля: у пароля для
    приложения они есть."""
    got, (_, hi) = text.strip(), PASSWORD_LEN
    if not got:
        return got, words.EMPTY
    return got, terms.too_long(words.PASSWORD, hi) if len(got) > hi else ""


__all__ = ["ADDRESS", "BACK", "FROM", "IMAP", "KIND", "NOW", "PORT_HI", "PORT_OF", "PROVIDER", "SERVER_OF", "SMTP",
           "STATES", "WAIT", "addressed", "address", "ask", "back", "draft", "host", "kind", "origin", "password", "port",
           "server", "step"]

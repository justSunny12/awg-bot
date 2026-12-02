"""reads.py — что дочитать для показа строки одному адресу.

Метки текста собираются первым проходом шаблона; экраны своего бота (`slot`, `profile`, `device`, `drift`)
чтений не требуют. Прочее:

- `gateway_bot:<слот>` — `slots.bot`, `server_bot` — `gw.channel.server`, файлы копии (`evt_backup_done`,
  `evt_backup_partial` с именами и не ушедшие письмом) — `backups.open`: содержимое, читается **от имени
  адресата** (`telegram:<чат>`). Отказ `denied` любого из них — `Denied`: этому адресу событие не
  показывается;
- `profile_tg:<профиль>` — `users.person`, затем `identity.get`; `participant_tg:<участник>` —
  `identity.get`: кому адресован показ и как назвать человека — адресное, **от имени адаптера**. Адрес —
  `https://t.me/<имя аккаунта>`, без имени — `tg://user?id=<номер>`; участника или привязки нет — метка
  остаётся текстом.

Чтения адресата — одной пачкой, адресные — пачкой на шаг. Прочий отказ чтения (`failed`: слота или файла уже
нет) — ссылка остаётся текстом, у файлов копии — `Extras.lost` (адресу показать нечего). Агент не ответил —
исключение наверх: строка остаётся «в пути» до следующего круга. Открытые дескрипторы файлов копии на любом
пути отказа (следующий файл, `Denied`, исключение чтений) закрываются здесь: наверх уходят только в `Extras`.
"""
from __future__ import annotations

import contextlib
import logging
import os
import re
from dataclasses import dataclass, field
from typing import Any, Final, Mapping

from awgbot.agent.backups import api as backups_api
from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.identity import api as identity_api
from awgbot.agent.identity.model import Participant
from awgbot.agent.notify.eventq.model import Event
from awgbot.agent.slots import api as slots_api
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import Person
from awgbot.bot.agent import SELF, Link, acting
from awgbot.proto.errors import RemoteError
from awgbot.render import events as templates

log = logging.getLogger("awgbot.bot.events")

DOCUMENTS: Final = frozenset({"evt_backup_done", "evt_backup_partial"})
BATCH: Final = 64
_HANDLE: Final = re.compile(r"[A-Za-z0-9_]{3,64}")
_SUBJECT: Final = re.compile(r"[0-9]{1,20}")


@dataclass(frozen=True)
class Extras:
    """Дочитанное для показа одному адресу: адреса меток (`(вид, номер) → адрес`), файлы копии, и `lost` —
    файлы копии были, но открыть не удалось (показать нечего)."""
    links: Mapping[tuple[str, int], str] = field(default_factory=dict)
    files: tuple[int, ...] = ()
    lost: bool = False


@dataclass(frozen=True)
class Denied:
    """Агент отказал чтению от имени адресата: этому адресу событие не показывается."""
    op: str


def marks(marked: str) -> list[tuple[str, int]]:
    """Метки текста по порядку, без повторов."""
    out: list[tuple[str, int]] = []

    def take(kind: str, ident: int) -> None:
        if (kind, ident) not in out:
            out.append((kind, ident))
    templates.resolve_refs(marked, lambda k, n: take(k, n))
    return out


def documents(event: Event, fields: Mapping[str, Any]) -> list[str]:
    """Имена файлов копии, которые идут в чат: письмом файлы уже ушли — в чат не идут."""
    if event.kind not in DOCUMENTS or fields.get("mailed"):
        return []
    return [str(n) for n in (fields.get("names") or []) if str(n)]


def bot_url(handle: str) -> str | None:
    handle = (handle or "").lstrip("@")
    return f"https://t.me/{handle}" if _HANDLE.fullmatch(handle) else None


def person_url(who: Participant) -> str | None:
    """Адрес аккаунта по основной привязке Telegram: по имени аккаунта, иначе по номеру."""
    chat = who.chat
    if chat is None or chat.provider != "telegram":
        return None
    by_name = bot_url(chat.handle)
    if by_name:
        return by_name
    subject = str(chat.subject)
    return f"tg://user?id={int(subject)}" if _SUBJECT.fullmatch(subject) else None


def _chunks(calls: list[Any]) -> list[list[Any]]:
    return [calls[i:i + BATCH] for i in range(0, len(calls), BATCH)]


async def _batch(link: Link, calls: list[Any]) -> list[Any]:
    out: list[Any] = []
    for part in _chunks(calls):
        out += await link.batch(*part)
    return out


def _settled(op: str, got: Any) -> Any:
    """Ответ или `None` (отказ `failed` — ссылка останется текстом); `denied` и прочее — наверх."""
    if not isinstance(got, RemoteError):
        return got
    if got.name == "failed":
        log.info("events: чтение %s отказало (%s) — ссылка останется текстом", op, got.data.get("why", ""))
        return None
    raise got


async def _own(link: Link, chat: int, refs: list[tuple[str, int]]) -> dict[tuple[str, int], str] | Denied:
    """Адреса ботов от имени адресата."""
    wanted = [r for r in refs if r[0] in ("gateway_bot", "server_bot")]
    if not wanted:
        return {}
    slots, channel = link.of(slots_api.Api, "slots"), link.of(channel_api.Api, "gw.channel")
    calls = [slots.bot.call(n) if kind == "gateway_bot" else channel.server.call() for kind, n in wanted]
    with acting(f"telegram:{chat}"):
        got = await _batch(link, calls)
    out: dict[tuple[str, int], str] = {}
    for (kind, n), one in zip(wanted, got):
        if isinstance(one, RemoteError) and one.name == "denied":
            return Denied("slots.bot" if kind == "gateway_bot" else "gw.channel.server")
        answer = _settled(kind, one)
        if answer is None:
            continue
        handle = (answer.identity.handle if answer.identity is not None else "") if kind == "gateway_bot" \
            else answer.bot
        url = bot_url(handle)
        if url:
            out[(kind, n)] = url
    return out


async def _people(link: Link, refs: list[tuple[str, int]]) -> dict[tuple[str, int], str]:
    """Адреса аккаунтов людей от имени адаптера: профиль → участник → основная привязка."""
    profiles = [n for kind, n in refs if kind == "profile_tg"]
    direct = [n for kind, n in refs if kind == "participant_tg"]
    if not profiles and not direct:
        return {}
    users, identity = link.of(users_api.Api, "users"), link.of(identity_api.Api, "identity")
    with acting(SELF):
        persons = await _batch(link, [users.person.call(p) for p in profiles])
        owner: dict[int, int] = {}
        for p, one in zip(profiles, persons):
            person: Person | None = _settled("users.person", one)
            if person is not None and person.participant is not None:
                owner[p] = int(person.participant)
        wanted = list(dict.fromkeys([*owner.values(), *direct]))
        people = await _batch(link, [identity.get.call(n) for n in wanted])
    urls: dict[int, str] = {}
    for n, one in zip(wanted, people):
        who: Participant | None = _settled("identity.get", one)
        url = person_url(who) if who is not None else None
        if url:
            urls[n] = url
    out = {("profile_tg", p): urls[n] for p, n in owner.items() if n in urls}
    out.update({("participant_tg", n): urls[n] for n in direct if n in urls})
    return out


def _close(fds: tuple[int, ...] | list[int]) -> None:
    for fd in fds:
        with contextlib.suppress(OSError):
            os.close(fd)


async def _files(link: Link, chat: int, names: list[str]) -> tuple[int, ...] | Denied | None:
    """Файлы копии от имени адресата, по одному (дескриптор — ответ вызова целиком); `None` — файла нет.
    Открылись не все — уже открытые закрыты: часть файлов адресу не показывается."""
    backups = link.of(backups_api.Api, "backups")
    out: list[int] = []
    kept = False
    try:
        with acting(f"telegram:{chat}"):
            for name in names:
                try:
                    out.append(int(await backups.open(name)))
                except RemoteError as e:
                    if e.name == "denied":
                        return Denied("backups.open")
                    if e.name != "failed":
                        raise
                    log.info("events: файл копии не открылся (%s)", e.data.get("why", ""))
                    return None
        kept = True
        return tuple(out)
    finally:
        if not kept:
            _close(out)


async def extras(link: Link, event: Event, marked: str, chat: int, fields: Mapping[str, Any] | None = None
                 ) -> Extras | Denied:
    """Что дочитать для показа строки адресу `chat`. `marked` — текст шаблона с метками; `fields` — поля
    строки (нет — без файлов копии)."""
    refs = marks(marked)
    own = await _own(link, chat, refs)
    if isinstance(own, Denied):
        return own
    names = documents(event, fields or {})
    files: tuple[int, ...] = ()
    lost = False
    if names:
        got = await _files(link, chat, names)
        if isinstance(got, Denied):
            return got
        files, lost = (got, False) if got is not None else ((), True)
    try:
        people = await _people(link, refs)
    except BaseException:
        _close(files)
        raise
    return Extras(links={**own, **people}, files=files, lost=lost)


__all__ = ["BATCH", "DOCUMENTS", "Denied", "Extras", "bot_url", "documents", "extras", "marks", "person_url"]

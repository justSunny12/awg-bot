"""rcpt.py — адреса строк очереди событий: чаты Telegram адресата, в которые этот бот вправе написать.

Адресат строки — роль и участник (`To`). Участник назван — его привязки (`identity.get`); не назван — у роли
администратора её держатель (`identity.admin`); у прочих ролей без участника адресовать некого. Чат — привязка
Telegram, которая писала именно этому боту (`seen_by` — `telegram:<номер своего бота>`): привязке, писавшей
прежнему боту, Telegram этому боту написать не даст. Бот работает только в личных чатах — номер чата и есть номер
аккаунта. Привязки Telegram у адресата есть, а этому боту не писала ни одна (токен сменился, человек ещё не написал
новому боту) — адреса «не узнать» (`None`), как при отказе чтения: строка ждёт следующего круга, а не кончается
исходом; адресовать некого — только когда привязок Telegram нет совсем.

У `evt_service_admin_access_changed` аккаунт из поля `account` — тот, кто предъявил код: ему — ответ операции,
уведомление о нём самом ему не идёт.

Кому адресован показ — адресное, а не содержимое: читается от имени адаптера, одной пачкой на все адресаты круга
(по `reads.BATCH` вызовов в строке). Отказ чтения адресата — `None`: у его строк исхода нет, они ждут следующего
круга. Строка журнала об отказе — раз на адресата и значение отказа, пока адресат не прочитается.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Final, Iterable, Mapping

from awgbot.agent.identity import api as identity_api
from awgbot.agent.identity.model import Participant
from awgbot.agent.notify.eventq.model import Digest, Event
from awgbot.bot.agent import SELF, Link, acting
from awgbot.bot.events import compose
from awgbot.bot.events.reads import BATCH
from awgbot.bot.place import Place
from awgbot.proto import events as ev
from awgbot.proto.errors import RemoteError
from awgbot.proto.eventq import To

log = logging.getLogger("awgbot.bot.events")

Key = tuple[str, int | None]
Found = Mapping[Key, "tuple[int, ...] | None"]

_SUBJECT: Final = re.compile(r"[0-9]{1,20}")


def key(to: To) -> Key:
    return (str(to.role), to.participant)


def chats(who: Participant | None, bot: int) -> tuple[int, ...] | None:
    """Чаты участника, писавшие боту `bot`, по порядку привязок, без повторов; участника нет или привязок Telegram
    у него нет — пусто; привязки Telegram есть, но этому боту не писала ни одна — `None` (не узнать)."""
    if who is None:
        return ()
    mark = f"telegram:{bot}"
    out: list[int] = []
    some = False
    for b in who.bindings:
        subject = str(b.subject)
        if b.provider != "telegram" or not _SUBJECT.fullmatch(subject):
            continue
        some = True
        if b.seen_by == mark and int(subject) not in out:
            out.append(int(subject))
    return tuple(out) if out or not some else None


async def resolve(link: Link, tos: Iterable[To], bot: int,
                  said: set[tuple[Key, str]] | None = None) -> dict[Key, tuple[int, ...] | None]:
    """Чаты каждого различного адресата; `None` — чтение адресата отказало или адрес не узнать (`chats`). Агент не
    ответил на пачку целиком — исключение наверх. `said` — отказы, уже названные журналом (их хранит вызывающий
    между кругами)."""
    told: set[tuple[Key, str]] = said if said is not None else set()
    identity = link.of(identity_api.Api, "identity")
    out: dict[Key, tuple[int, ...] | None] = {}
    asked: list[Key] = []
    calls: list[Any] = []
    for k in dict.fromkeys(key(t) for t in tos):
        role, participant = k
        if participant is not None:
            calls.append(identity.get.call(participant))
        elif role == "admin":
            calls.append(identity.admin.call())
        else:
            out[k] = ()
            continue
        asked.append(k)
    got: list[Any] = []
    with acting(SELF):
        for i in range(0, len(calls), BATCH):
            got += await link.batch(*calls[i:i + BATCH])
    for k, one in zip(asked, got):
        if isinstance(one, RemoteError):
            if (k, one.name) not in told:
                told.add((k, one.name))
                log.info("events: адресат %s не прочитан (%s) — его строки ждут следующего круга", k[0], one.name)
            out[k] = None
        else:
            told.difference_update({x for x in told if x[0] == k})
            out[k] = chats(one, bot)
    return out


async def places(link: Link, participants: Iterable[int], bot: int) -> dict[int, tuple[Place, ...] | None]:
    """Куда писать каждому участнику помимо событий (объявление администратора) — тем же правилом, что у событий;
    `None` — не узнать."""
    want = list(dict.fromkeys(int(p) for p in participants))
    found = await resolve(link, [To(role="user", participant=p) for p in want], bot)
    out: dict[int, tuple[Place, ...] | None] = {}
    for p in want:
        got = found[("user", p)]
        out[p] = None if got is None else tuple(Place(c) for c in got)
    return out


async def admins(link: Link) -> frozenset[int] | None:
    """Чаты администратора — все его привязки Telegram, писали они этому боту или нет; администратора нет — пусто,
    агент не ответил — `None` (не узнать)."""
    try:
        with acting(SELF):
            who = await link.of(identity_api.Api, "identity").admin()
    except Exception as e:                                       # noqa: BLE001 — спросит следующий проход
        log.info("чаты администратора не прочитаны (%s)", type(e).__name__)
        return None
    return frozenset(int(b.subject) for b in (who.bindings if who is not None else ())
                     if b.provider == "telegram" and _SUBJECT.fullmatch(str(b.subject)))


def _account(event: Event) -> str | None:
    """Номер аккаунта, предъявившего код администратора; не Telegram или поле не разобрать — `None`."""
    fields = compose.fields_of(event) or {}
    account = fields.get("account")
    if not isinstance(account, Mapping) or account.get("provider") != "telegram":
        return None
    return str(account.get("subject") or "") or None


def addresses(item: Event | Digest, found: Found) -> tuple[int, ...] | None:
    """Чаты строки или сводки; `None` — адресат не прочитан."""
    got = found.get(key(item.to))
    if got is None or not isinstance(item, Event) or item.kind != ev.evt_service_admin_access_changed:
        return got
    skip = _account(item)
    return tuple(c for c in got if str(c) != skip) if skip is not None else got


__all__ = ["Found", "Key", "addresses", "admins", "chats", "key", "places", "resolve"]

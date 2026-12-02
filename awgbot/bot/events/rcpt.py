"""rcpt.py — адреса строк очереди событий: чаты Telegram адресата, в которые этот бот вправе написать.

Адресат строки — роль и участник (`To`). Участник назван — его привязки (`identity.get`); не назван — у роли
администратора её держатель (`identity.admin`); у прочих ролей без участника адресовать некого. Чат — привязка
Telegram, которая писала именно этому боту (`seen_by` — `telegram:<номер своего бота>`): очередь отдаёт строку,
только когда такая есть хотя бы одна, а привязке, писавшей прежнему боту, Telegram этому боту написать не даст. Бот
работает только в личных чатах — номер чата и есть номер аккаунта.

У `evt_service_admin_access_changed` аккаунт из поля `account` — тот, кто предъявил код: ему — ответ операции,
уведомление о нём самом ему не идёт.

Кому адресован показ — адресное, а не содержимое: читается от имени адаптера, одной пачкой на все адресаты круга
(по `reads.BATCH` вызовов в строке). Отказ чтения адресата — `None`: у его строк исхода нет, они ждут следующего
круга.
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
from awgbot.proto import events as ev
from awgbot.proto.errors import RemoteError
from awgbot.proto.eventq import To

log = logging.getLogger("awgbot.bot.events")

Key = tuple[str, int | None]
Found = Mapping[Key, "tuple[int, ...] | None"]

_SUBJECT: Final = re.compile(r"[0-9]{1,20}")


def key(to: To) -> Key:
    return (str(to.role), to.participant)


def chats(who: Participant | None, bot: int) -> tuple[int, ...]:
    """Чаты участника, писавшие боту `bot`, по порядку привязок, без повторов; участника нет — пусто."""
    if who is None:
        return ()
    mark = f"telegram:{bot}"
    out: list[int] = []
    for b in who.bindings:
        subject = str(b.subject)
        if b.provider == "telegram" and b.seen_by == mark and _SUBJECT.fullmatch(subject) and int(subject) not in out:
            out.append(int(subject))
    return tuple(out)


async def resolve(link: Link, tos: Iterable[To], bot: int) -> dict[Key, tuple[int, ...] | None]:
    """Чаты каждого различного адресата; `None` — чтение адресата отказало. Агент не ответил на пачку целиком —
    исключение наверх."""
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
            log.info("events: адресат %s не прочитан (%s) — его строки ждут следующего круга", k[0], one.name)
            out[k] = None
        else:
            out[k] = chats(one, bot)
    return out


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


__all__ = ["Found", "Key", "addresses", "chats", "key", "resolve"]

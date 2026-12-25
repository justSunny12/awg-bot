"""root.py — корень «⚙️ Настройки»: разделы дверями, у каждого — что настроено; что на деле — на экране раздела.

Корень — куда идут чинить, поэтому он открывается, когда что-то сломано: ключи настроек — одним `settings.get`, прочее —
той же пачкой, и отказ одного чтения оставляет строку раздела без состояния, а не роняет экран. То, что знает только
служба хоста (порт интерфейса, чей резолвер), читается рядом и недолго: молчащую службу корень не ждёт. Отказано всё —
отказ говорит вход; права сменились — тоже. Есть ли шлюзы, знает панель: перечень слотов отдельно не читается.
"""
from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Final

from awgbot.agent.backups import api as backups_api
from awgbot.agent.backups.model import DAY, ENABLED, HOUR, BackupsState
from awgbot.agent.firewall import api as firewall_api
from awgbot.agent.firewall.model import Filter
from awgbot.agent.health.model import ALERTS_ON
from awgbot.agent.notify.eventq.model import QUIET_END, QUIET_ON, QUIET_START
from awgbot.agent.notify.mail import api as mail_api
from awgbot.agent.peers import api as peers_api
from awgbot.agent.peers.model import Iface
from awgbot.agent.resolver import api as resolver_api
from awgbot.agent.resolver.model import Users
from awgbot.agent.settings.model import MONITOR_MINUTES
from awgbot.agent.subscription.model import GRACE_DAYS
from awgbot.agent.updates import api as updates_api
from awgbot.agent.updates.model import Installed, UpdatesState
from awgbot.bot import errors, reads, screens
from awgbot.bot.agent import Link
from awgbot.bot.handlers.admin.settings import common
from awgbot.bot.keyboards.bar import steps
from awgbot.bot.keyboards.settings import terms as kb
from awgbot.bot.middleware import ADMIN
from awgbot.bot.settings import section, values
from awgbot.proto.errors import RemoteError
from awgbot.render.panel import admin as panel_words
from awgbot.render.settings import root as words
from awgbot.render.settings import terms

KEYS: Final = (QUIET_ON, QUIET_START, QUIET_END, ALERTS_ON, GRACE_DAYS, ENABLED, DAY, HOUR, MONITOR_MINUTES)

HOST_WAIT_S: Final = 3.0                 # сколько корень ждёт службу хоста


@dataclass(frozen=True)
class Seen:
    """`None` — не прочиталось; `box` — вход ящика, пусто — ящика нет."""
    v: values.Values | None
    installed: Installed | None
    ifaces: Sequence[Iface] | None
    users: Users | None
    filter: Filter | None
    box: str | None
    backups: BackupsState | None
    updates: UpdatesState | None


def _kept(got: Sequence[Any]) -> list[Any]:
    """Ответы пачки, отказы — `None`; отказано всё или права сменились — отказ наружу."""
    failed = [e for e in got if isinstance(e, RemoteError)]
    lost = next((e for e in failed if errors.kind_of(e) == "denied"), failed[0] if len(failed) == len(got) else None)
    if lost is not None:
        raise lost
    for e in failed:
        errors.note(e, errors.kind_of(e))
    return [None if isinstance(one, RemoteError) else one for one in got]


async def _seen(link: Link) -> Seen:
    updates = link.of(updates_api.Api, "updates")
    batch, *host = await asyncio.gather(
        link.batch(values.call(link, *KEYS), updates.installed.call(), link.of(firewall_api.Api, "firewall").filter.call(),
                   link.of(mail_api.Api, "notify.mail").box.call(), link.of(backups_api.Api, "backups").state.call(),
                   updates.state.call()),
        reads.tried(link.of(peers_api.Api, "peers").ifaces_strict(), HOST_WAIT_S),
        reads.tried(link.of(resolver_api.Api, "resolver").users(), HOST_WAIT_S))
    got = _kept([*batch, *host])
    box = None if isinstance(batch[3], RemoteError) else "" if got[3] is None else str(got[3].login)
    return Seen(v=None if got[0] is None else values.Values(got[0]), installed=got[1], filter=got[2], box=box,
                backups=got[4], updates=got[5], ifaces=got[6], users=got[7])


def _backups(s: Seen) -> str:
    phrase = None if s.backups is None else bool(s.backups.encryption)
    if s.v is None:
        return "" if phrase is None else words.phrase(phrase)
    return words.backups((s.v.num(DAY), s.v.num(HOUR)) if s.v.on(ENABLED) else None, phrase)


def _rows(s: Seen, gateways: bool) -> list[tuple[str, str]]:
    v, main = s.v, next((i for i in s.ifaces or () if i.role == "main"), None)
    quiet = (v.num(QUIET_START), v.num(QUIET_END)) if v is not None and v.on(QUIET_ON) else None
    own = None if s.users is None else s.users.mode == "private"
    return [
        (kb.door(kb.NOTIFY, terms.NOTIFY), "" if v is None else words.notify(quiet, v.on(ALERTS_ON))),
        (kb.door(kb.SERVER, terms.SERVER), words.server(None if main is None else main.port, own)),
        *([] if gateways else [(kb.door(kb.GATEWAYS, panel_words.GATEWAYS), words.NO_GATEWAYS)]),
        (kb.door(kb.SSH, terms.SSH),
         "" if s.filter is None else words.ssh(int(s.filter.ssh_port), len(s.filter.allow) if s.filter.enabled else None)),
        (kb.door(kb.MAIL, terms.MAIL), "" if s.box is None else words.mail(s.box)),
        (kb.door(kb.SUBS, terms.SUBS), "" if v is None else words.subs(v.num(GRACE_DAYS))),
        (kb.door(kb.BACKUPS, terms.BACKUPS), _backups(s)),
        (kb.door(kb.MONITOR, terms.MONITOR), "" if v is None else terms.every(v.num(MONITOR_MINUTES))),
        (kb.door(kb.SERVICE, terms.SERVICE), ""),
        (kb.door(kb.UPDATES, terms.UPDATES), "" if s.updates is None else words.updates(str(s.updates.available))),
    ]


def _parts(s: Seen, gateways: bool) -> screens.Parts:
    version = "" if s.installed is None else str(s.installed.version)
    return words.page(steps(ADMIN), version, _rows(s, gateways)), common.under(gateways, at_root=True)


section.declare(section.Section(kb.ROOT, kb.kind(kb.ROOT), _seen, _parts))

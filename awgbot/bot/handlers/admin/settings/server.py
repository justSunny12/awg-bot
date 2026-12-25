"""server.py — «🖥 Сервер AWG»: то, что уходит в новые ссылки, — адрес, имя, DNS, MTU, — и порт с подсетью, которые
меняет только переезд.

Порт и подсеть, версию модуля и поколение знает служба хоста: она молчит — эти строки без значения, а экран открывается:
адрес, имя и DNS правят и тогда.

DNS в конфиге устройства — два поля, на экране — одна строка. Назван один адрес — он идёт в оба: система устройства
опрашивает серверы не по порядку, и публичный вторым номером увёл бы запросы мимо своего резолвера. Второй адрес пишется
первым; первый не записался — второй возвращается прежним: пара не остаётся разнородной.
"""
from __future__ import annotations

import asyncio
import ipaddress
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Final

from awgbot.agent.configs.model import KEEPALIVE, MTU, SERVER_HOST, SERVER_NAME
from awgbot.agent.health import api as health_api
from awgbot.agent.health.model import AwgModule
from awgbot.agent.migration import api as migration_api
from awgbot.agent.migration.model import Generation, MigrationState
from awgbot.agent.peers import api as peers_api
from awgbot.agent.peers.model import Iface
from awgbot.agent.resolver import api as resolver_api
from awgbot.agent.resolver.model import DNS1, DNS2, Users
from awgbot.agent.settings.model import HOST, IP_TYPO
from awgbot.bot import errors, reads, screens
from awgbot.bot.agent import Link
from awgbot.bot.handlers.admin.settings import common
from awgbot.bot.keyboards.settings import terms as kb
from awgbot.bot.settings import moving, section, values
from awgbot.bot.settings.values import Values
from awgbot.proto.errors import RemoteError
from awgbot.render.settings import server as words
from awgbot.render.settings import terms

log = logging.getLogger(__name__)
SEC: Final = kb.SERVER


@dataclass(frozen=True)
class Seen:
    """`ifaces`, `module`, `generation` — со слов службы хоста: `None` — не прочиталось."""
    v: Values
    users: Users
    moving: MigrationState
    ifaces: Sequence[Iface] | None
    module: AwgModule | None
    generation: Generation | None


def _host(got: Any) -> Any:
    """Ответ о хосте; служба хоста не ответила или занята — `None`, иной отказ — наружу."""
    if not isinstance(got, RemoteError):
        return got
    kind = errors.kind_of(got)
    if kind not in ("host", "host_busy"):
        raise got
    errors.note(got, kind)
    return None


async def _seen(link: Link) -> Seen:
    migration = link.of(migration_api.Api, "migration")
    got, ifaces, module = await asyncio.gather(
        link.batch(values.call(link, SERVER_HOST, SERVER_NAME, MTU, KEEPALIVE),
                   link.of(resolver_api.Api, "resolver").users.call(), migration.state.call(),
                   migration.generation.call()),
        reads.tried(link.of(peers_api.Api, "peers").ifaces_strict()),
        reads.tried(link.of(health_api.Api, "health").awg_module()))
    v, users, state = reads.batch_ok(got[:3], "")
    return Seen(Values(v), users, state, _host(ifaces), _host(module), _host(got[3]))


def _pair(u: Users) -> tuple[str, ...]:
    """Выдаваемые адреса без повтора."""
    return tuple(dict.fromkeys(str(a) for a in (u.dns1, u.dns2) if a))


def _whose(u: Users) -> str:
    if u.mode == "private":
        return words.OWN
    return f"{words.WILL_BE_OWN if u.decision == 'pending' else words.PUBLIC} · {kb.door(kb.RESOLVER, words.SET_UP)}"


def _parts(s: Seen, gateways: bool) -> screens.Parts:
    v = s.v
    main = next((i for i in s.ifaces or () if i.role == "main"), None)
    reason = moving.blocked(s.moving, s.generation)
    port = words.UNREAD if main is None else words.port(main.port, str(main.subnet))
    rows = [(words.ADDRESS, kb.value(SEC, SERVER_HOST, words.address(v.text(SERVER_HOST)))),
            (words.NAME, kb.value(SEC, SERVER_NAME, v.text(SERVER_NAME))),
            (words.DNS, kb.value(SEC, DNS1, ", ".join(_pair(s.users)))), (terms.WHOSE, _whose(s.users)),
            (words.MTU, kb.value(SEC, MTU, str(v.num(MTU)))), (words.KEEPALIVE, words.keepalive(v.text(KEEPALIVE))),
            (words.PORT, port if reason else f"{port} · {kb.door(kb.MOVE, words.CHANGE)}"),
            (words.MODULE, words.module("" if s.module is None else str(s.module.version),
                                        0 if s.generation is None else int(s.generation.applied)))]
    wrong = ""
    if main is not None and main.port is not None and main.declared is not None and main.declared != main.port:
        wrong = words.port_differs(int(main.declared), int(main.port))
    if reason:
        wrong += words.blocked(reason)
    return terms.page(kb.path(), terms.SERVER, rows, words.NOTE, tail=wrong), common.under(gateways)


# ── ввод ─────────────────────────────────────────────────────────────────────
def _addresses(text: str) -> tuple[str, str]:
    """Один или два адреса IPv4 через запятую или пробел; один — в оба поля."""
    parts = text.replace(",", " ").split()
    if not parts:
        raise section.Bad(terms.EMPTY)
    if len(parts) > 2:
        raise section.Bad(words.DNS_COUNT)
    for one in parts:
        try:
            ipaddress.IPv4Address(one)
        except ValueError:
            raise section.Bad(words.not_ip(one)) from None
    return parts[0], parts[-1]


async def _put_dns(link: Link, pair: tuple[str, str]) -> None:
    before = (await values.read(link, DNS2)).text(DNS2)
    await values.put(link, DNS2, pair[1])
    try:
        await values.put(link, DNS1, pair[0])
    except RemoteError as e:
        if errors.unsure(e) is None:                       # исход неизвестен — первый мог и записаться
            try:
                await values.put(link, DNS2, before)
            except RemoteError as back:
                log.warning("второй адрес DNS не возвращён к прежнему: %s %s", back.name, dict(back.data))
        raise


def _now(*shown: str) -> str:
    return ", ".join(terms.code(one) for one in shown if one)


section.declare(section.Section(
    SEC, kb.kind(SEC), _seen, _parts,
    fields=(section.word(SERVER_HOST, words.ADDRESS, words.LONG_ADDRESS,
                         lambda s: terms.ask(words.ADDRESS_ASK, _now(s.v.text(SERVER_HOST)), words.ADDRESS_HINT),
                         {IP_TYPO: words.IP_TYPO, HOST: words.NOT_HOST}),
            section.word(SERVER_NAME, words.NAME, words.LONG_NAME,
                         lambda s: terms.ask(words.NAME_ASK, terms.plain(s.v.text(SERVER_NAME)), words.NAME_HINT), {}),
            section.Field(DNS1, words.DNS, lambda s: terms.ask(words.DNS_ASK, _now(*_pair(s.users)), words.DNS_HINT),
                          _addresses, _put_dns),
            section.number(MTU, words.MTU, words.MTU_ASK, "", lambda s: s.v.num(MTU)))))

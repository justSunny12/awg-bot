"""ops.py — личный список адресов профиля: добавление пачкой с досевом, удаление, очистка.

Человек вставляет списком из мессенджера, и молча проглотить часть нельзя: отказ — записью с кодом. Потолок
— `app.routing.user_domains_max`; запрещены `app.routing.denylist` и собственные адреса — сервера и почты
(увести их в линк — запереть себя). Править список профиля, которому доступ не разрешён, нельзя.

Досев: только что добавленные домены сразу спрашиваются у своего резолвера пользователей, как спросило бы
устройство, — резолвер кладёт адреса ответа в набор своей директивой. Без этого набор пуст до первого
запроса устройства, а его не будет, пока не истечёт кэш браузера. Последовательно и с общим пределом
(наружу ≤ 10 с): пользователь ждёт ответа; домен, на котором предел исчерпан, и следующие направятся при
первом запросе устройства. Досева нет, когда спрашивать некого: доступ не работает или выключен, сверка не
применилась, адресов резолвера нет.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.access.model import ProfileId
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.routing import engine, sync
from awgbot.agent.routing._core import Core
from awgbot.agent.routing.access.roster import load
from awgbot.agent.routing.domains import parse
from awgbot.agent.routing.model import (DOMAINS_MAX, NOT_ALLOWED, Domain, DomainRefused, DomainsAdded, Entry)
from awgbot.agent.routing.store import INFRA_BAD
from awgbot.proto.errors import ApiError

PRESEED_BUDGET_S: Final = 10.0           # с на весь досев
PRESEED_ASK_S: Final = 3.0               # с на один запрос (внутри общего предела)


def _allowed(c: Core, profile: ProfileId) -> None:
    if not load(c).allowed_for(int(profile)):
        raise ApiError("failed", {"why": NOT_ALLOWED})


def denylist(c: Core) -> list[str]:
    out = {d.strip().lower().lstrip(".") for d in c.denylist() if d.strip()}
    hosts = [str(c.configs.server_host())]
    box = c.mail.box()
    if box is not None:
        hosts += [str(box.imap_host), str(box.smtp_host)]
    for host in hosts:
        host = host.strip().lower()
        if host and not host.replace(".", "").isdigit():     # только имена: адрес в списке бессмыслен
            out.add(host)
    return sorted(out)


def domains(c: Core, profile: ProfileId) -> list[Domain]:
    with c.store.snapshot():
        return list(c.store.domains(int(profile)))


def preseed(c: Core, added: list[str]) -> int:
    if not added or not engine.available(c) or not c.on() or c.store.get(INFRA_BAD):
        return 0
    try:
        listen = c.resolver.users().listen or []
    except (HostRefused, ApiError):
        return 0
    if not listen:
        return 0
    deadline = c.monotonic() + PRESEED_BUDGET_S
    routed = 0
    for dom in added:
        left = deadline - c.monotonic()
        if left <= 0:
            break
        if c.net.ask(str(listen[0]), dom, min(PRESEED_ASK_S, left)):
            routed += 1
    return routed


def add(c: Core, profile: ProfileId, entries: list[Entry]) -> DomainsAdded:
    _allowed(c, profile)
    limit = int(c.conf.get(DOMAINS_MAX))
    accepted, rejected = parse.entries("\n".join(entries), denylist=denylist(c))
    refused = [DomainRefused(entry=chunk[:253], why=why) for chunk, why in rejected]
    existing = set(c.store.domains(int(profile)))
    free = max(0, limit - len(existing))
    added: list[str] = []
    over = 0
    with c.store.tx():
        for dom in accepted:
            if dom in existing:
                refused.append(DomainRefused(entry=dom, why="duplicate"))
                continue
            if len(added) >= free:
                over += 1
                continue
            if c.store.domain_add(int(profile), dom, c.clock.moment()):
                added.append(dom)
    routed = 0
    if added:
        sync.reconcile(c)
        routed = preseed(c, added)
    return DomainsAdded(added=list(added), refused=refused, over_limit=over, limit=limit, routed_now=routed,
                        routed_later=len(added) - routed)


def remove(c: Core, profile: ProfileId, domain: Domain) -> bool:
    _allowed(c, profile)
    removed = c.store.domain_remove(int(profile), str(domain))
    if removed:
        sync.reconcile(c)
    return removed


def clear(c: Core, profile: ProfileId) -> int:
    _allowed(c, profile)
    n = c.store.domains_clear(int(profile))
    if n:
        sync.reconcile(c)
    return n


__all__ = ["add", "clear", "denylist", "domains", "preseed", "remove"]

"""open.py — «вход снаружи открыт всем»: фильтр включён, в списке только имена, ни одно не разрешается и
прежних адресов нет — таблица открыла вход всем (запереть администратора хуже, чем открыть).

Сказать раз на состав имён (логическое имя `firewall.open_told`, ключ `ssh_open_unresolved_seen`): отметка
и событие — одним шагом; адреса появились — отметку снять.
"""
from __future__ import annotations

import logging

from awgbot.agent.firewall._core import Core
from awgbot.agent.firewall.spec.allow import Allowed
from awgbot.proto import events as ev

log = logging.getLogger("awgbot.agent.firewall")


def told(c: Core, a: Allowed) -> None:
    bad: list[str] = []
    if c.enabled() and c.allow() and not a.v4 and not a.v6:
        bad = list(a.bad)
    with c.store.snapshot():
        seen = c.store.open_seen()
    if not bad:
        if seen:
            c.store.open_clear()
        return
    key = ",".join(sorted(bad))
    if seen == key:
        return
    with c.store.tx():
        c.store.open_seen_put(key)
        c.events.emit(ev.evt_firewall_ssh_open_to_all, "", {"names": list(bad)})
    log.warning("файервол: ни одно имя списка входа не разрешается (%s), прежних адресов нет — вход снаружи "
                "открыт всем", ", ".join(bad))


__all__ = ["told"]

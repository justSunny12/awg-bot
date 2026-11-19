"""ops.py — исполнение своего договора gw.sshaccess: откуда SSH открыт всегда, настройки для копии на сервере,
шаг такта монитора, «забыть статику» для «Статуса».

Копия настроек: в неё едут адреса администратора сверх присланных, фильтр и список входа; порт — факт устройства,
адреса имён — факт резолвера: не едут. Запись из копии проверяет все значения до первой записи (отказ — ничего не
тронуто) и пишет файл одним вызовом; перевыставление обвязки — за вызывающим.
"""
from __future__ import annotations

import ipaddress
import logging
from typing import Final

from awgbot.agent.firewall.model import NetAny
from awgbot.agent.gw.host.model import Table
from awgbot.agent.gw.mon.model import Check, Note
from awgbot.agent.gw.sshaccess import follow as follow_step
from awgbot.agent.gw.sshaccess import nets
from awgbot.agent.gw.sshaccess.ctx import Ctx, allow_of
from awgbot.agent.gw.sshaccess.model import Always, Followed, Saved
from awgbot.agent.kernel.host import HostRefusal, HostRefused, api_error
from awgbot.core.fw.model import GwLocal
from awgbot.proto.errors import ApiError, invalid
from awgbot.proto.types import Addr4, Net4

log = logging.getLogger("awgbot.agent.gw.sshaccess")


class GwSsh:
    def __init__(self, ctx: Ctx) -> None:
        self._ctx: Final = ctx

    def always(self) -> Always:
        c = self._ctx
        local = c.host.local()
        env = c.gwhost.env()
        owner, rules = c.owner_static()
        plumbing = c.gwhost.plumbing()
        if plumbing.lan_nets is None:
            # подсети локальной сети последний такт не узнал (или такта ещё не было): «не узнать», а не «закрыто»
            raise api_error(HostRefusal(op="route.link_routes", code="unavailable"))
        current = c.filter_chain()                 # по цепочкам таблицы последнего обхода, не по итогу прогона
        lan6 = list(nets.LOCAL6)
        if plumbing.lan_nets6 is not None:
            lan6 = nets.collapse([str(n) for n in plumbing.lan_nets6] + list(nets.LOCAL6))
        return Always(admin_ips=tuple(Addr4(str(a)) for a in env.admin_ips),
                      admin_extra=tuple(NetAny(str(a)) for a in (local.admin_ips_extra or ())),
                      server=c.server_host()[:253],
                      lan=tuple(Net4(n) for n in nets.collapse([str(n) for n in plumbing.lan_nets])),
                      lan6=tuple(NetAny(n) for n in lan6),
                      peer_nets=tuple(Net4(str(n)) for n in env.peer_lan_nets),
                      current=current,
                      omv_rules=rules if owner is not None and owner.kind == "omv" else 0)

    def saved(self) -> Saved:
        local = self._ctx.host.local()
        return Saved(admin_extra=tuple(NetAny(str(a)) for a in (local.admin_ips_extra or ())),
                     filter=bool(local.ssh_filter), allow=tuple(allow_of(local)))

    def saved_put(self, saved: Saved) -> bool:
        extra = _nets_checked(saved.admin_extra, "admin_extra")
        allow: list[str] = []
        for i, raw in enumerate(saved.allow):
            if nets.shape(raw) is not None:
                raise _bad("allow", i)
            val = nets.norm(raw)
            if val not in allow:
                allow.append(val)
        c = self._ctx
        with c.lock:
            local = c.host.local()
            if (tuple(local.admin_ips_extra or ()) == tuple(extra) and bool(local.ssh_filter) == saved.filter
                    and allow_of(local) == allow):
                return False
            return c.host.local_put(GwLocal(admin_ips_extra=tuple(NetAny(e) for e in extra),
                                            ssh_filter=bool(saved.filter), ssh_allow=tuple(allow)))

    def follow(self, table: Table | None) -> tuple[Followed | None, tuple[Check, ...]]:
        self._ctx.seen_table(table)
        try:
            return follow_step.follow(self._ctx, table)
        except (HostRefused, ApiError) as e:
            # `firewall.env` не прочитан — шаг такта ничего не решает и не пишет: «не узнать», а не «не запущен»
            log.warning("шлюз: SSH-доступ на такте не сверен: %s", e)
            return None, (Check("ssh_port", None, "ssh", note=Note("unread")),)

    def forget_static(self) -> None:
        self._ctx.owner_forget()


def _bad(field: str, i: int) -> ApiError:
    """Значение копии не по форме: поле договора (`field`) и место значения в нём (`path`)."""
    err = invalid(f"{field}.{i}", "shape")
    return ApiError(err.name, {"field": field, **err.data})


def _nets_checked(raw: tuple[str, ...], field: str) -> list[str]:
    out: list[str] = []
    for i, e in enumerate(raw):
        try:
            val = nets.bare(str(ipaddress.ip_network(str(e).strip(), strict=False)))
        except ValueError:
            raise _bad(field, i) from None
        if val not in out:
            out.append(val)
    return out


__all__ = ["GwSsh"]

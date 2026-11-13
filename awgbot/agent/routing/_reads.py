"""_reads.py — чтения договора для экранов: раздел профиля, что видно на главной и в карточке,
кому можно разрешить, главная администратора, «⚙️ Параметры».

Все — из базы, настроек и последнего замера монитора: экран не ждёт сети. Решения те же, что
у прежних имён (`routing_client_visible`, `routing_health_for_client`, `routing_admin_status`,
`routing_monitor_info`, `routing_lists_info`): чтение их зовёт, а не повторяет.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from awgbot.agent.access.model import ProfileId
from awgbot.agent.routing.model import (AdminLine, AdminShown, Grantable, Lent, Panel, Params, Shown, StandbyLine,
                                        Switch)

if TYPE_CHECKING:
    from awgbot.agent.routing.ops import Routing


def shown(r: "Routing", profile: ProfileId) -> Shown:
    """Видимость и строка «работает» — как у прежних экранов; счёт — по субъекту профиля."""
    client = r.p.devices.client(profile)
    visible = bool(r.routing_client_visible(client))
    on, total = r.routing_device_counts(profile)
    return Shown(visible=visible, on=on, total=total, ok=r.routing_health_for_client(client) if visible else None)


def _switch(dev: Any) -> Switch:
    return Switch(device=int(dev.id), name=str(dev.name)[:64], on=bool(dev.routing_on), keyed=bool(dev.is_managed),
                  owner=int(dev.client_id), held=dev.holder_client_id is not None)


def panel(r: "Routing", profile: ProfileId) -> Panel:
    """Раздел профиля: переключатели субъекта (свои непереданные, затем удерживаемые — порядок
    прежнего экрана), свои переданные другим, счёт, личный список, живость канала."""
    client = r.p.devices.client(profile)
    on, total = r.routing_device_counts(profile)
    lent = [Lent(device=int(d.id), name=str(d.name)[:64], holder=int(d.holder_client_id))
            for d in r.routing_lent_out(profile) if d.holder_client_id is not None]
    return Panel(visible=bool(r.routing_client_visible(client)),
                 devices=[_switch(d) for d in r.routing_devices(profile)], lent=lent, on=on, total=total,
                 domains=list(r.routing_domains(profile)), link_ok=bool(r.routing_link_ok()))


def grantable(r: "Routing") -> list[Grantable]:
    return [Grantable(profile=int(c.id), name=str(c.name)[:64], allowed=bool(c.routing_allowed))
            for c in r.routing_grantable_clients()]


def admin_shown(r: "Routing") -> AdminShown:
    """Главная администратора — по его профилю: видимость, строка «работает», сводка слотов
    (только когда строка «работает» есть — так её рисовал прежний экран)."""
    admin = r.admin_profile()
    client = r.p.devices.client(admin) if admin is not None else None
    visible = bool(client is not None and r.routing_client_visible(client))
    ok = r.routing_health_for_client(client) if visible else None
    info = r.routing_admin_status() if ok is not None else None
    line = None if info is None else AdminLine(
        ok=bool(info["ok"]), active=str(info["active"])[:200], active_slot=int(info["active_slot"] or 0),
        active_virtual=bool(info["active_virtual"]),
        standby=[StandbyLine(name=str(s["name"])[:200], slot=int(s["slot"]), state=s["state"])
                 for s in info["standby"]])
    return AdminShown(visible=visible, ok=ok, line=line)


def params(r: "Routing") -> Params:
    info = r.routing_monitor_info()
    lists = r.routing_lists_info()
    return Params(probe_seconds=int(info["probe_seconds"]), window=int(info["window"]), need=int(info["need"]),
                  availability=int(info["availability"]), window_minutes=int(info["window_minutes"]),
                  standby_minutes=int(info["standby_minutes"]), failover=bool(info["failover"]),
                  interval_minutes=int(info["interval_minutes"]), lists_count=int(lists["count"]),
                  lists_updated_at=lists["updated_at"], lists_age_seconds=lists["age_seconds"],
                  lists_every_hours=int(lists["every_hours"]), lists_sources=int(lists["sources"]))

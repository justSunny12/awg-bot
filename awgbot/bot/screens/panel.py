"""panel.py — главная администратора: чтения у агента одной пачкой, сборка шапки — здесь.

Шапку пишет прежний текст главной (`texts.admin_panel`) по прежним ключам статуса (`ok`, `uptime`,
`online_count`, `online_profiles`, `cpu`, `ram_used_mb`, `disks`, `age_seconds`, `traffic_rx` …):
`Head` собирает их из ответов агента — здоровье хоста, записи на связи, месяц сервера и трафик через
шлюзы, профиль администратора, истекающие подписки, найденная версия и ход набора, переезд, — и текст
печатает прежние байты.

Обходы агента. Шапка — одна пачка; число устройств без профиля — второе чтение: номер служебного
профиля приходит в первой.

Прочее вызывающий читает у агента сам и отдаёт сюда видом `Legacy` (имя — с тех пор, как это давал
прежний слой): РФ-доступ на главной (видимость, здоровье, строка шлюзов), строку резерва словами бота
и у гостевого экземпляра — его состояние для первой строки (`guest_dict`).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from awgbot.agent.health.model import Load, Shown
from awgbot.agent.reserve.guest.model import GuestState
from awgbot.bot import keyboards as kb
from awgbot.bot import texts
from awgbot.render import timeutil


@dataclass(frozen=True)
class Progress:
    """Ход переезда — полями с прежними именами (строка «🚚 Переезд» на главной)."""
    clients_done: int
    clients_total: int
    devices_done: int
    devices_total: int


@dataclass(frozen=True)
class Head:
    """Шапка главной из ответов агента: `st` — статус прежними ключами, `admin` — профиль
    администратора (0 — его ещё нет), счётчики, переезд (`None` — не идёт), трафик через шлюзы,
    найденная версия и ход набора (`None` — хода нет)."""
    st: dict[str, Any]
    admin: int
    expiring: int
    unassigned: int
    mig: Progress | None
    rf: dict[str, Any]
    update_tag: str
    update_run: dict[str, Any] | None


@dataclass(frozen=True)
class Legacy:
    """Что главной читает вызывающий помимо шапки (см. шапку модуля)."""
    rt_visible: bool = False
    routing_ok: bool | None = None
    routing_info: dict[str, Any] | None = None
    rsv_line: str = ""
    rsv: dict[str, Any] = field(default_factory=dict)
    guest: dict[str, Any] | None = None   # состояние гостевого экземпляра для его первой строки


def guest_dict(g: GuestState) -> dict[str, Any]:
    """Состояние гостевого экземпляра словарём с прежними ключами — тем, что читает первая строка его
    главной (`texts/reserve/guest.main_line`)."""
    return {"name": g.name, "since": g.since, "reason": g.reason, "primary": {"status": g.primary},
            "return": g.return_mode}


def _shown(load: Load | None) -> int | None:
    return None if load is None else int(load.shown)


def status(shown: Shown, online: int, profiles: int, month: tuple[int, int]) -> dict[str, Any]:
    """Статус шапки прежними ключами: живость, аптайм, на связи, замер ресурсов и его возраст, месяц."""
    started = shown.started_at
    taken = shown.metrics_at
    m = shown.metrics
    return {"ok": shown.ok, "uptime": timeutil.fmt_uptime(timeutil.parse_iso(started)) if started else None,
            "online_count": online, "online_profiles": profiles,
            "cpu": _shown(m.cpu), "ram": _shown(m.ram), "disk": _shown(m.disk),
            "disks": [[d.used / 10, d.total / 10] for d in shown.disks],
            "ram_used_mb": shown.ram_used_mb, "ram_total_mb": shown.ram_total_mb,
            "age_seconds": (timeutil.now() - timeutil.parse_iso(taken)).total_seconds() if taken else None,
            "traffic_rx": month[0], "traffic_tx": month[1]}


async def read(agent: Any) -> Head:
    """Шапка главной (см. «Обходы агента» в шапке модуля)."""
    migration = "migration" in agent.caps
    calls = [agent.health.shown.call(), agent.traffic.online.call(), agent.users.service.call(),
             agent.traffic.month_total.call(), agent.traffic.rf_shown.call(), agent.users.admin.call(),
             agent.subscription.expiring.call(), agent.updates.available.call(), agent.updates.fleet_progress.call()]
    if migration:
        calls += [agent.migration.state.call(), agent.migration.progress.call()]
    got = await agent.batch(*calls)
    shown, online, service, total, rf, admin, expiring, tag, run = got[:9]
    unassigned = await agent.devices.count(service)
    mig = None
    if migration and got[9].stage == "running":
        p = got[10]
        mig = Progress(clients_done=int(p.profiles_done), clients_total=int(p.profiles_total),
                       devices_done=int(p.devices_done), devices_total=int(p.devices_total))
    # профили на связи: служебный — не профиль, профиль администратора — такой же
    profiles = len({int(r.profile) for r in online if int(r.profile) != int(service)})
    return Head(st=status(shown, len(online), profiles, (int(total.month.rx), int(total.month.tx))),
                admin=int(admin.id) if admin is not None else 0, expiring=len(expiring), unassigned=int(unassigned),
                mig=mig,
                rf={"rx": int(total.rf_server.rx), "tx": int(total.rf_server.tx), "error": rf.error, "show": rf.visible},
                update_tag=str(tag),
                update_run=None if run is None else {"tag": str(run.tag), "n": int(run.n), "total": int(run.total)})


def parts(head: Head, legacy: Legacy, *, bot_username: str, guest: bool) -> tuple[str, Any]:
    """(текст, клавиатура) главной; `guest` — главная гостевого экземпляра (первой строкой — где он
    работает и почему)."""
    text = texts.admin_panel(head.st, legacy.routing_ok, migration=head.mig, rf=head.rf, bot_username=bot_username,
                             expiring=head.expiring, routing_info=legacy.routing_info, unassigned=head.unassigned,
                             update_tag=head.update_tag, update_run=head.update_run, rsv_line=legacy.rsv_line,
                             rsv=legacy.rsv or None)
    if guest:
        from awgbot.bot.texts.reserve import guest as gt
        text = gt.main_line(legacy.guest or {}) + "\n\n" + text
    return text, kb.admin_main(routing_visible=legacy.rt_visible, self_client_id=head.admin, guest=guest)


__all__ = ["Head", "Legacy", "Progress", "guest_dict", "parts", "read", "status"]

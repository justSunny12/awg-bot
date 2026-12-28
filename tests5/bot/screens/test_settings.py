"""«⚙️ Настройки» администратора — эталоны на стенде над собранной ролью сервера: корень и разделы «Уведомления»,
«События профилей», «Сервер AWG», «Свой резолвер», «Подписки», «Мониторинг»; тумблер, ввод значения слоем, переспрос и
отмена. Настройки мира пишет сам администратор операцией, как из чата.

Цена ошибки: администратор видит не те пороги и часы, что действуют; тумблер возвращается вторым касанием; новое
значение ушло в файл, а экран показывает прежнее.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from awgbot.agent.migration import api as migration_api
from awgbot.agent.resolver import api as resolver_api
from awgbot.agent.settings import api as settings_api
from awgbot.core.host.model import AwgModule
from awgbot.proto.types import Port
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world as W
from tests5.bot.screens.kit import world_admin as A
from tests5.bot.screens.kit.shots import Shot, WorldFn, press, stand, start, take, text
from tests5.bot.screens.kit.world import ADMIN, World
from tests5.bot.screens.test_admin_main import named_host  # noqa: F401 — фикстура

OWN_DNS = {"app.client_config.dns1": "10.8.1.1", "app.client_config.dns2": "10.8.1.1"}
DOMAIN = {"app.network.server_host": "vpn.example.org", "app.client_config.server_name": "AWG-SRV"}
QUIET = {"quiet_hours.quiet_hours_enabled": "true"}


def host(w: World) -> None:
    """Чего модель хоста не говорит, а «Сервер AWG» показывает: порт интерфейса, модуль ядра, резолвер пользователей."""
    model = w.agent.model

    def params(iface: str, stage: str = "live") -> Any:
        got = model.params(iface, stage)
        return replace(got, port=Port(43125)) if iface == "awg0" else got
    w.agent.host.answer_with("dns.users_state", model.users_state)
    w.agent.host.answer_with("iface.params", params)
    w.agent.host.answer_with("host.port_busy", lambda port: None)
    w.agent.host.answer_with("host.awg_module", lambda: AwgModule("3.1.20260812", "s"))


def held(conf: dict[str, str] | None = None, *, moving: bool = False, prepared: bool = False, own_dns: bool = False,
         deployed: bool = False) -> WorldFn:
    """Установка с людьми и записанными настройками `conf`; `moving` — переезд профилей идёт, `prepared` — второй интерфейс
    поднят, а переезд не начат, `own_dns` — свой резолвер решён при переезде, `deployed` — доступ через шлюзы развёрнут, а
    шлюзов нет."""
    async def build(w: World) -> None:
        host(w)
        await A.people(w)
        for key, value in (conf or {}).items():
            await w.wire(w.admin, settings_api.Api, "settings", "set", key, value)
        if own_dns:
            await w.wire(w.admin, resolver_api.Api, "resolver", "decision_put", "pending")
        if deployed:
            await A.routing(w, enabled=False)
        if moving:
            await A.migration(w)
        elif prepared:
            await w.wire(w.admin, migration_api.Api, "migration", "prepare", None, None)
        await A.finish(w)
        await W.seen(w, w.admin, "Admin")
    return build


def opened(sec: str) -> tuple:
    return start(""), press("set:root:open::"), press(f"set:{sec}:open::")


def _shot(sid: str, steps: tuple, conf: dict[str, str] | None = None, *, ready: tuple = (start(""),), title: str = "",
          **world: bool) -> Shot:
    return Shot(sid, "admin", steps, held(conf, **world), title or catalog.load("admin")[sid][0], me=ADMIN, ready=ready)


START, HOST, DNS, GRACE = ("set:notify:edit:quiet_hours.quiet_hours_start:", "set:srv:edit:app.network.server_host:",
                           "set:srv:edit:app.client_config.dns1:", "set:subs:edit:grace.grace_days:")
BONUS, POLL = "set:subs:edit:limits.traffic_bonus_gb:", "set:mon:edit:app.scheduler.monitor_minutes:"
# ввода с непонятным часом и тумблера с положением в кнопке у 4.2.0 в наборе не было; шлюзы без единого шлюза в панель не
# вставали
ADDED = {"adm.set.notify.edit.bad", "adm.set.notify.toggle", "adm.set.root.deployed"}
SHOTS = (
    _shot("adm.set.root", (press("set:root:open::"),), DOMAIN),
    _shot("adm.set.root.deployed", (press("set:root:open::"),), DOMAIN, deployed=True,
          title="настройки: РФ-доступ развёрнут, шлюзов нет — «🛰» в панели, строки о шлюзах нет"),
    _shot("adm.set.notify", (press("set:notify:open::"),), ready=opened("root")[:2]),
    _shot("adm.set.notify.off", (press("set:notify:open::"),), {"resource_alerts.enabled": "false"}),
    _shot("adm.set.notify.quiet", (press("set:notify:open::"),), {**QUIET, "resource_alerts.thresholds_percent.cpu": "90"}),
    _shot("adm.set.notify.toggle", (press("set:notify:toggle:quiet_hours.quiet_hours_enabled:on"),), ready=opened("notify"),
          title="уведомления: тихие часы включены касанием"),
    _shot("adm.set.notify.mail_off", (press("set:notify:toggle:notifications.email_fallback:on"),), ready=opened("notify")),
    _shot("adm.set.notify.edit", (press(START),), QUIET, ready=opened("notify")),
    _shot("adm.set.notify.edit.done", (text("22"),), QUIET, ready=(*opened("notify"), press(START))),
    _shot("adm.set.notify.edit.bad", (text("25"),), QUIET, ready=(*opened("notify"), press(START)),
          title="начало тихих часов: не час — переспрос"),
    _shot("adm.set.notify.edit.cancel", (press("x:set_notify:0"),), QUIET, ready=(*opened("notify"), press(START))),
    _shot("adm.set.ncl", (press("set:ncl:open::"),), ready=opened("notify")),
    _shot("adm.set.srv", (press("set:srv:open::"),), {**DOMAIN, **OWN_DNS}),
    _shot("adm.set.srv.ip", (press("set:srv:open::"),),
          {**DOMAIN, "app.network.server_host": "203.0.113.10", "app.client_config.dns2": "8.8.8.8"}),
    _shot("adm.set.srv.blocked", (press("set:srv:open::"),), DOMAIN, moving=True),
    _shot("adm.set.srv.host", (press(HOST),), {**DOMAIN, **OWN_DNS}, ready=opened("srv")),
    _shot("adm.set.srv.host.done", (text("vpn2.example.org"),), {**DOMAIN, **OWN_DNS}, ready=(*opened("srv"), press(HOST))),
    _shot("adm.set.srv.dns", (press(DNS),), {**DOMAIN, **OWN_DNS}, ready=opened("srv")),
    _shot("adm.set.srv.dns.done", (text("1.1.1.1, 8.8.8.8"),), {**DOMAIN, **OWN_DNS}, ready=(*opened("srv"), press(DNS))),
    _shot("adm.set.dns", (press("set:dns:open::"),), DOMAIN, ready=opened("srv")),
    _shot("adm.set.dns.later", (press("set:dns:do:later:"),), DOMAIN, ready=(*opened("srv"), press("set:dns:open::"))),
    _shot("adm.set.dns.never", (press("set:dns:do:never:"),), DOMAIN, ready=(*opened("srv"), press("set:dns:open::"))),
    _shot("adm.set.subs", (press("set:subs:open::"),)),
    _shot("adm.set.subs.edit", (press(GRACE),), ready=opened("subs")),
    _shot("adm.set.subs.edit.done", (text("21"),), ready=(*opened("subs"), press(GRACE))),
    _shot("adm.set.subs.bonus_off", (press("set:subs:open::"),), {"limits.traffic_bonus_gb": "0"}),
    _shot("adm.set.subs.bonus_pct", (press("set:subs:open::"),), {"limits.traffic_bonus_gb": "10%"}),
    _shot("adm.set.subs.bonus_pct_cap", (press("set:subs:open::"),), {"limits.traffic_bonus_gb": "10% 50"}),
    _shot("adm.set.subs.bonus", (press(BONUS),), ready=opened("subs")),
    _shot("adm.set.subs.bonus.bad", (text("много"),), ready=(*opened("subs"), press(BONUS))),
    _shot("adm.set.subs.bonus.done", (text("10% 50"),), ready=(*opened("subs"), press(BONUS))),
    _shot("adm.set.mon", (press("set:mon:open::"),)),
    _shot("adm.set.mon.quiet", (press("set:mon:open::"),), {"app.monitoring.service_failure_alert_loud": "false"}),
    _shot("adm.set.mon.edit", (press(POLL),), ready=opened("mon")),
    _shot("adm.set.mon.edit.bad", (text("0"),), ready=(*opened("mon"), press(POLL))),
    _shot("adm.set.srv.pending", (press("set:srv:open::"),), DOMAIN, own_dns=True),
    _shot("adm.set.dns.blocked", (press("set:dns:open::"),), DOMAIN, ready=opened("srv"), moving=True),
    _shot("adm.set.dns.prepared", (press("set:dns:open::"),), DOMAIN, ready=opened("srv"), prepared=True),
    _shot("adm.set.mon.edit.done", (text("5"),), ready=(*opened("mon"), press(POLL))),
)


@pytest.mark.parametrize("shot", SHOTS, ids=[s.id for s in SHOTS])
async def test_the_settings_are_what_the_admin_sees(shot, named_host, tmp_path, monkeypatch, sockdir):  # noqa: F811
    async with stand(tmp_path, monkeypatch, sockdir, zone=shot.zone) as s:
        block = await take(shot, s)
    catalog.check(shot.role, {shot.id: block})

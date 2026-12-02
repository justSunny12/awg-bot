"""Панель шлюза — эталоны 4.2.0 на стенде над собранной ролью шлюза: хост, линк до сервера, канал, пометка, SSH,
железо, VPN-транзит, сводка здоровья, трафик месяца и свежесть замера. Каждая строка — из фактов модели хоста
шлюза через такт монитора (`gw.mon.refresh` от администратора) и замер ресурсов; эталоны, которым нужен сеанс
канала или команда сервера, проверяются словами панели по фактам.

Цена ошибки: администратор шлюза не видит, что линк лежит, канал конфигурации молчит, SSH открыт без фильтра или
обвязка разошлась, — либо видит позавчерашний замер как свежий.
"""
from __future__ import annotations

import dataclasses
from datetime import datetime, timedelta
from typing import Any, Awaitable, Callable
from zoneinfo import ZoneInfo

import pytest

from awgbot.agent.gw.mon import api as mon_api
from awgbot.agent.settings import api as settings_api
from awgbot.render.clock import Clock
from awgbot.render.panel import gateway as words
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world as W
from tests5.bot.screens.kit import world_gw as GW
from tests5.bot.screens.kit.checks import BOT_USERNAME
from tests5.bot.screens.kit.host_gw import GatewayHost
from tests5.bot.screens.kit.shots import Shot, press, start, take
from tests5.bot.screens.kit.world import ADMIN, World

YEKT = ZoneInfo("Asia/Yekaterinburg")
NOW = datetime(2026, 9, 15, 12, 0, tzinfo=YEKT)          # «сейчас» эталонов 4.2.0
G, T, M = 1024 ** 3, 1024 ** 4, 1024 ** 2
TICK = NOW - timedelta(minutes=2)                        # такт монитора 2 мин назад

Facts = Callable[[GatewayHost], None]


def gateway(model: GatewayHost, *, tick: datetime = TICK, age: int = 40, traffic: bool = False,
            live: bool = False, max_age: int | None = None,
            facts: Facts | None = None) -> Callable[[World], Awaitable[None]]:
    """Мир панели: администратор шлюза; к такту `tick` линк с рукопожатием `age` с назад, замер ресурсов и такт
    монитора. `traffic` — за месяц по линку прошло 3 ГБ ↑ и 0,5 ГБ ↓; `live` — после такта линк снова
    рукопожатился и трафик прошёл (замер «сейчас» делает сам шаг человека); `max_age` — порог свежести
    рукопожатия от администратора."""
    async def build(w: World) -> None:
        await GW.admin(w)
        if facts is not None:
            facts(model)
        if max_age is not None:
            await w.wire(w.admin, settings_api.Api, "settings", "set", "app.gateway.handshake_max_age", str(max_age))
        model.link_handshake = int(tick.timestamp()) - age
        model.uplink_handshake = int(tick.timestamp()) - 30
        if traffic and not live:
            model.link_rx, model.link_tx = 3 * G, G // 2
        W.at(w, tick)
        await W.measure(w)
        await w.wire(w.admin, mon_api.Api, "gw.mon", "refresh")
        if live:
            model.link_handshake = int(NOW.timestamp()) - age
            model.link_rx, model.link_tx = 3 * G, G // 2
        W.at(w, NOW)
    return build


def _set(**kw: Any) -> Facts:
    def put(m: GatewayHost) -> None:
        for k, v in kw.items():
            setattr(m, k, v)
    return put


MENU = (press("gw:panel:"),)
READY = (start(""),)
# эталон → (шаги, факты хоста, мир, пояс показа)
CASES: dict[str, tuple[tuple[Any, ...], dict[str, Any], dict[str, Any], str]] = {
    "gw.panel.start": ((start(""),), {}, {"tick": NOW, "traffic": True}, ""),
    "gw.panel": (MENU, {"lan_mode": True}, {}, ""),
    "gw.panel.zone": (MENU, {"lan_mode": True}, {}, "Asia/Kolkata"),
    "gw.panel.refresh": ((press("gw:refresh:"),), {"lan_mode": True}, {"live": True}, ""),
    "gw.panel.refresh.link": ((start("refresh"),), {"lan_mode": True}, {"live": True}, ""),
    "gw.panel.channel.offline": (MENU, {"mark": "unmarked"}, {}, ""),
    "gw.panel.unconfirmed": (MENU, {"mark": "unconfirmed", "sshd_kind": "omv", "ssh_chain": False}, {}, ""),
    "gw.panel.waiting": (MENU, {"lan_mode": True, "kernels_missing": ("6.6.31+rpt-rpi-2712",)}, {}, ""),
    "gw.panel.whole_days": (MENU, {"uptime": 12 * 86400}, {}, ""),
    "gw.panel.no_ssh": (MENU, {"silent": {"host.sshd_listening"}}, {}, ""),
    "gw.panel.link_late": (MENU, {}, {"tick": NOW - timedelta(seconds=40), "age": 720}, ""),
    "gw.panel.link_late.raised": (MENU, {}, {"age": 720, "max_age": 900}, ""),
    "gw.panel.link_hours": (MENU, {}, {"age": 3 * 3600}, ""),
    "gw.panel.down": (MENU, {"link_up": False, "uptime": None}, {}, ""),
    "gw.panel.broken": (MENU, {"mark": "foreign", "link_up": False, "sshd_up": False, "cpu_step": (97, 100),
                               "temp_mc": 81_000, "ram_available": 477 * M, "throttle_word": 0x1,
                               "silent": {"fw.gw_table"}}, {}, ""),
    "gw.panel.own_pending": (MENU, {"lan_mode": True, "resolver_up": False}, {}, ""),
}


def _shot(sid: str) -> tuple[Shot, GatewayHost]:
    steps, facts, world, zone = CASES[sid]
    model = GatewayHost()
    title = catalog.load("gateway")[sid][0]
    ready = () if steps[0][0] == "start" else READY
    shot = Shot(sid, "gateway", steps, gateway(model, facts=_set(**facts), **world), title, me=ADMIN, ready=ready,
                zone=zone or GW.ZONE)
    return shot, model


SHOTS = tuple(_shot(sid)[0] for sid in sorted(CASES))      # для потолка «эталон без сценария»


@pytest.mark.parametrize("sid", sorted(CASES))
async def test_the_gateway_panel_is_what_the_admin_saw_in_the_previous_version(sid, tmp_path, monkeypatch, sockdir):
    shot, model = _shot(sid)
    async with GW.stand(tmp_path, monkeypatch, sockdir, model=model, zone=shot.zone) as s:
        block = await take(shot, s)
    catalog.check(shot.role, {shot.id: block})


async def test_refresh_link_measures_the_gateway_now(tmp_path, monkeypatch, sockdir):
    """Ссылка «обновлено … 🔄» — замер монитора от администратора, а не показ прошлого такта."""
    shot, model = _shot("gw.panel.refresh.link")
    async with GW.stand(tmp_path, monkeypatch, sockdir, model=model) as s:
        await take(shot, s)
        ticks = [c for c in s.agent.log.acts if c[1] == "gw.mon.refresh"]
    assert len(ticks) == 2, "замера монитора по ссылке не было"


# ── слова панели по фактам: эталоны, которым стенд ещё не даёт сеанса канала или команды сервера ──────────────
BASE = words.Panel(
    host="pi", role="", uptime=12 * 86400 + 3 * 3600, link_up=True, link_alive=True, age=40, server="awg-srv",
    channel=False, mark="confirmed", updating="",
    ssh=words.Ssh(port=22, owner="none", sshd_down=False, current=True, filter=False, allow=0),
    cpu=12.0, temp_c=48.0, ram_used=1630 * M, ram_total=3975 * M,
    disks=[(26 * G, 114 * G), (int(1.08 * T), int(1.68 * T)), (0, 932 * G)], at=TICK.isoformat())
LAN = dataclasses.replace(BASE, transit=True)
WORDS: dict[str, words.Panel] = {
    "gw.panel.unmarked.online": dataclasses.replace(BASE, mark="unmarked", channel=True),
    "gw.panel.channel.active": dataclasses.replace(LAN, channel=True, role="active"),
    "gw.panel.channel.standby": dataclasses.replace(
        BASE, channel=True, role="standby", ssh=dataclasses.replace(BASE.ssh, filter=True, allow=2)),  # type: ignore[arg-type]
    "gw.panel.upd": dataclasses.replace(BASE, updating="1.3.0"),
}


def _body(block: str) -> str:
    """Текст сообщения ленты эталона: от строки отправки или правки до клавиатуры."""
    lines = block.rstrip("\n").split("\n")
    first = next(i for i, ln in enumerate(lines) if ln.startswith(("= edit #", "+ send #"))) + 1
    last = next((i for i in range(first, len(lines)) if lines[i].startswith("  [")), len(lines))
    return "\n".join(lines[first:last])


@pytest.mark.parametrize("sid", sorted(WORDS))
def test_the_panel_words_of_channel_shots_are_what_the_admin_saw(sid):
    text = words.panel_text(Clock(tz=YEKT, now=NOW), BOT_USERNAME, WORDS[sid])
    assert text == _body(catalog.load("gateway")[sid][1])


def test_without_a_bot_name_the_refresh_line_is_plain_text():
    text = words.panel_text(Clock(tz=YEKT, now=NOW), "", BASE)
    assert "href" not in text and text.splitlines()[-1].startswith("<i>")

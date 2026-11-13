"""Рецепт роутера и связь подсетей: о соседях рецепт не говорит ничего. Устройства
сети отвечают соседям заворотом на шлюз (правило «всё нелокальное — на шлюз»
покрывает и адреса в туннеле), а сам роутер — шлюзу: тот маскарадит к его
адресу трафик подсетей других шлюзов. Строк маршрутов до соседей и абзаца о
самом роутере нет ни у основного бота, ни у агента, сколько бы соседей ни было.

Цена ошибки: лишняя строка `/ip route add` с префиксом соседа в туннеле на
роутере увела бы ответы мимо маскарада — и человек копирует блок целиком."""
from __future__ import annotations

import pytest

from awgbot.bot import texts
from awgbot.bot.callbacks import GwCB, GwSlotCB
from awgbot.bot.texts.routing import ROUTER_IP_PLACEHOLDER
from awgbot.domain.gateway import GatewayServices
from awgbot.infra import gwguard
from awgbot.infra.db import Database
from tests.conftest import FakeCallback, FakeMessage
from tests import gwbotkit

NET = "192.168.1.0/24"
GW = "192.168.1.2"
PEERS = ["10.241.0.0/16", "10.242.0.0/16"]


def _mikrotik(text: str) -> list[str]:
    return text.split("<b>MikroTik RouterOS 7</b>\n<pre>", 1)[1].split("</pre>", 1)[0].splitlines()


def _openwrt(text: str) -> list[str]:
    return text.split("<b>OpenWrt</b>\n<pre>", 1)[1].split("</pre>", 1)[0].splitlines()


def _recipe(tab: str, gw: str = GW) -> str:
    return texts.gateway_router_text("NASPi", NET, gw, tab=tab)


def _no_peers(text: str) -> None:
    """Ни маршрута до соседей, ни абзаца о самом роутере, ни префиксов в туннеле."""
    assert "Связь подсетей" not in text and "сам роутер" not in text, text
    assert not any(p in text for p in PEERS) and "10.24" not in text, text


# ── текст рецепта ────────────────────────────────────────────────────────────

def test_the_recipe_has_no_neighbour_routes_on_either_tab():
    """На обеих вкладках единственный маршрут — по умолчанию через шлюз в
    своей таблице; маршрутов до подсетей других шлюзов нет."""
    mt, ow = _recipe("mt"), _recipe("ow")
    assert [ln for ln in _mikrotik(mt) if ln.startswith("/ip route add")] == \
        [f"/ip route add dst-address=0.0.0.0/0 gateway={GW} routing-table=antiblock"], mt
    assert [ln for ln in _openwrt(ow) if ln.startswith("ip route add")] == \
        [f"ip route add default via {GW} table vpn"], ow
    _no_peers(mt)
    _no_peers(ow)


def test_the_recipe_does_not_take_neighbour_subnets_at_all():
    """Параметра подсетей соседей у рецепта больше нет: передать их нечем, и
    ни один вызывающий не вернёт строки по ошибке."""
    with pytest.raises(TypeError):
        texts.gateway_router_text("NASPi", NET, GW, peer_nets=PEERS)          # type: ignore[call-arg]


def test_the_recipe_ends_with_the_tab_hint():
    """Абзаца после рецепта нет: последняя строка — подсказка своей вкладки."""
    assert _recipe("mt").endswith("Правило <code>asym-via-gw</code> — выше <code>drop invalid</code>; fasttrack выключить")
    assert _recipe("ow").endswith("<code>iptables</code> — в <code>/etc/firewall.user</code>")


def test_a_tab_shows_only_its_own_recipe():
    """Вкладки: на MikroTik нет команд OpenWrt и наоборот — человек копирует
    блок целиком, и чужие команды в нём сломали бы роутер."""
    mt, ow = _recipe("mt"), _recipe("ow")
    assert "<b>MikroTik RouterOS 7</b>" in mt and "<b>OpenWrt</b>" not in mt and "uci commit" not in mt
    assert "<b>OpenWrt</b>" in ow and "<b>MikroTik RouterOS 7</b>" not in ow and "/ip firewall mangle" not in ow
    assert texts.gateway_router_text("NASPi", NET, GW) == mt, "вкладка по умолчанию — MikroTik"


def test_recipe_head_names_the_gateway_net_and_address_and_drops_the_panel_hint():
    """Шапка — имя, подсеть и адрес шлюза одной строкой; без адреса — плейсхолдер
    и строка, где его взять (экран «🔀 VPN-транзит» бота шлюза); с адресом —
    строки нет."""
    got = _recipe("mt", gw="")
    assert got.startswith(f"🛜 <b>Настройка роутера для NASPi</b> · <code>{NET}</code> · шлюз <code>{ROUTER_IP_PLACEHOLDER}</code>\n"), got
    assert f"<code>{ROUTER_IP_PLACEHOLDER}</code> — адрес шлюза в локальной сети: он на экране «🔀 VPN-транзит»" in got, got
    assert ROUTER_IP_PLACEHOLDER not in _recipe("mt") and "адрес шлюза в локальной сети" not in _recipe("mt")


# ── основной бот: «❓ Роутер» в карточке слота ───────────────────────────────

def _main_agent():
    """Подставной агент: слот с VPN-транзитом и соседями — подсети соседей в карточке слота есть,
    рецепт их не берёт."""
    from dataclasses import replace
    from awgbot.agent.access.model import Who
    from awgbot.bot.agent import AgentClient
    from tests.fakeagent import FakeAgent
    fake = FakeAgent("client")
    fake.answer("access.whoami", Who(actor="telegram:1", participant=1, roles=["admin"], profile=None, holder=None,
                                     held=[], name="A"))
    card = fake.samples["slots.card"]
    row = card.rows[0]
    row = replace(row, gateway=replace(row.gateway, lan_subnets=[NET], lan_mode=True),
                  device=replace(row.device, name="Pi4"))
    fake.answer("slots.card", replace(card, rows=[row], peer_nets=list(PEERS)))
    return AgentClient.connect(fake)


@pytest.mark.parametrize("tab", ["mt", "ow"])
async def test_the_main_bot_recipe_has_no_neighbour_lines(fake_bot, tab):
    from awgbot.bot.agent import scope
    from awgbot.bot.handlers.settings import slots
    msg = FakeMessage(chat_id=1, user_id=1, bot=fake_bot)
    cb = FakeCallback(message=msg, user_id=1, bot=fake_bot)
    agent = _main_agent()
    with scope("telegram:1", None):
        await slots.gw_slot_router(cb, GwSlotCB(action="router", slot=1, val=tab), agent)
    text = msg.sent[-1][1]
    assert text.startswith("🛜 <b>Настройка роутера для Pi4</b>"), text
    _no_peers(text)
    assert text == texts.gateway_router_text("Pi4", NET, tab=tab)


# ── агент: «❓ Роутер» на экране «🔀 VPN-транзит» ────────────────────────────

@pytest.fixture()
def svc(tmp_path):
    db = Database(tmp_path / "gw.db"); db.init_schema()
    yield GatewayServices(db)
    db.close()


def _unit(monkeypatch, tmp_path, body: str):
    """Юнит обвязки — файл подставного хоста core: чтение идёт через
    gwguard.unit_env и core, как на шлюзе."""
    from awgbot.infra import coreclient
    from tests.corekit import File
    from tests.unit._gw_unit_common import UNIT_FILE
    coreclient._caller.host.files[UNIT_FILE] = File(("[Service]\n" + body).encode(), 0o600)


def test_lan_router_params_do_not_carry_neighbours(svc, tmp_path, monkeypatch):
    """Подсеть — первая из юнита, адрес — из статуса скрипта; PEER_LAN_NETS
    в юните есть, но в рецепт не идёт."""
    _unit(monkeypatch, tmp_path, 'Environment="LAN_SUBNETS=192.168.1.0/24 10.0.0.0/24"\n'
                                 f'Environment="PEER_LAN_NETS={" ".join(PEERS)}"\n')
    monkeypatch.setattr(gwguard, "script_status", lambda: {"LAN_ADDR": GW})
    assert svc.lan_router_params() == (NET, GW)


def test_lan_router_params_without_the_unit(svc, monkeypatch):
    """Обвязки нет (откатили) — пусто в обоих, без исключения."""
    monkeypatch.setattr(gwguard, "unit_env", lambda k: "")
    monkeypatch.setattr(gwguard, "script_status", lambda: {})
    assert svc.lan_router_params() == ("", "")


@pytest.mark.parametrize("tab", ["mt", "ow"])
async def test_the_agent_recipe_has_no_neighbour_lines(svc, fake_bot, tmp_path, monkeypatch, tab):
    from awgbot.bot.handlers import gateway as gh
    from awgbot.common import config
    _unit(monkeypatch, tmp_path, 'Environment="LAN_SUBNETS=192.168.1.0/24"\n'
                                 f'Environment="PEER_LAN_NETS={" ".join(PEERS)}"\n')
    monkeypatch.setattr(gwguard, "script_status", lambda: {"LAN_ADDR": GW})
    svc.set_link_role(True, standby=True, name="NASPi")
    msg = FakeMessage(chat_id=config.ADMIN_ID, user_id=config.ADMIN_ID, bot=fake_bot)
    cb = FakeCallback(message=msg, user_id=config.ADMIN_ID, bot=fake_bot)
    await gwbotkit.thin(svc)(gh.gw_transit_router, cb, GwCB(action="lan_router", val=tab))
    text = msg.sent[-1][1]
    _no_peers(text)
    assert text == texts.gateway_router_text("NASPi", NET, GW, tab=tab)

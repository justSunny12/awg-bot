"""Слушатель канала сервера — частями модуля слотов агента (`agent/slots/channel`),
собран и поднят прежним путём (`awgbot/runtime/linkserver`).

Цена ошибки: прежний путь, отдающий копию модуля, а не его самого, — подмена
теста или крючок main (`_on_fleet`, `_on_join`) ставится на копию, а код читает
своё: «шлюз подключён» и живое сообщение набора молча не приходят, замок набора
двоится; слушатель процесса, которого бот и резерв читают прямо
(`linkserver._server`), — не тот, что разбирает сессии; протокол сервисов,
отставший от тела, — строгая проверка типов не видит вызов, которого у
сервисов нет, и он падает только в бою.
"""
from __future__ import annotations

import ast
import importlib
import types
from pathlib import Path
from typing import Any

import pytest

from awgbot.agent.slots import channel
from awgbot.agent.slots.channel import _ports, _services
from awgbot.common import config, settings
from awgbot.runtime import linkserver
from awgbot.util import gwlink, pairproto

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
PARTS = ("common", "session", "inbound", "deliver", "rekey", "relay", "join", "upd")
CHANNEL = ROOT / "awgbot" / "agent" / "slots" / "channel"
ASSEMBLY = ROOT / "awgbot" / "runtime" / "linkserver" / "__init__.py"


# ── прежний путь — те же объекты ────────────────────────────────────────────

@pytest.mark.parametrize("part", PARTS)
def test_the_old_path_of_each_part_is_the_module_itself(part):
    new = importlib.import_module(f"awgbot.agent.slots.channel.{part}")
    assert importlib.import_module(f"awgbot.runtime.linkserver.{part}") is new
    assert getattr(linkserver, part) is new


def test_the_listener_class_is_built_from_the_parts_of_the_module():
    from awgbot.agent.slots.channel import deliver, inbound, join, rekey, relay, session
    mro = linkserver.LinkServer.__mro__
    for mixin in (session.SessionMixin, inbound.InboundMixin, deliver.DeliverMixin, rekey.RekeyMixin,
                  relay.RelayMixin, join.JoinMixin):
        assert mixin in mro
    assert linkserver._Session is channel.common._Session
    assert linkserver.HELLO_TIMEOUT == channel.common.HELLO_TIMEOUT
    assert linkserver.set_on_fleet is channel.upd.set_on_fleet


def test_the_ports_are_the_modules_of_the_old_layer_and_the_old_package():
    """Порт — сам модуль: подмена атрибута модуля в тесте доходит до тела."""
    h = _ports.host()
    assert h.gwlink is gwlink and h.config is config and h.settings is settings and h.pair is pairproto
    from awgbot.domain.backup import relay as backup_relay
    assert h.relay is backup_relay
    assert h.package is linkserver


# ── сквозной: слушатель процесса по прежнему пути ───────────────────────────

class _World:
    """Сервисы сервера без слотов: слушатель поднимается, слушать ему нечего."""

    def __init__(self) -> None:
        self.ports_seen: list[int | None] = []
        self.delivered: list[tuple[int, str]] = []
        self.out = types.SimpleNamespace(send=[(2, "upd", {"id": "a1b2c3d4"})], live=True, notes=[], server="")
        self.db = types.SimpleNamespace(gateways=lambda: [], gateway=lambda slot: None)
        self.channel = types.SimpleNamespace(account=lambda slot, rx=0, tx=0: None)

    def gateway_rekey_startup(self) -> list[Any]:
        return []

    def gwcfg_channel_port_tick(self, cur: int | None = None) -> None:
        self.ports_seen.append(cur)

    def gwcfg_channel_ports(self, cur: int | None = None) -> list[int]:
        return []

    def fleet_tick(self) -> Any:
        return self.out

    def fleet_delivered(self, slot: int, what: str, body: dict[str, Any]) -> None:
        self.delivered.append((slot, what))


async def test_the_process_listener_by_the_old_path_is_the_one_the_parts_use(monkeypatch):
    monkeypatch.setattr(config, "ROLE", "client")
    port = 18787
    monkeypatch.setattr(linkserver, "channel_port", lambda: port)
    world = _World()
    srv = await linkserver.ensure(world)
    try:
        assert srv is not None and srv is linkserver._server is linkserver.current()
        assert world.channel_touch == srv.touch, "слушатель ставит сервисам доставку сразу после правки"
        assert world.ports_seen == [port], "порт слушателю — подменённый на прежнем пакете"

        # крючок, поставленный на прежнем пакете, доходит до части сопряжения
        joined: list[tuple[str, dict[str, Any], dict[str, Any]]] = []

        async def on_join(event: str, st: dict[str, Any], extra: dict[str, Any]) -> None:
            joined.append((event, st, extra))

        monkeypatch.setattr(linkserver, "_on_join", on_join)
        await srv._join_event("done", {"slot": 2}, err="")
        assert joined == [("done", {"slot": 2}, {"err": ""})]

        # набор обновлений по прежнему пути: слушатель процесса — тот же, крючок — на том же модуле
        sent: list[tuple[int, str]] = []

        async def send(slot: int, kind: str, body: dict[str, Any] | None = None, pad: int | None = None) -> bool:
            sent.append((slot, kind))
            return True

        fleet: list[Any] = []

        async def on_fleet(services: Any, out: Any) -> None:
            fleet.append((services, out))

        from awgbot.runtime.linkserver import upd as old_upd
        monkeypatch.setattr(srv, "send", send)
        monkeypatch.setattr(old_upd, "_on_fleet", on_fleet)
        await channel.upd.fleet_run_tick(world)
        assert sent == [(2, "upd")]
        assert fleet == [(world, world.out)]
        assert world.delivered == [], "«upd» не отмечается доставленным — только commit и revert"
    finally:
        await linkserver.shutdown()
    assert linkserver.current() is None


async def test_the_listener_stays_off_on_the_gateway_role(monkeypatch):
    monkeypatch.setattr(config, "ROLE", "gateway")
    assert await linkserver.ensure(_World()) is None
    assert linkserver._server is None


# ── протокол сервисов — ровно то, что зовут ─────────────────────────────────

def _services_name(node: ast.AST) -> bool:
    if isinstance(node, ast.Name):
        return node.id == "services"
    return (isinstance(node, ast.Attribute) and node.attr == "services"
            and isinstance(node.value, ast.Name) and node.value.id == "self")


def called_names(paths: list[Path]) -> set[str]:
    """Имена у сервисов: `services.x`, `self.services.x`, `getattr/hasattr(services, "x")`."""
    out: set[str] = set()
    for path in paths:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Attribute) and _services_name(node.value):
                out.add(node.attr)
            elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                  and node.func.id in ("getattr", "hasattr") and len(node.args) >= 2
                  and _services_name(node.args[0]) and isinstance(node.args[1], ast.Constant)):
                out.add(str(node.args[1].value))
    return out


def protocol_names(proto: type) -> set[str]:
    """Члены протокола — как их считает сам typing (методы и объявленные поля)."""
    names = set(getattr(proto, "__protocol_attrs__"))
    assert names, f"{proto.__name__}: пустой протокол — сравнивать не с чем"
    return names


def test_the_collector_sees_every_form_of_call(tmp_path):
    src = tmp_path / "probe.py"
    src.write_text("def f(self, services):\n"
                   "    self.services.a()\n    services.b()\n    hasattr(services, 'c')\n"
                   "    getattr(self.services, 'd', None)\n    other.e()\n", encoding="utf-8")
    assert called_names([src]) == {"a", "b", "c", "d"}


def test_the_services_protocol_names_exactly_what_the_listener_calls():
    paths = sorted(CHANNEL.glob("*.py")) + [ASSEMBLY]
    called = called_names(paths)
    assert len(called) > 60, "сборщик имён ослеп — проверка прошла бы даром"
    declared = protocol_names(_services.Services)
    assert called - declared == set(), "слушатель зовёт то, чего нет в протоколе сервисов"
    assert declared - called == set(), "в протоколе сервисов — то, чего слушатель не зовёт"


def test_what_the_protocol_names_the_old_services_have():
    """Исполнение — прежний `Services`: у него есть всё, что объявлено (состояние
    базы и счёт канала — поля экземпляра, их методы — у их классов)."""
    from awgbot.common.gwchan.channelstate import ChannelState
    from awgbot.domain.services import Services
    from awgbot.infra.db import Database
    missing = sorted(n for n in protocol_names(_services.Services) - {"db", "channel"} if not hasattr(Services, n))
    assert missing == []
    assert all(hasattr(Database, n) for n in protocol_names(_services.Db))
    assert all(hasattr(ChannelState, n) for n in protocol_names(_services.Channel))


@pytest.mark.parametrize("proto, module", [
    (_ports.Envelope, gwlink), (_ports.Settings, settings), (_ports.Pair, pairproto),
    (_ports.Conf, config)])
def test_the_module_ports_have_what_their_protocol_names(proto, module):
    assert sorted(n for n in protocol_names(proto) if not hasattr(module, n)) == []


def test_the_relay_port_has_what_its_protocol_names():
    from awgbot.domain.backup import relay as backup_relay
    assert sorted(n for n in protocol_names(_ports.Relay) if not hasattr(backup_relay, n)) == []
    assert sorted(n for n in protocol_names(_ports.Assembly) if n not in ("id", "name", "size", "parts")
                  and not hasattr(backup_relay.Assembly, n)) == []

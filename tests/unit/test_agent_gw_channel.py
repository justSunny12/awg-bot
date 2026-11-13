"""Клиент канала шлюза — частями модуля шлюза агента (`agent/gw/channel`),
собран и поднят прежним путём (`awgbot/runtime/linkclient`).

Цена ошибки: прежний путь, отдающий копию модуля, а не его самого, — подмена
теста (`upd.PAUSE_S`, `upd.svc_busy_wait`) ставится на копию, а код читает
своё, и пауза набора или срок «занят» в бою не те, что проверены; крючок бота,
поставленный входом на пакет (`set_notify`, `set_ask`, `set_edit`), не тот, что
читают части, — итог смены ключей и вопрос о документе молча не приходят в
чат; клиент процесса, которого бот и гостевой канал читают прямо
(`linkclient._client`), — не тот, что держит сессию; переходник к модулю
прежнего слоя, взявший модуль раньше вызова, — подмена атрибута модуля в тесте
до тела не доходит; протокол сервисов, отставший от тела, — строгая проверка
типов не видит вызов, которого у сервисов нет, и он падает только в бою.
"""
from __future__ import annotations

import ast
import asyncio
import importlib
import inspect
import types
from pathlib import Path
from typing import Any

import pytest

from awgbot.agent.gw import channel
from awgbot.agent.gw.channel import _client, _ports, _services
from awgbot.common import config
from awgbot.common.gwchan.channelstate import ChannelState
from awgbot.domain.backup import relay as backup_relay
from awgbot.proto import events as ev
from awgbot.runtime import linkclient
from awgbot.util import backoff, bundlecrypt, gwlink, pairproto
from tests import eventkit

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
PARTS = ("common", "session", "outbox", "feeds", "dispatch", "rekey", "uplink", "keep", "relay", "upd", "join")
MIXINS = (("session", "SessionMixin"), ("outbox", "OutboxMixin"), ("feeds", "FeedsMixin"),
          ("dispatch", "DispatchMixin"), ("rekey", "RekeyMixin"), ("uplink", "UplinkMixin"),
          ("keep", "KeepMixin"), ("relay", "RelayMixin"), ("upd", "UpdMixin"), ("join", "JoinMixin"))
CHANNEL = ROOT / "awgbot" / "agent" / "gw" / "channel"
ASSEMBLY = ROOT / "awgbot" / "runtime" / "linkclient" / "__init__.py"


# ── прежний путь — те же объекты ────────────────────────────────────────────

@pytest.mark.parametrize("part", PARTS)
def test_the_old_path_of_each_part_is_the_module_itself(part):
    new = importlib.import_module(f"awgbot.agent.gw.channel.{part}")
    assert importlib.import_module(f"awgbot.runtime.linkclient.{part}") is new
    assert getattr(linkclient, part) is new


def test_the_client_class_is_built_from_the_parts_of_the_module():
    mro = linkclient.LinkClient.__mro__
    for part, name in MIXINS:
        assert getattr(importlib.import_module(f"awgbot.agent.gw.channel.{part}"), name) in mro
    assert linkclient.DEFAULT_PORT == channel.common.DEFAULT_PORT
    assert linkclient.SEND_TIMEOUT == channel.common.SEND_TIMEOUT
    assert linkclient._BACKOFF is channel.common._BACKOFF


def test_the_parts_log_under_the_old_name():
    """Строки канала в журнале службы узнают по имени журнала — оно прежнее."""
    assert channel.common.log.name == "awgbot.runtime.linkclient.common"


def test_the_ports_are_the_modules_of_the_old_layer_and_the_old_package():
    """Порт — сам модуль: подмена атрибута модуля в тесте доходит до тела."""
    h = _ports.host()
    assert h.gwlink is gwlink and h.config is config and h.backoff is backoff
    assert h.keys is bundlecrypt and h.pair is pairproto and h.relay is backup_relay
    assert h.package is linkclient


# ── переходники берут модуль прежнего слоя при вызове ───────────────────────

def test_the_busy_wait_of_the_update_command_is_read_at_call_time(monkeypatch):
    from awgbot.domain.gateway import upd as gw_upd
    monkeypatch.setattr(gw_upd, "BUSY_WAIT_S", 7)
    assert channel.upd.svc_busy_wait() == 7


def test_the_guard_window_is_read_at_call_time(monkeypatch):
    from awgbot.domain.selfupdate import marks
    monkeypatch.setattr(marks, "guard_minutes", lambda: 3)
    assert channel.upd.settle_max_s() == 3 * 60 + 60


def test_the_alive_mark_reaches_the_marks_module(monkeypatch):
    from awgbot.domain.selfupdate import marks
    seen: list[str] = []
    monkeypatch.setattr(marks, "mark_alive", lambda reason: seen.append(reason) or True)
    assert _ports.host().marks.mark_alive("probe") is True
    assert seen == ["probe"]


def test_the_fleet_texts_and_the_stale_finisher_are_the_old_functions(monkeypatch):
    from awgbot.bot.texts import common as texts_common
    from awgbot.domain.notices import fleet as notes
    h = _ports.host()
    assert h.fleet.agent_reverted("4.1.0", "4.2.0") == notes.agent_reverted("4.1.0", "4.2.0")
    assert (h.fleet.agent_update_failed("4.2.0", "4.1.0", "x", None, state="failed", why="", tries=1)
            == notes.agent_update_failed("4.2.0", "4.1.0", "x", None, state="failed", why="", tries=1))
    monkeypatch.setattr(texts_common, "stale_finisher", lambda head, original: f"{head}|{original}")
    assert h.texts.stale_finisher("a", "b") == "a|b"


async def test_the_guest_actions_reach_the_guest_channel_module(monkeypatch):
    from awgbot.runtime import guestlink
    ran: list[tuple[Any, Any]] = []

    async def run_actions(services: Any, actions: Any) -> None:
        ran.append((services, actions))

    monkeypatch.setattr(guestlink, "run_actions", run_actions)
    svc = object()
    await _ports.host().guest.run_actions(svc, [("guest", "qview", {})])  # type: ignore[arg-type]
    assert ran == [(svc, [("guest", "qview", {})])]


# ── сквозной: клиент процесса по прежнему пути ──────────────────────────────

class _World:
    """Сервисы шлюза без сервера: клиент поднимается, адреса ВПС ещё нет."""

    def __init__(self) -> None:
        self.channel = ChannelState()

    def link_role(self) -> str:
        return "active"

    def rekey_tick_every(self) -> int:
        return 0


async def test_the_process_client_by_the_old_path_is_the_one_the_parts_use(monkeypatch, tmp_path):
    conf = tmp_path / "link.conf"
    conf.write_text("[Interface]\n", encoding="utf-8")
    monkeypatch.setattr(config, "ROLE", "gateway")
    monkeypatch.setattr(config, "GW_LINK_CONF", str(conf))
    monkeypatch.setattr(linkclient, "_client", None)
    asked = asyncio.Event()

    def server_address() -> str:
        asked.set()
        return ""                                         # линка нет — клиент ждёт следующей попытки

    monkeypatch.setattr(linkclient, "server_address", server_address)
    world = _World()
    client = linkclient.ensure(world)
    try:
        assert client is not None and client is linkclient._client
        await asyncio.wait_for(asked.wait(), 5)
        assert not linkclient.online(), "адреса нет — сессии нет"
        assert linkclient.role() == "active", "роль — со слов сервера у сервисов клиента процесса"
        assert linkclient.view() == {"online": False, "role": ""}, "панели роль — только при открытой сессии"

        # крючки, поставленные на прежнем пакете, доходят до частей; итог, который правкой
        # сказать не вышло, — в очередь событий агента сервисов клиента
        world.agent = types.SimpleNamespace(events=eventkit.queue_at(tmp_path / "ev.db"))   # type: ignore[attr-defined]
        edits: list[tuple[int, int, str]] = []
        asks: list[str] = []

        async def edit(chat: int, mid: int, text: str, **kw: Any) -> bool:
            edits.append((chat, mid, text))
            return chat == 1

        async def ask(section: str) -> None:
            asks.append(section)

        linkclient.set_edit(edit)
        linkclient.set_ask(ask)
        monkeypatch.setattr(linkclient, "_edit", edit)            # снятие крючков после теста
        monkeypatch.setattr(linkclient, "_ask", ask)
        await client._rekey_say("superseded", (1, 7))
        await client._rekey_say("withdrawn", (2, 8))
        assert edits == [(1, 7, channel.rekey.REPLACED), (2, 8, channel.rekey.WITHDRAWN)]
        assert eventkit.said_names(world) == [ev.name(ev.evt_gateway_link_keys_withdrawn, "cancelled")], (
            "правка не вышла — событием")
        world.keep_back_in = lambda msg: {"action": "ask"}       # type: ignore[attr-defined]
        await client._keep_reply({"t": "keep_back"})
        assert asks == ["keep"] and client._keep_ready is False
    finally:
        await linkclient.shutdown()
    assert linkclient._client is None


def test_the_client_stays_off_outside_the_gateway_role(monkeypatch):
    monkeypatch.setattr(config, "ROLE", "client")
    monkeypatch.setattr(linkclient, "_client", None)
    assert linkclient.ensure(_World()) is None
    assert linkclient._client is None


# ── протоколы — ровно то, что зовут ─────────────────────────────────────────

_SERVICE_NAMES = ("services", "svc")                      # `svc = self.services` у набора обновлений


def _services_name(node: ast.AST) -> bool:
    if isinstance(node, ast.Name):
        return node.id in _SERVICE_NAMES
    return isinstance(node, ast.Attribute) and node.attr == "services"


def called_names(paths: list[Path]) -> set[str]:
    """Имена у сервисов: `services.x`, `svc.x`, `<что угодно>.services.x`,
    `getattr/hasattr(services, "x")`."""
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
    src.write_text("def f(self, services, svc):\n"
                   "    self.services.a()\n    services.b()\n    hasattr(services, 'c')\n"
                   "    getattr(self.services, 'd', None)\n    svc.e()\n    _client.services.g()\n"
                   "    gwservices.h\n    other.i()\n", encoding="utf-8")
    assert called_names([src]) == {"a", "b", "c", "d", "e", "g"}


def test_the_services_protocol_names_exactly_what_the_client_calls():
    paths = sorted(CHANNEL.glob("*.py")) + [ASSEMBLY]
    called = called_names(paths)
    assert len(called) > 70, "сборщик имён ослеп — проверка прошла бы даром"
    declared = protocol_names(_services.Services)
    assert called - declared == set(), "клиент зовёт то, чего нет в протоколе сервисов"
    assert declared - called == set(), "в протоколе сервисов — то, чего клиент не зовёт"


def test_what_the_protocol_names_the_old_services_have():
    """Исполнение — прежний `GatewayServices`: у него есть всё, что объявлено
    (состояние канала — поле экземпляра, его члены — у экземпляра его класса)."""
    from awgbot.domain.gateway import GatewayServices
    missing = sorted(n for n in protocol_names(_services.Services) - {"channel"} if not hasattr(GatewayServices, n))
    assert missing == []
    state = ChannelState()
    assert all(hasattr(state, n) for n in protocol_names(_services.Channel))


def test_the_client_protocol_is_exactly_the_members_of_the_parts():
    """Метод части видит соседей только через протокол клиента: член части,
    которого в нём нет, строгая проверка типов не увидит."""
    methods: set[str] = set()
    for part, name in MIXINS:
        mixin = getattr(importlib.import_module(f"awgbot.agent.gw.channel.{part}"), name)
        methods |= {n for n, v in vars(mixin).items() if not n.startswith("__")
                    and (inspect.isfunction(v) or isinstance(v, (bool, type(None))))}
    fields = set(vars(linkclient.LinkClient(types.SimpleNamespace(channel=ChannelState()))))
    assert protocol_names(_client.Client) == methods | fields


@pytest.mark.parametrize("proto, module", [
    (_ports.Envelope, gwlink), (_ports.Conf, config), (_ports.Backoff, backoff), (_ports.Keys, bundlecrypt),
    (_ports.Pair, pairproto), (_ports.Relay, backup_relay)])
def test_the_module_ports_have_what_their_protocol_names(proto, module):
    assert sorted(n for n in protocol_names(proto) if not hasattr(module, n)) == []


def test_the_adapter_ports_and_the_package_have_what_their_protocol_names():
    h = _ports.host()
    for proto, obj in ((_ports.Marks, h.marks), (_ports.Fleet, h.fleet), (_ports.Texts, h.texts),
                       (_ports.Guest, h.guest), (_ports.Package, linkclient)):
        assert sorted(n for n in protocol_names(proto) if not hasattr(obj, n)) == [], proto.__name__
    from awgbot.domain.selfupdate import marks
    assert hasattr(marks, "mark_alive") and hasattr(marks, "guard_minutes")

"""Договор порции «линк слота» без тела модуля: типы `Link`, `LinkState`, `Ping`, операции `links`, `link`,
`link_state`, `ping`, такт `slots.links` в договоре службы хоста (`core/link`) и запись события «порт линка сменён
руками» в каталоге.

Цена ошибки: «не узнать» живое становится обязательным полем (экран рисует «линк лежит», когда служба хоста не
ответила); пинг снова идёт другим числом запросов (медиана не из трёх — карточка скачет); событие о ручном порте
теряет согласованный порт или имя интерфейса, и человеку нечего вернуть руками.
"""
from __future__ import annotations

import dataclasses
import inspect
import tomllib
import typing
from pathlib import Path

import awgbot.proto as proto
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots import model as m
from awgbot.core.link import api as link_api
from awgbot.core.link import model as link_model


def _fields(cls: type) -> dict[str, object]:
    return {f.name: f.type for f in dataclasses.fields(cls)}


def test_the_link_names_agreed_live_ping_rekey_i1_and_the_keys_print():
    assert list(_fields(m.Link)) == ["slot", "iface", "port", "cidr", "server_addr", "gateway_addr", "ok",
                                     "handshake_at", "ext_ip", "port_live", "ping", "ping_failed", "rekey", "i1",
                                     "keys_print"]


def test_the_live_part_of_the_link_may_be_unknown():
    """Не узнать живое — `None`, а не «лежит» (правило «не узнать ≠ нет»)."""
    hints = typing.get_type_hints(m.Link)
    for name in ("ok", "handshake_at", "ext_ip", "port_live", "ping"):
        assert type(None) in typing.get_args(hints[name]), f"Link.{name} не может быть «не узнать»"
    for name in ("slot", "iface", "port", "cidr", "server_addr", "gateway_addr", "ping_failed"):
        assert type(None) not in typing.get_args(hints[name]), f"согласованное Link.{name} стало необязательным"


def test_the_link_state_is_handshake_and_counters():
    assert list(_fields(m.LinkState)) == ["handshake", "rx", "tx", "channel_rx", "channel_tx"]
    assert list(_fields(m.Ping)) == ["ms", "at"]


def test_the_ping_takes_a_slot_and_answers_milliseconds_or_none():
    sig = inspect.signature(slots_api.Api.ping)
    assert list(sig.parameters)[1:] == ["slot"]
    assert typing.get_type_hints(slots_api.Api.ping)["return"] == int | None


def test_the_host_ping_is_the_median_of_three_by_default():
    assert link_model.PING_COUNT == 3
    assert inspect.signature(link_api.Api.slot_ping).parameters["count"].default == link_model.PING_COUNT
    assert list(_fields(link_model.SlotPing)) == ["ms"]


def test_the_slot_link_carries_no_keys():
    """Ключи линка создаёт служба хоста: агент называет интерфейс, порт, подсеть, адрес сервера, keepalive и подсети
    соседей — и ничего секретного."""
    assert list(_fields(link_model.SlotLink)) == ["iface", "port", "net", "endpoint_host", "keepalive",
                                                  "peer_lan_nets", "client_subnet"]
    assert link_model.SlotPutStep.__args__ == ("reassert", "adopt")  # type: ignore[attr-defined]


def test_the_port_changed_outside_event_names_slot_port_agreed_and_iface():
    cat = tomllib.loads((Path(proto.__file__).with_name("events.toml")).read_text(encoding="utf-8"))
    rec = cat["evt_gateway_link_port_changed_outside"]
    assert rec["owner"] == "agent.slots"
    assert rec["fields"] == {"slot": "slot", "port": "int", "agreed": "int", "iface": "ifname"}
    assert "variants" not in rec and "once" not in rec, "одно событие на ручной порт — правило тела, не отметки"

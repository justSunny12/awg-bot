"""Договор порции «адреса локальных сетей в туннеле» без тела модуля: пределы пространства и слотов, причины
отказа подсетей и подсетей вне таблицы закрытыми перечнями, форма таблицы службы хоста, такт `slots.lanmap`
в перечне договора, схема адресов в туннеле (помощники этих тестов сверены с эталоном шлюзов).

Цена ошибки: потолок слотов расходится с числом префиксов в пространстве — шестнадцатый шлюз получает служебные
адреса; новая причина отказа появляется молча, и бот не знает, что сказать; схема адресов расходится с той, что
считают шлюзы, — адреса в туннеле на сервере и на шлюзе разные, и сеть за шлюзом не видна.
"""
from __future__ import annotations

import dataclasses
import inspect
import typing

import pytest

from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots import model as m
from awgbot.agent.wire.gwchan import forms
from awgbot.core.route import api as route_api
from awgbot.core.route import model as route_model

from ._make import prefix, twin


def test_the_slot_ceiling_is_the_number_of_slot_prefixes_in_the_space():
    """/12 — шестнадцать /16: пятнадцать слотам, шестнадцатый — служебный."""
    assert route_model.LAN_SLOT_MAX == m.SLOTS_MAX == m.GATEWAYS_MAX.limits.hi == 15


def test_the_space_default_is_a_12_of_the_private_ranges():
    assert m.LAN_SPACE.default == "10.240.0.0/12"
    assert forms.in_space(m.LAN_SPACE.default)


def test_the_refusal_reasons_of_a_subnet_are_a_closed_list():
    why = typing.get_type_hints(m.LanRefused)["why"]
    assert set(typing.get_args(why)) == {"many", "format", "ipv6", "public", "wide", "host", "reserved", "overlap",
                                         "twin", "users", "link"}


def test_a_stored_subnet_outside_the_table_is_reserved_wide_or_overlap():
    assert set(typing.get_args(m.LanIssueKind)) == {"reserved", "wide", "overlap"}
    assert [f.name for f in dataclasses.fields(m.LanIssue)] == ["kind", "net", "twin", "other", "other_twin",
                                                                 "blocks_link"]


def test_the_lan_read_names_nets_twins_space_resolver_and_peers():
    assert [f.name for f in dataclasses.fields(m.Lan)] == ["slot", "nets", "twins", "addr", "space", "resolver",
                                                           "peer_nets", "peer_links", "lists", "peer_ack"]
    assert [f.name for f in dataclasses.fields(m.Space)] == ["problem", "table_error", "issues"]
    assert [f.name for f in dataclasses.fields(m.LanPut)] == ["kept", "refused", "twins"]


def test_the_space_read_may_be_off_and_the_twins_are_a_list_of_nets():
    hints = typing.get_type_hints(slots_api.Api.lan_space)
    assert type(None) in typing.get_args(hints["return"]), "выключенное пространство некуда сказать"
    assert inspect.signature(slots_api.Api.lan_twins).parameters.keys() == {"self"}


def test_the_host_table_is_put_as_a_whole_image():
    params = list(inspect.signature(route_api.Api.lanmap_put).parameters)[1:]
    assert params == ["entries", "space", "prefixes"]
    assert [f.name for f in dataclasses.fields(route_model.LanEntry)] == ["slot", "link", "real", "twin"]
    assert [f.name for f in dataclasses.fields(route_model.LanPrefix)] == ["slot", "prefix"]


@pytest.mark.parametrize("slot, real, want", [
    (1, "192.168.1.0/24", "10.240.1.0/24"),
    (2, "192.168.1.0/24", "10.241.1.0/24"),
    (2, "192.168.68.0/22", "10.241.68.0/22"),
    (1, "10.0.0.0/16", "10.240.0.0/16"),
    (1, "172.16.5.0/24", "10.240.5.0/24"),
    (15, "172.16.5.0/24", "10.254.5.0/24"),
])
def test_the_twin_scheme_of_these_tests_is_the_reference_of_the_gateways(slot, real, want):
    """Эталон схемы адресов в туннеле, по которой считают шлюзы (их `lan_virtual`)."""
    assert twin(slot, real) == want


def test_the_slot_prefixes_never_reach_the_service_16():
    assert [prefix(n) for n in (1, 15)] == ["10.240.0.0/16", "10.254.0.0/16"]
    assert prefix(2, "10.0.0.0/12") == "10.1.0.0/16"


def test_the_host_table_holds_every_subnet_of_every_slot():
    """Пятнадцать слотов по `LAN_SUBNETS_MAX` подсетей — таблица службы хоста их вмещает (иначе `lanmap_put`
    отказал бы образу, который слоты сами приняли)."""
    assert route_model.LAN_ENTRIES >= route_model.LAN_SLOT_MAX * m.LAN_SUBNETS_MAX
    assert route_model.LAN_SLOT_MAX == m.SLOTS_MAX

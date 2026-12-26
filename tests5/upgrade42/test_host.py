"""Что шаги хоста узнают об установке 4.2.0: имена и адреса — словами для команд от root."""
from __future__ import annotations

import pytest

from awgbot.upgrade42.errors import MoveError
from awgbot.upgrade42.rules import host
from awgbot.upgrade42.site import conf, site
from awgbot.upgrade42.source.db import Base
from awgbot.upgrade42.source.files import Tree
from tests5.upgrade42.test_run import move


def told(h, out) -> dict[str, list[str]]:
    move(h, out)
    found: dict[str, list[str]] = {}
    for line in (out / "host").read_text().splitlines():
        found.setdefault(line.partition("=")[0], []).append(line.partition("=")[2])
    return found


def test_the_server_names_its_links_subnets_and_addresses(at_host, tmp_path, ask):
    h = at_host("gateways")
    h.sql("UPDATE devices SET block_reason = 0", "UPDATE clients SET block_reason = 0",
          "UPDATE devices SET block_reason = 1 WHERE id = (SELECT min(id) FROM devices)",
          "UPDATE clients SET block_reason = 2 WHERE id = (SELECT client_id FROM devices ORDER BY id DESC LIMIT 1)",
          "UPDATE devices SET block_reason = 1 WHERE id = (SELECT min(device_id) FROM gateways)")
    got = told(h, tmp_path / "stage")
    assert got["LISTS"] == [host.LISTS] and got["CHANNEL"] == [host.CHANNEL] and got["SUBNET"] == ["10.8.1.0/24"]
    assert got["IFACE"] == ["awg0"]
    assert got["LINK"] == [r[0] for r in ask(h.db, "SELECT link_if FROM gateways")]
    assert sorted(got["ADDR"]) == sorted(r[0] for r in ask(h.db, "SELECT address FROM devices WHERE address <> ''"))
    # адрес закрывает причина самого устройства: одной причины профиля мало, а слот шлюза новая версия не закрывает —
    # назови их, и перенос ждал бы таблицу или адрес, которых не будет, и возвращался бы каждый раз
    assert got["BLOCKED"] == [r[0] for r in ask(h.db, "SELECT address FROM devices WHERE id = (SELECT min(id) FROM devices)")]


def test_the_gateway_names_the_link_and_the_channel_of_its_unit(at_host, tmp_path):
    got = told(at_host("gateway_host"), tmp_path / "stage")
    assert set(got) == {"LINK", "CHANNEL", "DNS_OFF"} and len(got["LINK"]) == 1 and got["CHANNEL"][0].isdecimal()


def test_an_address_that_is_not_one_is_a_refusal(at_host):
    """Её слова станут словами команды от root."""
    h = at_host("users")
    h.sql("UPDATE devices SET address = '10.8.1.9 -j ACCEPT' WHERE id = (SELECT min(id) FROM devices)")
    with pytest.raises(MoveError) as e, Base(h.db) as base:
        tree = Tree(h.root)
        found = conf(tree)
        host.text(site(h.root, tree, found, "server"), base)
    assert "ACCEPT" not in str(e.value)

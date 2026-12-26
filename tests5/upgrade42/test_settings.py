"""Настройки 4.2.0 → файлы частей: что прочла бы 5.0.0 своим загрузчиком, то и было у 4.2.0.

Цена ошибки: сервер, поднявшийся на умолчаниях (другой адрес в конфигах устройств, другой порт); слово `on`, ставшее
признаком; пароль, осевший в файле незнакомых листьев.
"""
from __future__ import annotations

import shutil

import pytest

from awgbot.agent.kernel.conf import _load
from awgbot.upgrade42 import target
from awgbot.upgrade42.errors import MoveError
from awgbot.upgrade42.rules.settings import UNKNOWN, Settings, settings
from awgbot.upgrade42.source.conf import Conf, read
from awgbot.upgrade42.source.files import Tree
from tests5.kit.arch import data_lines
from tests5.upgrade42.conftest import DB420, SETS, role_of

LEAVES = list(data_lines(DB420 / "settings_keys.txt"))


def conf(leaves: dict[str, object]) -> Conf:
    files: dict[str, dict] = {}
    for leaf, value in leaves.items():
        stem, *above, last = leaf.split(".")
        at = files.setdefault(stem, {})
        for part in above:
            at = at.setdefault(part, {})
        at[last] = value
    return Conf(files)


def seen(got: Settings) -> dict[str, dict]:
    """Файлы выхода глазами 5.0.0."""
    return {out.path.removeprefix("/etc/awg-bot/"): _load(out.body.decode()) for out in got.files}


def at(files: dict[str, dict], leaf: str) -> object:
    name, path = target.place(leaf)
    found: object = files[name]
    for part in path.split("."):
        found = found[part]
    return found


@pytest.mark.parametrize("role", ["server", "gateway"])
def test_every_setting_of_the_release_is_known(role):
    got = settings(conf({leaf: 1 for leaf in LEAVES}), role)
    assert set(got.fates) == set(LEAVES) and not {f for f, fate in got.fates.items() if fate in ("unknown", "secret")}
    assert UNKNOWN not in {o.path for o in got.files}


@pytest.mark.parametrize("name", SETS)
def test_the_product_reads_what_the_old_release_did(tmp_path, name):
    shutil.copytree(DB420 / name / "conf", tmp_path / "etc/awg-bot/conf")
    old = read(Tree(tmp_path))
    got = settings(old, role_of(name))
    files = seen(got)
    moved = [leaf for leaf, fate in got.fates.items() if fate == "moved"]
    assert len(moved) > 25 and set(got.fates) == set(old.leaves)
    for leaf in moved:
        assert at(files, leaf) == old.leaves[leaf], leaf
    assert sum(len(list(_flat(f))) for f in files.values()) == len(moved) + sum(f == "changed" for f in got.fates.values())
    assert all((o.owner, o.mode) == ("agent", 0o600) for o in got.files)


def _flat(value: object):
    if isinstance(value, dict) and value:
        for inner in value.values():
            yield from _flat(inner)
    else:
        yield value


@pytest.mark.parametrize("value", ["on", "1e3", "0o17", "12:30", "a: b # c", "", "'", "имя", None, True, 0, 1.5, [], ["no", 1], [{"a": "yes"}], "a\nb"])
def test_a_value_keeps_its_kind(value):
    got = at(seen(settings(conf({"app.network.server_name": value, "app.client_config.keepalive_seconds": value}), "server")), "app.client_config.keepalive_seconds")
    assert got == value and type(got) is type(value)


def test_the_labels_of_periods_go_under_their_declared_section():
    got = seen(settings(conf({"subscription.period_labels.month": "Месяц", "subscription.period_labels.year": "Год"}), "server"))
    assert got == {"agent/subscription.yaml": {"period_labels": {"month": "Месяц", "year": "Год"}}}


@pytest.mark.parametrize("leaf, fate", [
    ("reserve.moved_from", "left"), ("app.reserve.zone", "left"), ("app.guest.x", "left"), ("app.gateway.quorum.x", "left"),
    ("app.gateway.rf_block_minutes", "left"), ("bot_identity.name", "left"), ("app.awg.migration_interface", "left"),
    ("app.role", "host"), ("app.awg.conf_dir", "host"), ("app.gateway.unit", "host"), ("grace.grace_days", "moved"),
    ("app.gateway.monitor_minutes", "other"), ("app.newcomer", "unknown"), ("app.gatewayx.quorum", "unknown"), ("zzz.one", "unknown"),
    ("app.some_password", "secret"), ("zzz.api.Token", "secret"),
])
def test_a_leaf_has_one_fate(leaf, fate):
    got = settings(conf({leaf: "DUMMY"}), "server")
    assert got.fates == {leaf: fate}
    assert bool(got.files) is (fate in ("moved", "unknown")) and (UNKNOWN in {o.path for o in got.files}) is (fate == "unknown")


def test_an_unknown_leaf_is_kept_under_its_file():
    got = seen(settings(conf({"app.new.thing": [1], "zzz.one": "x"}), "server"))
    assert got == {"agent/unknown-4.2.yaml": {"app": {"new": {"thing": [1]}}, "zzz": {"one": "x"}}}


def test_a_bare_heading_of_a_section_is_nothing():
    assert settings(conf({"app.gateway": None, "app.network": {}}), "server").fates == {"app.gateway": "left", "app.network": "left"}


@pytest.mark.parametrize("leaf, value, want, fate, closed", [
    ("updates.poll_schedule", "never", "month", "changed", False), ("updates.poll_schedule", "Never", "month", "changed", False),
    ("updates.poll_schedule", "day", "day", "moved", False), ("app.client_config.dns1", "1.1.1.1", "1.1.1.1", "moved", False),
    ("app.client_config.dns1", "", "", "moved", False),
    ("app.firewall.ssh_allow", ["192.0.2.1", "2001:db8::1", "2001:db8::/64", "a.example"], ["192.0.2.1", "a.example"], "changed", False),
    ("app.firewall.ssh_allow", ["2001:db8::1"], [], "changed", True), ("app.firewall.ssh_allow", [], [], "moved", False),
])
def test_values_the_product_has_no_word_for_are_changed(leaf, value, want, fate, closed):
    got = settings(conf({leaf: value}), "server")
    assert (at(seen(got), leaf), got.fates[leaf], got.closed) == (want, fate, closed)


@pytest.mark.parametrize("leaf, empty, own", [
    ("app.routing.lists_home_urls", [], ["https://a.example/x"]), ("app.routing.link_ports", [], [443]),
    ("app.routing.link_cidrs", None, ["10.99.99.0/30"]), ("app.awg.protocol_id", "", "amnezia-awg")])
def test_an_empty_value_that_meant_the_default_is_left_to_the_default(leaf, empty, own):
    """5.0.0 приняла бы пустое всерьёз: ни списков РФ-доступа, ни порта новому шлюзу, ни имени протокола в ссылках."""
    got = settings(conf({leaf: empty}), "server")
    assert got.files == () and got.fates == {leaf: "changed"}
    kept = settings(conf({leaf: own}), "server")
    assert at(seen(kept), leaf) == own and kept.fates == {leaf: "moved"}


@pytest.mark.parametrize("leaf", ["app.network.self_host", "app.network.server_host"])
def test_an_address_that_was_not_set_is_not_carried_and_not_reported(leaf):
    """Пустое 5.0.0 сочла бы негодным адресом и предупреждала бы о нём администратора на каждом старте."""
    got = settings(conf({leaf: ""}), "server")
    assert got.files == () and got.fates == {leaf: "left"}
    kept = settings(conf({leaf: "vpn.example.org"}), "server")
    assert at(seen(kept), leaf) == "vpn.example.org" and kept.fates == {leaf: "moved"}


@pytest.mark.parametrize("leaf", ["app.client_config.dns1", "app.client_config.dns2"])
def test_a_resolver_on_ipv6_gives_way_to_the_default(leaf):
    got = settings(conf({leaf: "2001:db8::53"}), "server")
    assert got.files == () and got.fates == {leaf: "changed"}


def test_a_value_yaml_has_and_a_setting_cannot_be_is_a_refusal():
    with pytest.raises(MoveError) as e:
        settings(conf({"app.network.server_host": float("nan")}), "server")
    assert (e.value.what, e.value.why) == ("app.network.server_host", "value")


def test_a_host_without_settings_gets_no_files(tmp_path):
    assert read(Tree(tmp_path)) is None and settings(Conf({}), "server").files == ()

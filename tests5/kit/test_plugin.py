"""Самопроверка описи среза резерва: пометка «есть» честна в обе стороны, пути — по форме,
граница корня — по имени, места привязки — корни своего слоя.

Цена ошибки: сторожа границы судят по описи; корень, записанный не туда, молча выводит
из-под правила целый каталог.
"""
from __future__ import annotations

from tests5.kit import plugin
from tests5.kit.arch import ROOT


def _rows() -> tuple[plugin.Root, ...]:
    return plugin.CODE + plugin.SCRIPTS


def test_here_means_on_disk_and_later_means_not_yet():
    for r in _rows():
        exists = (ROOT / r.path).exists()
        if r.since == plugin.HERE:
            assert exists, f"корень {r.path} помечен «есть», а его нет"
        else:
            assert r.since == plugin.LATER, f"корень {r.path}: пометка {r.since!r} — не «есть» и не «будет»"
            assert not exists, f"корень {r.path} уже есть — поставь «есть»"


def test_paths_are_unique_and_well_formed():
    paths = [r.path for r in _rows()]
    assert len(paths) == len(set(paths)), "корни описи повторяются"
    for r in plugin.CODE:
        assert r.path.startswith("awgbot/"), r.path
        assert r.path.endswith("/") or r.path.endswith(".py"), f"{r.path}: каталог — на «/», файл — с расширением"
        assert (ROOT / r.path).is_dir() == r.path.endswith("/") or r.since != plugin.HERE, r.path
    for r in plugin.SCRIPTS:
        assert r.layer == "scripts" and "." in r.path.rsplit("/", 1)[-1], r.path
    for t in plugin.TESTS:
        assert t.startswith("tests5/") and (ROOT / t).exists(), f"тестов среза {t} нет"
        assert (ROOT / t).is_dir() == t.endswith("/"), f"{t}: каталог — на «/»"


def test_module_names_and_the_root_border_go_by_name():
    assert plugin.module("awgbot/core/guest.py") == "awgbot.core.guest"
    assert plugin.module("awgbot/agent/reserve/") == "awgbot.agent.reserve"
    assert "awgbot.agent.reserve" in plugin.modules() and len(plugin.modules()) == len(plugin.CODE)
    assert plugin.root_of("awgbot.agent.reserve") == "awgbot.agent.reserve"
    assert plugin.root_of("awgbot.agent.reserve.fsm.table") == "awgbot.agent.reserve"
    assert plugin.root_of("awgbot.agent.reserved") is None
    assert plugin.root_of("awgbot.agent.gw.reserve.serves") == "awgbot.agent.gw.reserve"
    assert plugin.root_of("awgbot.core.link.pairs") is None
    assert plugin.root_of("awgbot.core.link") is None


def test_in_slice_covers_code_roots_and_slice_tests_only():
    assert plugin.in_slice("awgbot/agent/reserve/fsm/table.py")
    assert plugin.in_slice("awgbot/core/guest.py")
    assert plugin.in_slice("awgbot/agent/roles/guest.py")
    assert plugin.in_slice("tests5/reserve/x/test_a.py")
    assert plugin.in_slice("tests5/core/os/test_core5_os_zonehost.py")
    assert not plugin.in_slice("awgbot/agent/roles.py")
    assert not plugin.in_slice("awgbot/agent/reserved/a.py")
    assert not plugin.in_slice("awgbot/core/guestx.py")
    assert not plugin.in_slice("tests5/core/os/test_core5_os_base.py")


def test_the_tree_has_no_old_layer():
    assert plugin.LEGACY == ()
    assert not plugin.legacy("awgbot/domain/x.py") and not plugin.legacy("awgbot/agent/server.py")


def test_old_layer_is_by_path_and_never_the_slice(monkeypatch):
    monkeypatch.setattr(plugin, "LEGACY", ("awgbot/domain/", "awgbot/bot/", "awgbot/agent/server.py"))
    assert plugin.legacy("awgbot/domain/x.py") and plugin.legacy("awgbot/agent/server.py")
    assert not plugin.legacy("awgbot/agent/serverx.py")
    assert not plugin.legacy("awgbot/bot/reserve/a.py"), "корень среза внутри прежнего каталога — не прежний слой"


def test_attach_places_are_roles_roots_and_serves_belong_to_agent_roots():
    roles = {r.path for r in plugin.CODE if r.layer == "roles"}
    agent = {plugin.module(r.path) for r in plugin.CODE if r.layer == "agent"}
    assert plugin.ATTACH
    for place, serves in plugin.ATTACH.items():
        assert place in roles, f"место привязки {place} — не корень слоя roles"
        base, _, last = serves.rpartition(".")
        assert last == "serves" and base in agent, f"{serves} — не модуль исполнений корня агента"
    assert set(plugin.ATTACH.values()) == {"awgbot.agent.reserve.serves", "awgbot.agent.gw.reserve.serves"}


def test_shared_pairs_name_a_file_outside_the_slice_and_a_module_under_a_root():
    for key, why in plugin.SHARED.items():
        rel, _, target = key.partition(" → ")
        assert why and (ROOT / rel).is_file() and not plugin.in_slice(rel), key
        assert plugin.root_of(target) is not None, key

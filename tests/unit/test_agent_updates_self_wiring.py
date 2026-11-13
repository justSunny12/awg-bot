"""Своя установка агента над прежним слоем: прежние пути — те же объекты, модуль
один на экземпляр и память у сборки агента та же, подмены на прежних местах
(методы экземпляра, имена пакета выпусков, метки, клиент службы хоста) доходят
до тела, сеть закрыта, слова отказов — прежние, шлюз собирает тот же модуль.

Цена ошибки: подмена имени пакета, переставшая доходить до тела, — тест зелёный,
а запрос к GitHub настоящий; вторая сборка модуля со своей памятью — кнопка
читает признак сбоя чужой сборки; отказ перезапуска другими словами — обработчик
бота не узнаёт «служба хоста отказала»; прежний путь с копией вместо объекта —
`DEFAULT_NOTE` роли перестаёт совпадать, и шаг набора получает лишний итог.
"""
from __future__ import annotations

import pytest

from awgbot.agent.updates.github import fetch
from awgbot.agent.updates.github.release import UpdateError
from awgbot.agent.updates.self import _common, install as body
from awgbot.common import config
from awgbot.domain.services import agentports_updates_self as wire
from awgbot.domain.releases import github as ghub
from awgbot.agent.updates.github import release as ghrel
from awgbot.domain import updinstall
from awgbot.domain import updinstall as install
from awgbot.proto.errors import RemoteError
from tests import netguard

pytestmark = pytest.mark.unit


# ── прежние пути ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("old, name, new", [
    ("awgbot.domain.selfupdate.core", "DEFAULT_NOTE", _common.DEFAULT_NOTE),
    ("awgbot.domain.selfupdate.core", "_DefaultNote", _common._DefaultNote),
    ("awgbot.domain.selfupdate.core", "log", _common.log),
    ("awgbot.domain.selfupdate.gate", "UpdatePeer", _common.UpdatePeer),
    ("awgbot.domain.selfupdate.gate", "SERVER_OLD", _common.SERVER_OLD),
    ("awgbot.domain.selfupdate", "UpdatePeer", _common.UpdatePeer),
    ("awgbot.domain.selfupdate", "SERVER_OLD", _common.SERVER_OLD),
    ("awgbot.domain.selfupdate.cache", "_LOCK", _common.LOCK),
    ("awgbot.domain.selfupdate.cache", "_BODY_MAX", _common.BODY_MAX),
    ("awgbot.domain.updinstall", "sig_text", body.sig_text),
    ("awgbot.domain.updinstall", "SERVICE_UNIT", body.SERVICE_UNIT),
    ("awgbot.domain.updinstall", "Refused", body.Refused),
    ("awgbot.domain.updinstall", "_SHA", body._SHA),
    ("awgbot.domain.updinstall", "_SIG_OVERSIZE", body._SIG_OVERSIZE),
])
def test_the_previous_path_gives_the_same_object(old, name, new):
    import importlib
    assert getattr(importlib.import_module(old), name) is new


def test_the_port_of_releases_goes_to_the_one_client_of_the_process():
    """Клиент выпусков у процесса один — его методы и подменяют тесты; второго узла
    (прежнего имени пакета в `selfupdate.core`) нет."""
    from awgbot.agent.updates.github.fetch import GitHub
    from awgbot.domain import releases
    from awgbot.domain.selfupdate import core
    assert releases.github is ghub and type(ghub) is GitHub and not hasattr(core, "updates")


# ── один модуль на экземпляр, память у сборки та же ─────────────────────────

def test_one_module_per_instance_and_the_agent_shares_its_memory(services, db):
    from awgbot.domain.services import Services, agentwire
    first = services.agent.updates_self
    assert first is not None and services.agent.updates_self is first
    assert agentwire.build(services).updates_self.p.live is first.p.live
    other = Services(db)
    assert other.agent.updates_self.p.live is not first.p.live, "у другого экземпляра — своя память"


def test_the_gateway_builds_the_same_module(tmp_path):
    from awgbot.domain.gateway import GatewayServices
    from awgbot.infra.db import Database
    d = Database(str(tmp_path / "gw.db"))
    d.init_schema()
    try:
        gw = GatewayServices(d)
        assert gw.agent.updates_self is not None and gw.agent.updates_self.p.live is wire.live(gw)
        assert gw.update_available_tag() == "" and gw._update_cached_releases() is None
    finally:
        d.close()


# ── подмены на прежних местах доходят до тела ────────────────────────────────

def test_instance_steps_reach_the_body(services, monkeypatch):
    seen: dict = {}
    monkeypatch.setattr(services, "_generation_ceiling", lambda: 7)
    monkeypatch.setattr(ghub, "next_release", lambda **kw: seen.update(kw))
    services.update_next()
    assert seen["max_generation"] == 7
    rel = ghrel.Release(tag="v9.9.9", version=(9, 9, 9), body="", asset_url="u", sha256="x")
    monkeypatch.setattr(services, "update_next", lambda: rel)
    assert services.update_scan() is rel and services.update_available_tag() == "v9.9.9"


def test_package_names_reach_the_step_and_the_result(services, monkeypatch):
    held: list = []
    monkeypatch.setattr(services, "update_block_reason", lambda release: "")
    monkeypatch.setattr(ghub, "download_asset", lambda r: b"DUMMY")
    monkeypatch.setattr(updinstall, "apply", lambda blob, hold="", sha256="", sig=b"": held.append((blob, hold, sha256)))
    rel = ghrel.Release(tag="v9.9.9", version=(9, 9, 9), body="", asset_url="u", sha256="ab" * 32)
    services.apply_update(rel, hold="c0ffee11")
    assert held == [(b"DUMMY", "c0ffee11", "ab" * 32)] and services.db.get_state(_common.PENDING_KEY) == "v9.9.9"
    monkeypatch.setattr(config, "INSTALLED_VERSION", "9.9.9")
    monkeypatch.setattr(ghub, "release_body", lambda tag: "DUMMY-notes")
    from awgbot.domain.notices.updates import update_applied
    note = services.confirm_applied_update()
    assert note is not None and note.text == update_applied("v9.9.9", "DUMMY-notes")
    assert note.keyboard == "update_done" and services.confirm_applied_update() is None


def test_the_sweep_and_the_restart_go_through_the_package(services, monkeypatch):
    from awgbot.core.update.model import PrevData
    from awgbot.domain.selfupdate import prevdata
    from awgbot.domain.services import ServiceError
    monkeypatch.setattr(updinstall, "prev_sweep", lambda: PrevData(state="dropped", version="4.8.0", until=0))
    from awgbot.proto import events as ev
    from tests import eventkit
    assert prevdata.sweep_notes(services.agent.events) == []
    (note,) = eventkit.queued(services, ev.evt_softwareUpdate_prev_data_dropped)
    assert (note.urgency, note.fields) == ("silent", {"version": "4.8.0"})

    def refuse():
        raise UpdateError("DUMMY-refusal")
    monkeypatch.setattr(updinstall, "restart_service", refuse)
    with pytest.raises(ServiceError) as ei:
        services.restart_bot()
    assert str(ei.value) == "DUMMY-refusal"


def test_a_marks_substitute_reaches_the_alive_operation(services, monkeypatch):
    from awgbot.domain.selfupdate import marks
    monkeypatch.setattr(marks, "mark_alive", lambda reason: reason == "DUMMY")
    assert services.agent.updates_self.alive("DUMMY") is True


def test_a_settings_substitute_reaches_the_schedule(services, monkeypatch):
    from awgbot.common import settings
    asked: list = []
    monkeypatch.setattr(settings, "get", lambda key, default=None: "never")
    monkeypatch.setattr(settings, "set_value", lambda key, value: asked.append((key, value)))
    assert services.normalize_update_schedule() is True
    assert asked == [(_common.SCHEDULE_KEY, "month")] and services.updates_muted()


# ── сеть закрыта ─────────────────────────────────────────────────────────────

def test_a_check_without_a_substitute_meets_the_closed_network(services, monkeypatch):
    """Без подмены проверка идёт до сети через пакет прежнего пути — и упирается в
    сторож сети сразу: сбой, а не тихий зелёный ответ."""
    monkeypatch.setattr(fetch, "_RETRY_PAUSE", 0)
    netguard.take()
    assert services.agent.updates_self.check_pair() == (None, True)
    tried = netguard.take()
    assert tried and all("api.github.com" in t for t in tried), tried


# ── слова отказов установки — прежние ────────────────────────────────────────

def test_the_old_path_says_the_refusal_in_its_words():
    assert install.words(body.Refused("guest")) == install.GUEST_REFUSED
    assert install.words(body.Refused("remote", "apply", RemoteError("denied", {"why": "guest"}, via="core"))) \
        == install.GUEST_REFUSED
    assert install.words(body.Refused("arg", "commit", ValueError("DUMMY"))) == f"{install._WHAT['commit']}: DUMMY"
    assert install.words(body.Refused("write", error=OSError("DUMMY"))).endswith(": DUMMY")
    assert set(install._WHAT) == set(body.What.__args__), "каждому вызову — своё начало строки"

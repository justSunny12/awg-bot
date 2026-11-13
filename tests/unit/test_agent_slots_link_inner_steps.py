"""Свои шаги части слотов «линк» — через порт `Hooks`, как в остальных частях слотов.

Тело линка зовёт свои же шаги (слот по номеру, имя и подпись слота, ссылка на
карточку, окружение скрипта линка, первый слот, расхождение конфигурации, состояние
слотов и пинг для экранов) через порт: прежний метод с тем же именем подменяют
на экземпляре сервисов тесты и гостевой экземпляр, и подмена доходит до вызова
изнутри части, как доходила до прежнего тела. Прежний метод зовёт тело модуля
напрямую — без петли.

Цена ошибки: подмена прежнего метода тихо не действует внутри модуля — тест
проверяет подставленный шаг, а тело зовёт настоящий (имя устройства вместо
подписи, настоящий скрипт линка, настоящий пинг из карточки).
"""
from __future__ import annotations

from typing import Any

import pytest

from awgbot.common import config
from awgbot.proto import events as ev
from tests import eventkit
from tests.slotslinkstand import Stand

pytestmark = pytest.mark.unit


class _Reached(BaseException):
    """Подменённый прежний метод позван изнутри части (широкий `except Exception` тела его не глотает)."""


@pytest.fixture()
def slot(services, make_active_client):
    admin = make_active_client(name="A", tg_id=config.ADMIN_ID, device_limit=0)
    pi = services.add_device(admin.id, "NASPi")
    return services.db.gateway_add(pi.device_id, "awglink", 443, "10.99.99.0/30", slot_id=1)


def _reach(monkeypatch, services, name: str) -> None:
    def reached(*_a: Any, **_k: Any) -> None:
        raise _Reached(name)
    monkeypatch.setattr(services, name, reached)


def _drift(monkeypatch, services, key: str = "LAN_MODE") -> list[tuple[str, str, str, str]]:
    """Снимок с бандлом и одно расхождение — без канала и шлюза."""
    items = [(key, "DUMMY", "1", "0")]
    monkeypatch.setattr(services, "gwlink_snapshot", lambda slot: {"bundle": {}})
    monkeypatch.setattr(services, "gwlink_config_drift_items", lambda g, cut=True: list(items))
    return items


# ── подмена на экземпляре сервисов доходит до вызова изнутри части ──────────

def test_the_slot_name_step_is_reached_from_the_display(services, slot, monkeypatch):
    _reach(monkeypatch, services, "_gw_name")
    with pytest.raises(_Reached):
        services._gw_display(slot)


def test_the_escaped_display_step_is_reached_from_the_card_link(services, slot, monkeypatch):
    _reach(monkeypatch, services, "_gw_display_h")
    with pytest.raises(_Reached):
        services._gw_link(slot)


@pytest.mark.parametrize("outer", ["gateway_external_ip", "gateway_ping", "gw_drift_view"])
def test_the_slot_by_number_step_is_reached_from_ping_ip_and_the_drift_screen(services, slot, monkeypatch, outer):
    _reach(monkeypatch, services, "_gw_slot")
    with pytest.raises(_Reached):
        getattr(services, outer)(1)


def test_the_first_slot_step_is_reached_from_the_slot_lookup(services, slot, monkeypatch):
    _reach(monkeypatch, services, "gateway_first_slot")
    with pytest.raises(_Reached):
        services._gw_slot(None)


@pytest.mark.parametrize("step", ["gateway_first_slot", "_slot_env"])
def test_the_unit_move_reaches_the_first_slot_and_the_link_env_steps(services, slot, monkeypatch, step):
    monkeypatch.setattr(config, "ROUTING_GW_INTERFACE", "awglink")
    monkeypatch.setattr(services, "_link_units_stale", lambda: True)
    monkeypatch.setattr(services, "_run_link_script", lambda mode, env=None: pytest.fail("скрипт линка позван"))
    _reach(monkeypatch, services, step)
    with pytest.raises(_Reached):
        services.gateway_units_migrate()


def test_the_card_link_step_is_reached_from_the_drift_text(services, slot, monkeypatch):
    items = _drift(monkeypatch, services)
    _reach(monkeypatch, services, "_gw_link")
    with pytest.raises(_Reached):
        services._gw_drift_text(slot, items, items)


def test_the_drift_note_reaches_the_pending_step(services, slot, monkeypatch):
    """Слова уведомления собирает шаблон события — шаг текста записка больше не зовёт; шаг
    «что канал сам не закроет» — по-прежнему через порт."""
    _drift(monkeypatch, services)
    _reach(monkeypatch, services, "_gw_drift_pending")
    with pytest.raises(_Reached):
        services._gw_drift_note(slot)


def test_the_admin_lines_step_is_reached_in_both_forms(services, slot, monkeypatch):
    items = _drift(monkeypatch, services, "ADMIN_IPS")
    seen: list[tuple[Any, ...]] = []
    monkeypatch.setattr(services, "_gw_admin_drift_lines", lambda g, **kw: seen.append((g.id, kw)) or [])
    services._gw_drift_text(slot, items, items)
    services.gw_drift_view(1)
    assert seen == [(1, {}), (1, {"limit": 0})], "форма вызова — прежняя: без предела и с пределом 0"


def test_the_drift_note_step_is_reached_from_the_bundle_notes(services, slot, monkeypatch):
    monkeypatch.setattr(config, "ROUTING_ENABLED", True)
    _reach(monkeypatch, services, "_gw_drift_note")
    with pytest.raises(_Reached):
        services.gw_bundle_drift_notes()


def test_the_states_step_is_reached_from_the_slot_card(services, slot, monkeypatch):
    _reach(monkeypatch, services, "gateway_states")
    with pytest.raises(_Reached):
        services.gateway_screen_state(1)


def test_the_cached_ping_step_is_reached_from_the_states(services, slot, monkeypatch):
    _reach(monkeypatch, services, "gateway_ping_cached")
    with pytest.raises(_Reached):
        services.gateway_states()


def test_the_failed_ping_step_is_reached_from_the_slot_card(services, slot, monkeypatch):
    monkeypatch.setattr(services, "gateway_states",
                        lambda: [{"gateway": slot, "ping": None, "display": "DUMMY", "active": False}])
    _reach(monkeypatch, services, "gateway_ping_failed_recently")
    with pytest.raises(_Reached):
        services.gateway_screen_state(1, lazy_ping=True)


# ── то же на стенде: шаг порта, подменённый на месте, — во всех вызовах части ──

@pytest.fixture()
def ls(tmp_path):
    stand = Stand(tmp_path / "link.db")
    stand.slot(1)
    yield stand
    stand.close()


def _spy(ls: Stand, name: str, answer: Any = None, *, keep: bool = True) -> list[tuple[Any, ...]]:
    h = ls.ports.h
    orig = getattr(h, name)
    calls: list[tuple[Any, ...]] = []

    def step(*a: Any, **k: Any) -> Any:
        calls.append((a, k))
        return orig(*a, **k) if keep else answer
    h.__dict__[name] = step                              # поверх таблицы стенда
    return calls


def test_the_link_scripts_get_the_env_and_the_first_slot_through_the_port(ls):
    first, env = _spy(ls, "gateway_first_slot"), _spy(ls, "slot_env")
    ls.ports.h.__dict__["link_units_stale"] = lambda: True
    ls.ports.host.link_conf_exists = lambda link_if: True          # type: ignore[method-assign]
    ls.ports.host.link_up = lambda link_if: False                  # type: ignore[method-assign]
    assert ls.link.units_migrate() is True
    assert ls.link.links_adopt() == ["awglink"]
    assert len(first) == 1 and len(env) == 2


def test_the_hand_port_note_names_the_slot_through_the_port(ls):
    # имя слота в событии — данными (имя с подписью), ссылку на карточку ставит интерфейс
    name = _spy(ls, "gw_display")
    ls.ports.host.link_conf_exists = lambda link_if: True          # type: ignore[method-assign]
    ls.ports.host.link_conf_params = lambda link_if: (444, "10.99.99.0/30")   # type: ignore[method-assign]
    assert ls.link.sync_link_ports() == [] and len(name) == 1
    [said] = eventkit.queued(ls)
    assert said.fields["port"] == 444 and said.fields["slot"]["id"] == 1


def test_the_drift_steps_go_through_the_port(ls):
    g = ls.w.gws[1]
    nb = ls.ports.nb
    nb.gwlink_snapshot = lambda slot: {"bundle": {}}               # type: ignore[method-assign]
    nb.gwlink_config_drift_items = lambda gw, cut=True: [("ADMIN_IPS", "DUMMY", "a", "b")]   # type: ignore[attr-defined]
    nb.cut = lambda v: v                                           # type: ignore[attr-defined]
    nb.gwlink_issued_env = lambda gw: {"ADMIN_IPS": ""}            # type: ignore[attr-defined]
    nb.gwcfg_ack = lambda slot: {}                                 # type: ignore[attr-defined]
    pending = _spy(ls, "drift_pending", [("ADMIN_IPS", "DUMMY", "a", "b")], keep=False)
    text = _spy(ls, "drift_text", "DUMMY-TEXT", keep=False)
    note = _spy(ls, "drift_note")
    lines = _spy(ls, "drift_admin_lines", [], keep=False)
    slot_by_no = _spy(ls, "gw_slot")
    link = _spy(ls, "gw_link")
    got = ls.link.bundle_drift_notes()
    assert got == [] and [e.kind for e in eventkit.queued(ls.events)] == [ev.evt_gateway_config_drift]
    assert len(note) == len(pending) == 1 and text == [], "слова собирает шаблон события, не шаг текста"
    ls.link.drift_text(g, [("ADMIN_IPS", "DUMMY", "a", "b")], [])
    ls.link.drift_view(1)
    assert [k for _a, k in lines] == [{}, {"limit": 0}] and len(slot_by_no) == 1 and len(link) == 1


def test_the_screen_steps_go_through_the_port(ls):
    states, cached = _spy(ls, "gateway_states"), _spy(ls, "gateway_ping_cached")
    failed = _spy(ls, "gateway_ping_failed_recently")
    name, shown = _spy(ls, "gw_name"), _spy(ls, "gw_display_h")
    ls.link.screen_state(1, lazy_ping=True)
    assert len(states) == 1 and len(cached) == 1 and len(failed) == 1
    ls.link.gw_link(ls.w.gws[1])
    assert len(shown) == 1 and name, "имя слота — через порт и для подписи"


def test_ping_and_ip_take_the_slot_through_the_port(ls):
    slot_by_no = _spy(ls, "gw_slot")
    ls.link.ping(1)
    ls.link.external_ip(1)
    ls.link.gw_slot(None)
    assert [a for a, _k in slot_by_no] == [(1,), (1,)]

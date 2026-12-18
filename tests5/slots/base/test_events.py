"""События каталога, чей владелец — `agent.slots`: состав и формы записей, перечень выпуска
модуля (`events.py`: `EMITS`, `ONCE`).

Цена ошибки: событие «шлюз на другой линии» несёт обязательную версию и не выпускается для чужой формы; отбой
«шлюз вернулся» не снимает нить; ход подключения перестаёт править одно сообщение (`live`) и шлёт новое на
каждый шаг; «I1 у сервера нет» приходит на каждом такте; слоты снова выпускают тревогу резолвера
администратора или «адрес сервера сменился», которые теперь говорят другие модули.
"""
from __future__ import annotations

import pytest

from tests5.kit import Catalog
from tests5.kit.events import CATALOG_PATH

OWNED = {"evt_gateway_config_drift", "evt_gateway_config_drift_cleared", "evt_gateway_heard", "evt_gateway_silent",
         "evt_gateway_installed", "evt_gateway_join_failed", "evt_gateway_join_progress", "evt_gateway_line_back",
         "evt_gateway_line_other", "evt_gateway_link_i1_missing", "evt_gateway_link_port_changed_outside",
         "evt_gateway_notices_unread", "evt_gateway_rekey_done",
         "evt_gateway_rekey_expired", "evt_gateway_rekey_failed", "evt_gateway_token_apply_failed",
         "evt_gateway_uplink_unreverted"}


@pytest.fixture(scope="module")
def cat() -> Catalog:
    return Catalog.parse(CATALOG_PATH.read_text(encoding="utf-8"))


def _raw(name: str) -> dict:
    import tomllib
    return tomllib.loads(CATALOG_PATH.read_text(encoding="utf-8"))[name]


def test_the_module_owns_exactly_these_records(cat):
    owned = {n for n in cat.names() if cat.owner(n) == "agent.slots"}
    assert owned == OWNED, f"лишние {sorted(owned - OWNED)}, нет {sorted(OWNED - owned)}"


@pytest.mark.parametrize("name", sorted(OWNED))
def test_every_record_is_the_server_side_for_the_admin(cat, name):
    assert _raw(name).get("side") == "server", f"{name}: не сторона сервера"
    assert cat.audience(name) == ("admin",), f"{name}: адресат не администратор"


@pytest.mark.parametrize("gone", ["evt_dns_admin_resolver_down", "evt_dns_admin_resolver_restored"])
def test_resolver_alarms_are_not_the_slots(cat, gone):
    """Тревогу резолвера администратора говорит `resolver`."""
    assert not cat.has(gone) or cat.owner(gone) != "agent.slots", f"{gone} снова у слотов"


def test_the_other_line_event_has_two_variants_and_an_optional_version(cat):
    """Чужая форма выпуска не называет — `version` необязателен; кому обновляться — вариантом."""
    assert set(cat.variants("evt_gateway_line_other")) == {"gateway", "server"}
    assert cat.fields("evt_gateway_line_other") == {"slot": "slot", "version": "version?", "need": "version"}
    rec = _raw("evt_gateway_line_other")
    assert rec.get("thread") == "gateway_line:{slot}" and rec.get("ttl") == "none"


def test_the_line_back_event_clears_the_thread_quietly(cat):
    rec = _raw("evt_gateway_line_back")
    assert rec.get("clears") is True and rec.get("thread") == "gateway_line:{slot}"
    assert rec.get("urgency") == "silent" and rec.get("ttl") == "24h"
    assert cat.fields("evt_gateway_line_back") == {"slot": "slot", "version": "version"}


def test_the_join_progress_edits_one_live_message_and_ends_it(cat):
    rec = _raw("evt_gateway_join_progress")
    assert rec.get("live") == "join:{slot}:{join}" and rec.get("urgency") == "silent" and rec.get("ttl") == "none"
    ends = {v for v, sub in rec.get("variant", {}).items() if sub.get("live_end")}
    assert ends == {"done", "closed"}
    assert {"slot", "join", "state"} <= set(cat.fields("evt_gateway_join_progress"))
    assert cat.fields("evt_gateway_join_progress")["version"] == "version?"


def test_the_i1_missing_is_once_by_the_slots_mark(cat):
    assert _raw("evt_gateway_link_i1_missing").get("once") == "slots.i1_none_told"
    assert cat.fields("evt_gateway_link_i1_missing") == {}


def test_the_drift_carries_items_not_lines(cat):
    assert cat.fields("evt_gateway_config_drift") == {"slot": "slot", "items": "list<drift_item>", "cut": "bool?",
                                                       "reason": "reason_code?", "key": "str?", "n": "int?",
                                                       "os": "os_text?"}
    assert _raw("evt_gateway_config_drift_cleared").get("clears") is True


def test_reasons_are_codes_with_the_system_text_apart(cat):
    assert cat.fields("evt_gateway_token_apply_failed") == {"slot": "slot", "reason": "reason_code", "os": "os_text?"}
    assert cat.fields("evt_gateway_rekey_failed") == {"slot": "slot", "reason": "reason_code?", "os": "os_text?"}
    assert cat.fields("evt_gateway_join_failed", "revert_failed")["os"] == "os_text?"


def test_the_notices_unread_counts():
    assert _raw("evt_gateway_notices_unread")["fields"] == {"slot": "slot", "count": "int", "down": "bool?"}


def test_the_module_emits_exactly_its_records_and_tells_the_i1_once():
    """Перечень выпуска модуля (`slots/events.py`) — ровно его записи каталога; «один раз» — отметка I1 и «шлюз
    молчит» на эпизод."""
    from awgbot.agent.slots import events as slots_events
    assert set(slots_events.EMITS) == OWNED
    assert set(slots_events.ONCE) == {"slots.i1_none_told", "slots.silent_told"}
    assert _raw("evt_gateway_silent").get("once") == "slots.silent_told"

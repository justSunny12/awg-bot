"""Стороны устройства, перевыпуск кода передачи и предел профиля-владельца — тела операций, без
которых карточка устройства пользователя не собирается над агентом.

- `devices.parties`: владелец и держатель — имя профиля и привязки участника по порядку появления
  (то, из чего бот берёт ссылку на человека); профиль без участника — без привязок; устройства нет —
  `no_device`;
- `devices.handover_regenerate`: новый код вместо живого, прежний гаснет; кода нет или устройство
  уже у держателя — `no_handover`; условия выдачи (шлюз, ключ) не перепроверяются — как у прежней
  перевыдачи;
- `traffic.owner_limit`: предел профиля-владельца, у пары переезда — по любой записи.

Цена ошибки: держатель с чужим именем на карточке — ссылка ведёт не к тому человеку; перевыпуск
кода, который уже предъявили, — второй держатель; «лимит профиля» владельца не того профиля —
держатель видит чужой предел.
"""
from __future__ import annotations

import pytest

from awgbot.agent.devices.model import NO_DEVICE, NO_HANDOVER
from awgbot.agent.identity.model import CODE_UNKNOWN
from awgbot.agent.traffic.model import NO_DEVICE as TRAFFIC_NO_DEVICE
from awgbot.proto.errors import ApiError
from tests.devicesstand import DevicesStand
from tests.trafficstand import GB, Stand as TrafficStand

pytestmark = pytest.mark.unit


@pytest.fixture
def st(tmp_path):
    stand = DevicesStand(tmp_path / "devices.db")
    yield stand
    stand.close()


def _why(fn, *args) -> object:
    with pytest.raises(ApiError) as e:
        fn(*args)
    assert e.value.name == "failed"
    return e.value.data.get("why")


# ── стороны ──────────────────────────────────────────────────────────────────

def test_the_parties_name_the_owner_by_profile_and_bindings_and_no_holder_yet(st):
    vera = st.user(500, name="Вера")
    st.ident.label_put("telegram", "500", "Вера Т", "vera_t")
    dev = st.devices.add(vera, "Телефон")
    got = st.devices.parties(dev.id)
    assert got.device == dev.id and got.holder is None
    assert (got.owner.profile, got.owner.name) == (vera, "Вера")
    assert [(b.provider, b.subject, b.label, b.handle) for b in got.owner.bindings] == [
        ("telegram", "500", "Вера Т", "vera_t")]


def test_the_holder_side_appears_once_the_code_is_claimed(st):
    vera = st.user(500)
    dev = st.devices.add(vera, "Телефон")
    st.named = "Артём"
    st.claim(st.devices.handover(dev.id).code, 800)
    got = st.devices.parties(dev.id)
    assert got.owner.profile == vera
    assert got.holder is not None and got.holder.profile == st.devices.get(dev.id).holder
    assert got.holder.name == "Артём"
    assert [(b.provider, b.subject) for b in got.holder.bindings] == [("telegram", "800")]


def test_a_profile_without_a_participant_has_no_bindings_and_a_missing_device_is_refused(st):
    quarantined = st.devices.quarantine("DUMMY-pub", "DUMMY-psk", "203.0.113.7", "awg0")
    assert quarantined is not None
    got = st.devices.parties(quarantined)
    assert got.owner.profile == st.users.service() and got.owner.bindings == [] and got.holder is None
    assert _why(st.devices.parties, 10 ** 6) == NO_DEVICE


# ── перевыпуск кода передачи ─────────────────────────────────────────────────

def test_regenerate_replaces_the_live_code_and_the_old_one_dies(st):
    vera = st.user(500)
    dev = st.devices.add(vera, "Телефон")
    first = st.devices.handover(dev.id)
    second = st.devices.handover_regenerate(dev.id)
    assert second.code != first.code and st.devices.get(dev.id).handover
    with pytest.raises(ApiError) as e:
        st.claim(first.code, 800)
    assert e.value.data.get("why") == CODE_UNKNOWN
    st.claim(second.code, 800)
    assert st.devices.get(dev.id).holder is not None


def test_regenerate_refuses_without_a_live_code_once_held_and_for_a_missing_device(st):
    vera = st.user(500)
    dev = st.devices.add(vera, "Телефон")
    assert _why(st.devices.handover_regenerate, dev.id) == NO_HANDOVER       # кода не выпускали
    st.claim(st.devices.handover(dev.id).code, 800)
    assert _why(st.devices.handover_regenerate, dev.id) == NO_HANDOVER       # код предъявлен — держатель есть
    assert _why(st.devices.handover_regenerate, 10 ** 6) == NO_DEVICE


def test_regenerate_does_not_recheck_the_conditions_of_issue(st):
    """Устройство, ставшее шлюзом после выпуска кода, перевыпуск получает — как прежняя перевыдача:
    условия выдачи проверялись, когда код выпускали."""
    dev = st.devices.add(st.admin_profile, "Ноутбук")
    st.devices.handover(dev.id)
    st.gateways.slots.add(dev.id)
    assert st.devices.handover_regenerate(dev.id).code


# ── предел профиля-владельца ─────────────────────────────────────────────────

def test_the_owner_limit_is_the_limit_of_the_owner_profile_by_either_record_of_a_pair(tmp_path):
    t = TrafficStand(tmp_path / "bot.db")
    try:
        owner, holder = t.profile("o", limit=50 * GB), t.profile("h", limit=5 * GB)
        old = t.device(owner, holder=holder)
        twin = t.device(owner, twin_of=old)
        bare = t.device(t.profile("b"))
        assert t.traffic.owner_limit(old) == 50 * GB == t.traffic.owner_limit(twin)
        assert t.traffic.owner_limit(bare) == 0
        with pytest.raises(ApiError) as e:
            t.traffic.owner_limit(999)
        assert e.value.data.get("why") == TRAFFIC_NO_DEVICE
    finally:
        t.close()

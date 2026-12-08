"""Пределы устройства и профиля, такт пределов, добавка: причины через `blocks`, слова — событиями.

Цена ошибки: устройство, исчерпавшее предел, остаётся открытым (предел не действует) или закрывается
повторно со словами на каждом такте; администратор теряет VPN из-за своего же предела; предел устройства
выше предела профиля обходит предел профиля; поднятый предел не открывает доступ до конца месяца; добавка
выдаётся дважды за месяц или открывает уже закрытый профиль; правка предела устройства снимает закрытие
пределом профиля; администратор получает слово, которое выключил.
"""
from __future__ import annotations

import pytest

from awgbot.agent.traffic.model import BONUS_SETTING

from awgbot.proto.errors import ApiError
from awgbot.proto.eventq import To

from ._make import GB

EXCEEDED, WARNING, BONUS = "evt_traffic_quota_exceeded", "evt_traffic_quota_warning", "evt_traffic_bonus_granted"
OFF = {"limits.traffic_bonus_gb": 0}


def _ev(w, kind):
    """(вариант, номер устройства из поля-ссылки `{id, name}`, роли адресатов)."""
    return [(e.variant, (e.fields.get("device") or {}).get("id"), {t.role for t in e.to})
            for e in w.events("traffic").of(kind)]


def _why(e):
    return e.value.name, e.value.data.get("why")


# ── предел устройства ────────────────────────────────────────────────────────

def test_a_device_limit_is_written_and_read(w):
    p = w.user(700)
    d = w.dev(p)
    with w.as_(700):
        got = w.traffic.limit_device_put(d, 5 * GB)
    assert (got.limit, got.opened) == (5 * GB, False)
    assert w.traffic.of_device(d).limit == 5 * GB


def test_a_device_limit_above_the_profile_limit_is_refused_and_writes_nothing(w):
    w.admin()
    p = w.user(700)
    d = w.dev(p)
    with w.as_(1):
        w.traffic.limit_profile_put(p, 10 * GB, notify=False)
    with w.as_(700), pytest.raises(ApiError) as e:
        w.traffic.limit_device_put(d, 11 * GB)
    assert _why(e) == ("failed", "over_profile")
    assert e.value.data.get("limit") == 10 * GB, "отказ не называет предел профиля"
    assert w.traffic.of_device(d).limit == 0, "отказанный предел записан"


@pytest.mark.parametrize("limit", [10 * GB, GB, 0], ids=["equal", "below", "none"])
def test_a_device_limit_up_to_the_profile_limit_or_none_is_allowed(w, limit):
    w.admin()
    p = w.user(700)
    d = w.dev(p)
    with w.as_(1):
        w.traffic.limit_profile_put(p, 10 * GB, notify=False)
    with w.as_(700):
        assert w.traffic.limit_device_put(d, limit).limit == limit


def test_a_profile_without_a_limit_takes_any_device_limit(w):
    p = w.user(700)
    d = w.dev(p)
    with w.as_(700):
        assert w.traffic.limit_device_put(d, 1000 * GB).limit == 1000 * GB


def test_a_device_limit_of_a_missing_device_refuses(w):
    with pytest.raises(ApiError) as e:
        w.traffic.limit_device_put(999, GB)
    assert _why(e) == ("failed", "no_device")


def test_the_holder_reads_the_profile_limit_on_the_lent_device(w):
    w.admin()
    p = w.user(700)
    d = w.dev(p)
    with w.as_(1):
        w.traffic.limit_profile_put(p, 7 * GB, notify=False)
    w.hand(d, 700, 800)
    with w.as_(800):
        assert w.traffic.of_device(d).profile_limit == 7 * GB


# ── предел профиля ───────────────────────────────────────────────────────────

def test_the_profile_limit_of_the_admin_refuses(w):
    a = w.admin()
    with w.as_(1), pytest.raises(ApiError) as e:
        w.traffic.limit_profile_put(a, GB)
    assert _why(e) == ("failed", "admin_profile")


def test_the_profile_limit_of_a_missing_profile_refuses(w):
    w.admin()
    with w.as_(1), pytest.raises(ApiError) as e:
        w.traffic.limit_profile_put(999, GB)
    assert _why(e) == ("failed", "no_profile")


def test_a_changed_profile_limit_tells_the_owner_once(w):
    w.admin()
    p = w.user(700)
    with w.as_(1):
        w.traffic.limit_profile_put(p, 10 * GB)
        w.traffic.limit_profile_put(p, 10 * GB)               # то же значение — сказать нечего
    got = w.events("traffic").of("evt_traffic_limit_changed")
    assert [(e.fields["before"], e.fields["after"], e.to) for e in got] == \
        [(0, 10 * GB, (To("user", w.participant_of(p)),))], "о правке предела сказано не владельцу или не раз"
    assert w.traffic.month(p).limit == 10 * GB


def test_a_profile_limit_with_notify_off_is_silent(w):
    w.admin()
    p = w.user(700)
    with w.as_(1):
        w.traffic.limit_profile_put(p, 10 * GB, notify=False)
    assert w.events("traffic").of("evt_traffic_limit_changed") == []


# ── такт пределов ────────────────────────────────────────────────────────────

def test_an_exhausted_device_closes_once_and_is_told_once(w):
    p = w.user(700)
    d = w.dev(p)
    with w.as_(700):
        w.traffic.limit_device_put(d, GB)
    w.use(d, GB)                                          # ровно предел — исчерпан
    w.traffic.limits_tick()
    w.traffic.limits_tick()
    assert w.reasons(d) == ["traffic_device"], "исчерпанное устройство не закрыто"
    assert _ev(w, EXCEEDED) == [("device", d, {"user"})], "об исчерпании сказано не раз или не тому"


def test_a_device_below_its_limit_stays_open(w):
    p = w.user(700)
    d = w.dev(p)
    with w.as_(700):
        w.traffic.limit_device_put(d, GB)
    w.use(d, GB - 1)
    w.traffic.limits_tick()
    assert w.reasons(d) == [] and _ev(w, EXCEEDED) == []


def test_a_lent_device_tells_the_owner_and_the_holder_each_their_variant(w):
    p = w.user(700)
    d = w.dev(p)
    with w.as_(700):
        w.traffic.limit_device_put(d, GB)
    w.hand(d, 700, 800)
    w.use(d, 2 * GB)
    w.traffic.limits_tick()
    assert sorted(_ev(w, EXCEEDED), key=lambda x: x[0]) == [("device", d, {"holder"}), ("handed_device", d, {"user"})]


def test_the_admin_is_never_closed_by_traffic_only_told(w):
    a = w.admin()
    d = w.dev(a)
    with w.as_(1):
        w.traffic.limit_device_put(d, GB)
    w.use(d, 2 * GB)
    w.traffic.limits_tick()
    assert w.reasons(d) == [], "администратор закрыт пределом трафика"
    assert _ev(w, EXCEEDED) == [("admin_device", d, {"admin"})]


def test_a_gateway_slot_device_takes_no_part_in_the_limits(w):
    p = w.user(700)
    d = w.dev(p)
    with w.as_(700):
        w.traffic.limit_device_put(d, GB)
    w.devices.gateway_put(d, True)
    w.use(d, 5 * GB)
    w.traffic.limits_tick()
    assert w.reasons(d) == [] and _ev(w, EXCEEDED) == []


def test_the_warning_comes_once_at_the_threshold(make):
    w = make(settings={"limits.traffic_warn_percent": 50})
    p = w.user(700)
    d = w.dev(p)
    with w.as_(700):
        w.traffic.limit_device_put(d, 10 * GB)
    w.use(d, 5 * GB)
    w.traffic.limits_tick()
    w.traffic.limits_tick()
    got = w.events("traffic").of(WARNING)
    assert [(e.variant, e.fields["percent"]) for e in got] == [("device", 50)], "предупреждение не раз на пороге"
    assert w.reasons(d) == []


def test_a_quiet_tick_sets_the_reasons_without_words(w):
    w.tick("traffic.month_catchup")                       # как на старте: месяц счётчиков зафиксирован
    p = w.user(700)
    d = w.dev(p)
    with w.as_(700):
        w.traffic.limit_device_put(d, GB)
    w.use(d, 2 * GB)
    w.traffic.limits_tick(quiet=True)
    assert w.reasons(d) == ["traffic_device"]
    assert _ev(w, EXCEEDED) == []


def test_a_quiet_tick_does_not_judge_counters_of_an_unmarked_month(w):
    """Отметка месяца сброса не нынешний месяц — счётчики не этого месяца: судить по ним нечего."""
    p = w.user(700)
    d = w.dev(p)
    with w.as_(700):
        w.traffic.limit_device_put(d, GB)
    w.use(d, 2 * GB)
    w.traffic.limits_tick(quiet=True)
    assert w.reasons(d) == []


def test_after_a_quiet_tick_nothing_is_said_again(w):
    """`quiet` ставит отметку исчерпания вместе с причиной — следующие обычные такты молчат."""
    w.tick("traffic.month_catchup")
    p = w.user(700)
    d = w.dev(p)
    with w.as_(700):
        w.traffic.limit_device_put(d, GB)
    w.use(d, 2 * GB)
    w.traffic.limits_tick(quiet=True)
    w.traffic.limits_tick()
    w.traffic.limits_tick()
    assert w.reasons(d) == ["traffic_device"] and _ev(w, EXCEEDED) == []


# ── снятие причины устройства ────────────────────────────────────────────────

def test_a_raised_device_limit_opens_the_device(w):
    p = w.user(700)
    d = w.dev(p)
    with w.as_(700):
        w.traffic.limit_device_put(d, GB)
    w.use(d, GB)
    w.traffic.limits_tick()
    with w.as_(700):
        got = w.traffic.limit_device_put(d, 2 * GB)
    assert got.opened is True and w.reasons(d) == [], "поднятый предел не открыл устройство"


def test_a_device_limit_still_not_above_the_use_keeps_the_reason(w):
    p = w.user(700)
    d = w.dev(p)
    with w.as_(700):
        w.traffic.limit_device_put(d, GB)
    w.use(d, 2 * GB)
    w.traffic.limits_tick()
    with w.as_(700):
        got = w.traffic.limit_device_put(d, 2 * GB)
    assert got.opened is False and w.reasons(d) == ["traffic_device"]


def test_a_lifted_device_limit_opens_the_device(w):
    p = w.user(700)
    d = w.dev(p)
    with w.as_(700):
        w.traffic.limit_device_put(d, GB)
    w.use(d, GB)
    w.traffic.limits_tick()
    with w.as_(700):
        assert w.traffic.limit_device_put(d, 0).opened is True
    assert w.reasons(d) == []


def test_a_reset_device_limit_lets_the_exhaustion_notice_come_again(w):
    """Правка предела сбрасывает отметки сказанного об устройстве: новое исчерпание — новое слово."""
    p = w.user(700)
    d = w.dev(p)
    with w.as_(700):
        w.traffic.limit_device_put(d, GB)
    w.use(d, GB)
    w.traffic.limits_tick()
    with w.as_(700):
        w.traffic.limit_device_put(d, 2 * GB)
    w.use(d, GB)
    w.traffic.limits_tick()
    assert len(_ev(w, EXCEEDED)) == 2 and w.reasons(d) == ["traffic_device"]


def test_a_device_limit_never_lifts_the_profile_closure(make):
    w = make(settings=OFF)
    w.admin()
    p = w.user(700)
    d = w.dev(p)
    with w.as_(1):
        w.traffic.limit_profile_put(p, GB, notify=False)
    w.use(d, GB)
    w.traffic.limits_tick()
    assert "traffic_profile" in w.reasons(d)
    with w.as_(700):
        w.traffic.limit_device_put(d, 0)
    assert "traffic_profile" in w.reasons(d), "правка предела устройства открыла закрытое пределом профиля"


# ── предел профиля и добавка ─────────────────────────────────────────────────

def test_with_the_bonus_off_an_exhausted_profile_closes_at_once(make):
    w = make(settings=OFF)
    w.admin()
    p = w.user(700)
    a, b = w.dev(p, "A"), w.dev(p, "B")
    with w.as_(1):
        w.traffic.limit_profile_put(p, GB, notify=False)
    w.use(a, GB)
    w.traffic.limits_tick()
    assert w.profile_reasons(p) == ["traffic_profile"]
    assert w.reasons(a) == ["traffic_profile"] and w.reasons(b) == ["traffic_profile"], \
        "предел профиля закрыл не все его устройства"
    got = w.events("traffic").of(EXCEEDED)
    assert {e.variant for e in got} == {"profile_no_bonus"} and \
        To("user", w.participant_of(p)) in {t for e in got for t in e.to}
    assert w.events("traffic").of(BONUS) == []


def test_the_bonus_is_given_once_then_the_profile_closes(make):
    w = make(settings={"limits.traffic_bonus_gb": 5})
    w.admin()
    p = w.user(700)
    d = w.dev(p)
    with w.as_(1):
        w.traffic.limit_profile_put(p, 10 * GB, notify=False)
    w.use(d, 10 * GB)
    w.traffic.limits_tick()
    u = w.traffic.month(p)
    assert (u.bonus, u.bonus_granted) == (5 * GB, True), "добавка не выдана"
    assert w.profile_reasons(p) == [] and w.reasons(d) == [], "профиль закрыт, хотя добавка выдана"
    got = w.events("traffic").of(BONUS)
    assert {t.role for e in got for t in e.to} == {"user", "admin"}
    assert {(e.fields["amount"], e.fields["limit"]) for e in got} == {(5 * GB, 10 * GB)}
    w.use(d, 5 * GB)                                      # исчерпана и добавка
    w.traffic.limits_tick()
    w.traffic.limits_tick()
    assert w.reasons(d) == ["traffic_profile"]
    assert w.traffic.month(p).bonus == 5 * GB, "добавка выдана второй раз"
    assert len(w.events("traffic").of(BONUS)) == len(got), "о добавке сказано второй раз"
    assert {e.variant for e in w.events("traffic").of(EXCEEDED)} == {"profile"}


def test_a_bonus_turned_on_later_does_not_open_a_closed_profile(make):
    w = make(settings=OFF)
    w.admin()
    p = w.user(700)
    d = w.dev(p)
    with w.as_(1):
        w.traffic.limit_profile_put(p, GB, notify=False)
    w.use(d, GB)
    w.traffic.limits_tick()
    w.conf("traffic").change("limits.traffic_bonus_gb", 5)
    w.traffic.limits_tick()
    assert w.reasons(d) == ["traffic_profile"] and w.traffic.month(p).bonus == 0


@pytest.mark.parametrize("key, kind", [("notifications.client_events.bonus", BONUS),
                                       ("notifications.client_events.over_limit", EXCEEDED)])
def test_the_admin_is_not_told_what_he_switched_off(make, key, kind):
    w = make(settings={key: False, "limits.traffic_bonus_gb": 5 if kind == BONUS else 0})
    w.admin()
    p = w.user(700)
    d = w.dev(p)
    with w.as_(1):
        w.traffic.limit_profile_put(p, GB, notify=False)
    w.use(d, GB)
    w.traffic.limits_tick()
    got = w.events("traffic").of(kind)
    assert got, "владельцу не сказано"
    assert "admin" not in {t.role for e in got for t in e.to}, "администратору сказано вопреки настройке"


def test_a_raised_profile_limit_opens_the_profile_and_its_devices_not_a_device_reason(make):
    w = make(settings=OFF)
    w.admin()
    p = w.user(700)
    a, b = w.dev(p, "A"), w.dev(p, "B")
    with w.as_(700):
        w.traffic.limit_device_put(b, GB)
    with w.as_(1):
        w.traffic.limit_profile_put(p, 2 * GB, notify=False)
    w.use(a, GB)
    w.use(b, GB)
    w.traffic.limits_tick()
    assert set(w.reasons(b)) == {"traffic_device", "traffic_profile"}
    with w.as_(1):
        got = w.traffic.limit_profile_put(p, 10 * GB, notify=False)
    assert got.opened is True
    assert w.profile_reasons(p) == [] and w.reasons(a) == []
    assert w.reasons(b) == ["traffic_device"], "предел профиля снял собственную причину устройства"


def test_a_profile_limit_still_not_above_the_use_keeps_it_closed(make):
    w = make(settings=OFF)
    w.admin()
    p = w.user(700)
    d = w.dev(p)
    with w.as_(1):
        w.traffic.limit_profile_put(p, GB, notify=False)
    w.use(d, 3 * GB)
    w.traffic.limits_tick()
    with w.as_(1):
        assert w.traffic.limit_profile_put(p, 2 * GB, notify=False).opened is False
    assert w.reasons(d) == ["traffic_profile"]


def test_a_new_device_of_a_closed_profile_is_closed_too(make):
    """Причина профиля по трафику — на профиле: новое устройство получает её от `blocks` при рождении."""
    w = make(settings=OFF)
    w.admin()
    p = w.user(700)
    d = w.dev(p)
    with w.as_(1):
        w.traffic.limit_profile_put(p, GB, notify=False)
    w.use(d, GB)
    w.traffic.limits_tick()
    assert w.reasons(w.dev(p, "New")) == ["traffic_profile"]


def test_gateway_slot_devices_are_not_part_of_the_profile_use(make):
    w = make(settings=OFF)
    w.admin()
    p = w.user(700)
    gw, d = w.dev(p, "Gw"), w.dev(p, "D")
    w.devices.gateway_put(gw, True)
    with w.as_(1):
        w.traffic.limit_profile_put(p, GB, notify=False)
    w.use(gw, 5 * GB)
    w.use(d, 1)
    w.traffic.limits_tick()
    assert w.profile_reasons(p) == [], "расход устройства в слоте шлюза засчитан профилю"
    assert w.traffic.month(p).month.rx == 1


# ── добавка: разбор ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("text, stored", [("50", 50), ("10%", "10%"), ("10% 50", "10% 50"), ("0", 0),
                                          (" 10%  50 ", "10% 50")])
def test_the_bonus_word_is_checked_into_the_value_of_the_file(w, text, stored):
    assert w.layers["traffic"].built.setting_checks[BONUS_SETTING.key](text) == stored


@pytest.mark.parametrize("stored, kind, gb, pct, cap", [(50, "gb", 50, 0, 0), ("10%", "pct", 0, 10, 0),
                                                        ("10% 50", "pct_cap", 0, 10, 50), (0, "off", 0, 0, 0)])
def test_the_bonus_value_of_the_file_reads_back(make, stored, kind, gb, pct, cap):
    b = make(settings={BONUS_SETTING.key: stored}).traffic.bonus()
    assert (b.kind, b.gb, b.pct, b.cap) == (kind, gb, pct, cap)


@pytest.mark.parametrize("text", ["", "abc", "-5", "150%", "10 %% 5"])
def test_a_garbage_bonus_word_is_refused_on_write(w, text):
    with pytest.raises(ApiError) as e:
        w.layers["traffic"].built.setting_checks[BONUS_SETTING.key](text)
    assert _why(e) == ("failed", "bonus")


def test_the_bonus_reads_from_the_settings_and_a_spoiled_one_as_the_default(make):
    assert make(settings={"limits.traffic_bonus_gb": "10% 50"}).traffic.bonus().kind == "pct_cap"


def test_a_spoiled_bonus_setting_reads_as_the_default(make):
    b = make(settings={"limits.traffic_bonus_gb": "DUMMY-garbage"}).traffic.bonus()
    assert (b.kind, b.gb) == ("gb", 100), "испорченная запись добавки читается не умолчанием"

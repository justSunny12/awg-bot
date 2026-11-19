"""Лишние двойники одного устройства (`dedup_twins`) — след гонки включения: остаётся один двойник, лишний без
рукопожатия снимается; ответ — сколько убрано.

Какой двойник остаётся — правило выпуска 4.2.0: с самым свежим рукопожатием, при равенстве — старший (меньший
номер). Записи с двумя двойниками настоящая схема `devices` не допускает, поэтому `devices` глазами модуля здесь
подменён (`TwinsSeen`): модуль видит такие записи и снимает лишнего портом `twin_drop`.

Цена ошибки: у человека два конфига одного устройства, и после финала переезда остаётся не тот, которым он
пользуется (снят двойник с рукопожатием, а пустой оставлен) — телефон теряет VPN; лишний двойник не снимается
никогда, и его адрес занят навсегда; без лишних модуль что-то снимает.
"""
from __future__ import annotations

import dataclasses

from ._make import TwinsSeen, over_devices


def _records(w, *names):
    """Исходная запись и два «двойника» — настоящие записи стенда, двойниками помеченные для глаз модуля."""
    profile = w.user(700)
    ids = [w.dev(profile, n, live=False) for n in names]
    with w.admin_as():
        by_id = {int(d.id): d for d in w.devices.all()}
    origin, *twins = (by_id[int(i)] for i in ids)
    return origin, [dataclasses.replace(t, twin_of=origin.id) for t in twins]


def _dedup(w, devices):
    api = over_devices(w, devices)
    with w.admin_as():
        return api.dedup_twins()


def test_two_silent_twins_leave_the_elder_and_answer_one(w):
    origin, twins = _records(w, "Phone", "Phone-a", "Phone-b")
    seen = TwinsSeen(w.devices, [origin, *twins])
    got = _dedup(w, seen)
    assert got == 1, f"убран не один лишний двойник — ответ {got}"
    elder, younger = sorted(twins, key=lambda t: int(t.id))
    assert seen.dropped == [int(younger.id)], "при равенстве остался не старший двойник"


def test_the_twin_with_a_handshake_stays_even_if_younger(w):
    origin, twins = _records(w, "Phone", "Phone-a", "Phone-b")
    elder, younger = sorted(twins, key=lambda t: int(t.id))
    w.traffic.online(younger.id)
    seen = TwinsSeen(w.devices, [origin, *twins])
    got = _dedup(w, seen)
    assert got == 1
    assert seen.dropped == [int(elder.id)], "снят двойник, на котором сидит человек, а пустой оставлен"


def test_a_single_twin_per_device_is_nothing_to_dedup(w):
    origin, twins = _records(w, "Phone", "Phone-a")
    seen = TwinsSeen(w.devices, [origin, *twins])
    assert _dedup(w, seen) == 0
    assert seen.dropped == [], "двойник без пары лишних снят"


def test_without_any_twins_the_answer_is_zero(w):
    profile = w.user(700)
    w.dev(profile, "Phone")
    with w.admin_as():
        assert w.migration.dedup_twins() == 0

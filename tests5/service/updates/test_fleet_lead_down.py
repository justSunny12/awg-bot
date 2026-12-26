"""Сервер ведёт шлюзы и вниз: участник на связи новее версии шлюзов в выпуске набора (сервер вернулся откатом по
снимку) получает `upd_revert{to: выпуск набора}` — по одному, раньше фиксации чужого удержания, номером записи с
удержанием; итог — ответ `reverted` или приветствие версией цели, что раньше, одним словом «последовал вниз»; не
вернулся — слово администратору без самоповтора («🔁 Повторить» у шлюза — снова); «занят своей командой» — не итог,
повтор по сроку; ответ с чужим номером запись не меняет.

Цена ошибки: шлюз остаётся новее сервера навсегда (сервер «только вверх»); фиксация чужого удержания снимает у шлюза
источник возврата; два возврата разом; «вернулся» сказано дважды или ни разу; отказ повторяется на каждом
приветствии; администратор не узнаёт, что шлюз не вернулся, или занятый шлюз записан «не вернулся».
"""
from __future__ import annotations

from datetime import timedelta

from awgbot.agent.updates._fleet.outcome import RETRY_MAX
from awgbot.agent.updates._fleet.state import gw
from awgbot.agent.updates.store import Store
from tests5.kit import T0

from ._make import NEWER, OLDER, VERSION, Gw, moment, rider, upd_ack

JOB = "updates.fleet"
FOLLOWED = "evt_gateway_followed"
NOT_BACK = "evt_gateway_revert_failed"
LONG_AGO = T0 - timedelta(hours=1)


def _fleet(make, *gws: Gw, active: int | None = None):
    """Сервер на VERSION (выпуск набора), шлюзы — как названы; список выпусков проверен."""
    u = make(*gws, active=active)
    for v in (OLDER, VERSION, NEWER):
        u.p.gh.add(v)
    u.api.check()
    return u


def _rec(u, slot: int) -> dict:
    return gw(u.api._c, slot)


def _reverts(u) -> list:
    return u.p.fleet.words("upd_revert")


def _variants(u, kind: str) -> list[str]:
    return [e.variant for e in u.st.events.of(kind)]


def _led(make, **kw):
    u = _fleet(make, Gw(1, version=NEWER, since=LONG_AGO), **kw)
    u.st.tick(JOB)
    [(slot, body)] = _reverts(u)
    assert slot == 1
    return u, body


def test_a_gateway_newer_than_the_release_is_led_down_to_it(make):
    u, body = _led(make)
    assert body["to"] == "v" + VERSION, "возврат не на версию шлюзов в выпуске набора"
    st = _rec(u, 1)
    assert (st["state"], st["why"], st["run"], st["target"], st["prev"]) == \
        ("reverting", "back", "", "v" + VERSION, "v" + NEWER)
    assert st["id"] == body["id"] and st["pending"] == "", "сданное слово всё ещё ждёт сдачи"
    for _ in range(3):
        u.st.tick(JOB)
    assert len(_reverts(u)) == 1, "сданный возврат послан снова, не дождавшись ответа"


def test_a_gateway_on_the_release_or_offline_is_not_led_down(make):
    u = _fleet(make, Gw(1, version=VERSION), Gw(2, version=NEWER, online=False))
    u.st.tick(JOB)
    assert _reverts(u) == [], "возврат шлюзу на выпуске набора или не на связи"
    u.p.fleet.gws[2].online = True
    rider(u.st).opened(2, NEWER)
    u.st.tick(JOB)
    assert [s for s, _ in _reverts(u)] == [2], "вышедший на связь новее выпуска шлюз не возвращён"


def test_only_one_gateway_is_led_down_at_a_time(make):
    u = _fleet(make, Gw(1, version=NEWER, since=LONG_AGO), Gw(2, version=NEWER, since=LONG_AGO), active=1)
    u.st.tick(JOB)
    [(first, body)] = _reverts(u)
    assert first == 2, "резервный шлюз не первым"
    u.st.tick(JOB)
    assert len(_reverts(u)) == 1, "второй возврат начат, пока первый в пути"
    upd_ack(u.st, 2, body, "reverted", version=VERSION)
    u.p.fleet.gws[2].version = VERSION
    u.st.tick(JOB)
    assert [s for s, _ in _reverts(u)] == [2, 1]


def test_a_held_record_of_a_gone_run_is_reverted_with_its_number_not_committed(make):
    """Возвращённая база несёт удержание хода, которого больше нет: фиксация сняла бы у шлюза источник возврата."""
    u = make(Gw(1, version=NEWER, since=LONG_AGO))
    for v in (OLDER, VERSION, NEWER):
        u.p.gh.add(v)
    Store(u.st.kernel).gw_put(1, {"id": "h1", "run": "r0", "why": "fleet", "target": "v" + NEWER,
                                  "prev": "v" + VERSION, "state": "done", "hold": True, "at": moment()})
    u.api.check()
    u.st.tick(JOB)
    assert u.p.fleet.words("upd_commit") == [], "чужое удержание зафиксировано раньше возврата"
    assert _reverts(u) == [(1, {"id": "h1", "to": "v" + VERSION})]


def test_the_answer_reverted_says_followed_down_once(make):
    u, body = _led(make)
    upd_ack(u.st, 1, body, "reverted", version=VERSION)
    u.p.fleet.gws[1].version = VERSION
    assert _variants(u, FOLLOWED) == ["down"]
    assert u.st.events.of(FOLLOWED)[0].fields["version"] == VERSION
    upd_ack(u.st, 1, body, "reverted", version=VERSION)
    rider(u.st).opened(1, VERSION)
    u.st.tick(JOB)
    assert _variants(u, FOLLOWED) == ["down"], "«последовал вниз» сказано второй раз"
    assert _rec(u, 1)["state"] == "reverted"


def test_the_hello_with_the_target_version_settles_before_the_answer(make):
    u, body = _led(make)
    u.p.fleet.gws[1].version = VERSION
    rider(u.st).opened(1, VERSION)
    assert _variants(u, FOLLOWED) == ["down"], "приветствие версией цели не сочтено возвратом"
    assert _rec(u, 1)["state"] == "reverted"
    upd_ack(u.st, 1, body, "reverted", version=VERSION)
    assert _variants(u, FOLLOWED) == ["down"], "ответ после приветствия сказал «вернулся» второй раз"


def test_an_answer_with_a_stranger_number_changes_nothing(make):
    u, _body = _led(make)
    before = dict(_rec(u, 1))
    upd_ack(u.st, 1, {"id": "ffffffff"}, "revert_failed", version=NEWER, why={"c": "revert"})
    upd_ack(u.st, 1, {"id": "ffffffff"}, "reverted", version=VERSION)
    assert _rec(u, 1) == before, "ответ с чужим номером изменил запись слота"
    assert u.st.events.of(NOT_BACK) == [] and u.st.events.of(FOLLOWED) == []


def test_not_back_is_told_once_without_a_retry_of_its_own(make):
    u, body = _led(make)
    upd_ack(u.st, 1, body, "revert_failed", version=NEWER, why={"c": "revert"})
    told = u.st.events.of(NOT_BACK)
    assert [e.variant for e in told] == ["back"]
    f = told[0].fields
    assert (f["version"], f["prev"], f["reason"], f["code"]) == (NEWER, VERSION, "gateway", "revert")
    for _ in range(3):
        rider(u.st).opened(1, NEWER)
        u.st.clock.shift(hours=7)
        u.st.tick(JOB)
    assert len(_reverts(u)) == 1, "возврат повторён сам после «не вернулся»"
    assert len(u.st.events.of(NOT_BACK)) == 1


def test_a_gateway_revert_failure_following_the_server_carries_reason_data(make):
    u, body = _led(make)
    upd_ack(u.st, 1, body, "revert_failed", version=NEWER, why={"c": "older", "k": "v5.0.0", "n": 3})
    (said,) = u.st.events.of(NOT_BACK)
    assert (said.variant, said.fields["key"]) == ("back", "v5.0.0")
    assert "generation" not in said.fields, "число причины — поколение только при коде generation"


def test_the_gateway_retry_sends_the_revert_again(make):
    u, body = _led(make)
    upd_ack(u.st, 1, body, "revert_failed", version=NEWER, why={"c": "revert"})
    u.api.fleet_gw_retry(1)
    u.st.tick(JOB)
    assert len(_reverts(u)) == 2, "«🔁 Повторить» у шлюза не вернуло возврат"
    assert _reverts(u)[-1][1]["id"] != body["id"]


def test_a_silent_gateway_is_not_back_by_the_term(make):
    u, _body = _led(make)
    u.st.clock.shift(minutes=31)
    u.st.tick(JOB)
    told = u.st.events.of(NOT_BACK)
    assert [e.variant for e in told] == ["back"] and told[0].fields["reason"] == "gw_revert_no_answer"


def test_busy_with_its_own_command_is_no_outcome_and_retries_by_the_term(make):
    u, body = _led(make)
    upd_ack(u.st, 1, body, "revert_failed", version=NEWER, why={"c": "busy", "k": "v" + NEWER})
    assert u.st.events.of(NOT_BACK) == [], "«занят» сказан как «не вернулся»"
    assert _rec(u, 1)["state"] != "revert_failed"
    u.st.tick(JOB)
    assert len(_reverts(u)) == 1, "занятому шлюзу возврат повторён сразу"
    u.st.clock.shift(minutes=43)
    u.st.tick(JOB)
    assert len(_reverts(u)) == 2, "по сроку догона возврат не повторён"


def test_a_second_busy_on_the_same_word_is_not_counted(make):
    """Шлюз отвечает «занят» и на слово, и на его повтор приветствием: попытка одна, срок повтора — первый."""
    u, body = _led(make)
    busy = {"c": "busy", "k": "v" + NEWER}
    upd_ack(u.st, 1, body, "revert_failed", version=NEWER, why=busy)
    before = _rec(u, 1)
    upd_ack(u.st, 1, body, "revert_failed", version=NEWER, why=busy)
    after = _rec(u, 1)
    assert (after["tries"], after["next_at"], after["state"]) == (1, before["next_at"], "")


def test_busy_again_and_again_is_told_after_the_last_retry(make):
    """«Занят» на каждый повтор: три повтора по срокам молча, четвёртый отказ — одно слово с этой причиной; «🔁
    Повторить» у шлюза — возврат новым номером."""
    u, _body = _led(make)
    for n in range(1, RETRY_MAX + 2):
        assert len(_reverts(u)) == n and u.st.events.of(NOT_BACK) == [], f"повтор {n} не ушёл или уже сказан итог"
        upd_ack(u.st, 1, _reverts(u)[-1][1], "revert_failed", version=NEWER, why={"c": "busy"})
        u.st.clock.shift(hours=9)                         # дольше любого из сроков с разбросом
        u.st.tick(JOB)
    [told] = u.st.events.of(NOT_BACK)
    assert (told.variant, told.fields["reason"], told.fields["code"]) == ("back", "gateway", "busy")
    assert _rec(u, 1)["state"] == "revert_failed" and len(_reverts(u)) == RETRY_MAX + 1
    u.api.fleet_gw_retry(1)
    u.st.tick(JOB)
    ids = [b["id"] for _s, b in _reverts(u)]
    assert len(set(ids)) == RETRY_MAX + 2, "повтор возврата не новым номером"


def test_the_common_retry_sends_the_revert_again_too(make):
    """«🔁 Повторить» экрана «⬆️ Обновления» — общий: шлюз, не вернувшийся за сервером, он тоже берёт, иначе «попробую ещё
    раз» было бы неправдой."""
    u, body = _led(make)
    upd_ack(u.st, 1, body, "revert_failed", version=NEWER, why={"c": "revert"})
    assert u.api.fleet_retry() is None
    u.st.tick(JOB)
    assert len(_reverts(u)) == 2

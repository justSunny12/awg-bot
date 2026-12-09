"""Перевыставление обвязки (`reassert`) и самолечение после такта (`heal`): замок применения без ожидания, юнит в
`activating` не трогается, общая отметка «не чаще раза в 10 минут», исходы — значением с кодами.

Цена ошибки: рестарт юнита посреди применения документа — обвязка перезаписана полуприменённым окружением; рестарт
поверх уже стартующего юнита — двойной прогон с apt и таблицей посередине; лечение без отметки — юнит
перезапускается каждую минуту и рвёт РФ-доступ; маскарад к роутеру, вылеченный по снимку начала такта, — второй
прогон после того, как обновление уже всё поправило; таймаут юнита, принятый за отказ, — откат поверх живого прогона.
"""
from __future__ import annotations

import pytest

from awgbot.agent.gw.host.model import ACTIVATING, APPLYING, Stale
from awgbot.core.fw.model import GwTable
from awgbot.core.route.model import DefaultRoute, GwPolicy
from tests5.kit import refused

from ._make import UNIT, Scene, during, env_put, host_stand, make_probe, ran, refusal

TG = ("198.51.100.200/30",)        # пропавший диапазон — заглушка из документационных блоков


def _busy(e, why):
    assert (e.name, e.data.get("why")) == ("busy", why), (e.name, e.data)


# ── reassert ─────────────────────────────────────────────────────────────────
def test_a_reassert_restarts_the_unit_after_looking_at_it(tmp_path):
    st, scene = host_stand(tmp_path)
    got = st.api.reassert("repair")
    assert got.state == "done"
    ops = scene.ops()
    assert ops.count("link.gw_reassert") == 1
    assert {"name": UNIT} in scene.calls("unit.state")
    assert ops.index("unit.state") < ops.index("link.gw_reassert"), "юнит перезапущен, не посмотрев на него"


def test_an_activating_unit_is_not_restarted(tmp_path):
    st, scene = host_stand(tmp_path, Scene(unit="activating"))
    _busy(refused(st.api.reassert, "repair"), ACTIVATING)
    assert "link.gw_reassert" not in scene.ops()


def test_a_reassert_during_an_apply_is_refused_at_once_and_touches_nothing(tmp_path):
    """Замок применения без ожидания: второй вызов не ждёт конца применения документа (до 8 минут)."""
    st, scene = host_stand(tmp_path)
    box = during(scene, "link.gw_env_put", lambda: st.api.reassert("repair"))
    st.api.apply(env_put(ADMIN_IPS="198.51.100.70"), None)
    assert box.get("done") is True, "перевыставление ждало замка применения"
    _busy(box["error"], APPLYING)
    assert scene.ops().count("link.gw_reassert") == 1, "перевыставлений больше, чем у самого применения"


def test_the_throttled_reassert_waits_ten_minutes_after_any_reassert(tmp_path):
    st, scene = host_stand(tmp_path)
    assert st.api.reassert("repair").state == "done"
    assert st.api.reassert("tg_ranges", throttled=True).state == "throttled"
    assert scene.ops().count("link.gw_reassert") == 1, "рано, а юнит перезапущен"
    st.clock.shift(seconds=599)
    assert st.api.reassert("tg_ranges", throttled=True).state == "throttled"
    st.clock.shift(seconds=2)
    assert st.api.reassert("tg_ranges", throttled=True).state == "done"
    assert scene.ops().count("link.gw_reassert") == 2


def test_an_unthrottled_reassert_ignores_the_gap(tmp_path):
    """«🚑 Восстановить» — по слову человека, не по поводу такта: отметка его не держит."""
    st, scene = host_stand(tmp_path)
    st.api.reassert("repair")
    assert st.api.reassert("repair").state == "done"
    assert scene.ops().count("link.gw_reassert") == 2


def test_a_unit_still_running_after_the_call_is_timeout_not_failure(tmp_path):
    scene = Scene()
    scene.reasserts.append(refusal("link.gw_reassert", "timeout", "unit"))
    st, _ = host_stand(tmp_path, scene)
    assert st.api.reassert("repair").state == "timeout"


def test_a_refused_plumbing_names_its_reason_code_and_system_text(tmp_path):
    scene = Scene()
    scene.reasserts.append(ran("refused", why="nft_rejected", text="DUMMY nft"))
    st, _ = host_stand(tmp_path, scene)
    got = st.api.reassert("repair")
    assert (got.state, got.why, got.detail) == ("failed", "nft_rejected", "DUMMY nft")


# ── heal ─────────────────────────────────────────────────────────────────────
def test_nothing_stale_heals_nothing(tmp_path):
    st, scene = host_stand(tmp_path)
    st.api.observed(make_probe(st.clock))
    got = st.api.heal(Stale())
    assert (got.policy, got.reasserted) == ((), ())
    assert scene.writes() == []


def test_a_missing_uplink_rule_is_put_at_once_without_a_reassert(tmp_path):
    scene = Scene(policy=GwPolicy(rule=False, route=True))
    st, _ = host_stand(tmp_path, scene)
    st.api.observed(make_probe(st.clock, rule=False))
    got = st.api.heal(Stale())
    assert got.policy == ("rule",) and got.reasserted == ()
    assert "route.gw_policy_put" in scene.ops() and "link.gw_reassert" not in scene.ops()


def test_missing_telegram_ranges_reassert_once_per_ten_minutes(tmp_path):
    st, scene = host_stand(tmp_path)
    st.api.observed(make_probe(st.clock))
    assert st.api.heal(Stale(tg_missing=TG)).reasserted == ("tg_ranges",)
    assert st.api.heal(Stale(tg_missing=TG)).reasserted == ()
    assert scene.ops().count("link.gw_reassert") == 1, "второе перевыставление раньше 10 минут"
    st.clock.shift(seconds=601)
    assert st.api.heal(Stale(tg_missing=TG)).reasserted == ("tg_ranges",)


def test_several_reasons_make_one_reassert(tmp_path):
    st, scene = host_stand(tmp_path)
    got = st.api.heal(Stale(tg_missing=TG, client_masq=True))
    assert set(got.reasserted) == {"tg_ranges", "client_masq"}
    assert scene.ops().count("link.gw_reassert") == 1


def test_a_manual_reassert_holds_the_heal_for_ten_minutes(tmp_path):
    st, scene = host_stand(tmp_path)
    st.api.reassert("repair")
    assert st.api.heal(Stale(client_masq=True)).reasserted == ()
    assert scene.ops().count("link.gw_reassert") == 1


MOVED = DefaultRoute(present=True, dev="end0", via="192.0.2.254")      # type: ignore[arg-type]


def _router_scene(fresh: GwTable | None) -> Scene:
    scene = Scene(route=MOVED)
    if fresh is not None:
        scene.tables = [fresh]
    return scene


def test_a_router_masquerade_still_diverged_on_fresh_state_is_reasserted(tmp_path):
    st, scene = host_stand(tmp_path, _router_scene(None))
    assert st.api.heal(Stale(router_masq=True)).reasserted == ("router_masq",)
    ops = scene.ops()
    assert "fw.gw_table" in ops and ops.index("fw.gw_table") < ops.index("link.gw_reassert"), \
        "маскарад к роутеру лечится без перепроверки на свежем состоянии"


@pytest.mark.parametrize("case", ["fixed", "unread", "activating"])
def test_a_router_masquerade_fixed_meanwhile_or_unknown_is_not_reasserted(tmp_path, case):
    """Флаг ставился по снимку начала такта: к лечению обвязку уже перевыставил прогон после обновления (или
    перевыставляет) — второго прогона нет; свежий снимок не прочитался — тоже нет."""
    from dataclasses import replace
    base = Scene().table
    scene = _router_scene(replace(base, router_masq=("192.0.2.254",)) if case == "fixed" else None)
    if case == "unread":
        scene.fail("fw.gw_table", times=5)
    if case == "activating":
        scene.unit = "activating"
    st, _ = host_stand(tmp_path, scene)
    assert st.api.heal(Stale(router_masq=True)).reasserted == ()
    assert "link.gw_reassert" not in scene.ops()


def test_a_unit_still_running_by_the_script_outcome_is_timeout_not_failure(tmp_path):
    """Исполнитель снял прогон по сроку (`Ran.end = timeout`) — тоже «юнит ещё работает», а не отказ."""
    scene = Scene()
    scene.reasserts.append(ran("timeout", text="DUMMY"))
    st, _ = host_stand(tmp_path, scene)
    assert st.api.reassert("repair").state == "timeout"


def test_an_unknown_uplink_policy_is_not_healed(tmp_path):
    """Политика не прочиталась — «не узнать», а не «пропала»: перевыставлять нечего."""
    st, scene = host_stand(tmp_path)
    st.api.observed(make_probe(st.clock, rule=None, route=None))
    assert st.api.heal(Stale()).policy == ()
    assert "route.gw_policy_put" not in scene.ops()


def test_a_router_masquerade_is_closed_by_the_run_of_the_same_heal(tmp_path):
    """Прогон по диапазонам Telegram заново берёт и адрес роутера: второго прогона и перепроверки нет."""
    st, scene = host_stand(tmp_path, _router_scene(None))
    got = st.api.heal(Stale(tg_missing=TG, router_masq=True))
    assert got.reasserted == ("tg_ranges", "router_masq")
    assert scene.ops().count("link.gw_reassert") == 1 and "fw.gw_table" not in scene.ops()

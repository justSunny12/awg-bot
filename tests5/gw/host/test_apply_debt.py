"""Долг перевыставления на выходах транзакции env + link, где линк не тронут: вызов линка не дошёл до службы хоста,
служба хоста не запустила скрипт линка, строки юнита отвергнуты до записи; долг в памяти поверх базы.

Цена ошибки: долг, снятый при невернувшихся строках или снятый чужой (прежний) долг, — повтор документа отвечает
«без изменений» при обвязке, стоящей по прежним строкам; долг, оставленный при нетронутом хосте, — лишний прогон
обвязки тактом на каждый повтор документа с негодной таблицей (на свежем VPN-транзите это apt); чтение базы каждым
тактом — лишний запрос к базе каждые несколько минут при единственном её писателе.
"""
from __future__ import annotations

from typing import Any

import pytest

from awgbot.agent.gw.host.model import REASSERT_GAP_S, Stale
from awgbot.agent.gw.host.store import Store

from ._make import ADMIN, LINK_KA, LINK_TEXT, Scene, env_put, host_stand, link_conf, refusal

NEW_ADMIN = "198.51.100.70"
OTHER_ADMIN = "198.51.100.71"


def _owed(st: Any, scene: Scene) -> bool:
    """Долг виден тактом: окно открыто — `heal` перевыставляет поводом `repair`."""
    scene.clock.shift(seconds=REASSERT_GAP_S)
    return "repair" in st.api.heal(Stale()).reasserted


def _unit_not_back(scene: Scene) -> None:
    """Строки юнита в откате не возвращаются: служба хоста отказывает по существу."""
    scene.on("link.gw_link_apply", lambda **_: scene.fail("link.gw_env_put", refusal("link.gw_env_put")))


def _earlier_debt(tmp_path: Any) -> tuple[Any, Scene]:
    """Долг прежней транзакции: служба хоста сняла перезапуск по сроку, юнит запускается дольше всех сроков."""
    scene = Scene()
    scene.reasserts.append(refusal("link.gw_reassert", "timeout", "unit", ""))
    scene.on("link.gw_reassert", lambda **_: setattr(scene, "unit", "activating"))
    st, _ = host_stand(tmp_path, scene)
    assert st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), None).why == "still_applying"
    scene.unit = "active"
    return st, scene


# ── вызов линка не дошёл до службы хоста ─────────────────────────────────────
def test_a_link_call_that_did_not_reach_with_the_unit_back_leaves_no_debt(tmp_path):
    scene = Scene()
    scene.link_runs.append(refusal("link.gw_link_apply", "unavailable", "connect", ""))
    st, _ = host_stand(tmp_path, scene)
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_KA))
    assert (got.state, got.why, got.back) == ("retry", "busy", ""), got
    assert not _owed(st, scene)


def test_a_link_call_that_did_not_reach_with_the_unit_not_back_keeps_the_debt(tmp_path):
    scene = Scene()
    scene.link_runs.append(refusal("link.gw_link_apply", "unavailable", "connect", ""))
    _unit_not_back(scene)
    st, _ = host_stand(tmp_path, scene)
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_KA))
    assert (got.state, got.why, got.back) == ("retry", "busy", "unit_restore"), got
    assert _owed(st, scene)


def test_a_link_call_that_did_not_reach_keeps_an_earlier_debt(tmp_path):
    st, scene = _earlier_debt(tmp_path)
    scene.link_runs.append(refusal("link.gw_link_apply", "unavailable", "connect", ""))
    got = st.api.apply(env_put(ADMIN_IPS=OTHER_ADMIN), link_conf(LINK_KA))
    assert (got.state, got.why, got.back) == ("retry", "busy", ""), got
    assert _owed(st, scene), "выход «ничего не тронуто» снял чужой долг"


# ── служба хоста не запустила скрипт линка ───────────────────────────────────
def test_a_link_that_never_ran_leaves_no_debt(tmp_path):
    scene = Scene()
    scene.link_runs.append(refusal("link.gw_link_apply", "failed", "spawn", ""))
    st, _ = host_stand(tmp_path, scene)
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_KA))
    assert (got.state, got.why, got.back) == ("failed", "link_not_run", ""), got
    assert not _owed(st, scene)


def test_a_link_only_change_that_never_ran_touches_nothing(tmp_path):
    scene = Scene()
    scene.link_runs.append(refusal("link.gw_link_apply", "invalid", "whitelist", ""))
    st, _ = host_stand(tmp_path, scene)
    got = st.api.apply(env_put(ADMIN_IPS=ADMIN), link_conf(LINK_KA))
    assert (got.state, got.why, got.back, got.changed) == ("failed", "link_not_run", "", ("link",)), got
    assert scene.writes() == ["link.gw_link_apply"] and scene.link_text == LINK_TEXT
    assert not _owed(st, scene)


def test_a_link_that_never_ran_with_the_unit_not_back_names_it_and_keeps_the_debt(tmp_path):
    scene = Scene()
    scene.link_runs.append(refusal("link.gw_link_apply", "failed", "spawn", ""))
    _unit_not_back(scene)
    st, _ = host_stand(tmp_path, scene)
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_KA))
    assert (got.state, got.why, got.back) == ("failed", "link_not_run", "unit_restore"), got
    assert "link.gw_reassert" not in scene.writes()
    assert _owed(st, scene)


# ── строки юнита отвергнуты ──────────────────────────────────────────────────
@pytest.mark.parametrize("code, why", [("invalid", "shape"), ("denied", "class"), ("limit", "text"),
                                       ("failed", "read")])
def test_unit_lines_refused_before_the_write_leave_no_debt(tmp_path, code, why):
    scene = Scene()
    scene.fail("link.gw_env_put", refusal("link.gw_env_put", code, why, ""))
    st, _ = host_stand(tmp_path, scene)
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), None)
    assert (got.state, got.why) == ("failed", "unit_write"), got
    assert not _owed(st, scene), "долг при нетронутом юните"


def test_unit_lines_whose_call_did_not_go_leave_no_debt(tmp_path):
    scene = Scene()
    scene.fail("link.gw_env_put", ValueError("DUMMY"))
    st, _ = host_stand(tmp_path, scene)
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), None)
    assert (got.state, got.why) == ("failed", "unit_write"), got
    assert scene.env.admin_ips == (ADMIN,)
    assert not _owed(st, scene), "долг при нетронутом юните"


@pytest.mark.parametrize("why", ["write", "reload"])
def test_unit_lines_that_may_have_landed_keep_the_debt(tmp_path, why):
    scene = Scene()
    scene.fail("link.gw_env_put", refusal("link.gw_env_put", "failed", why, ""))
    st, _ = host_stand(tmp_path, scene)
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), None)
    assert (got.state, got.why) == ("failed", "unit_write"), got
    assert _owed(st, scene), "долг снят, а юнит мог быть переписан"


# ── долг в памяти ────────────────────────────────────────────────────────────
def test_the_tick_reads_the_debt_from_the_database_once(tmp_path, monkeypatch):
    reads: list[int] = []
    real = Store.owed

    def owed(self: Store) -> bool:
        reads.append(1)
        return real(self)

    monkeypatch.setattr(Store, "owed", owed)
    st, scene = host_stand(tmp_path)
    for _ in range(3):
        scene.clock.shift(seconds=REASSERT_GAP_S)
        assert st.api.heal(Stale()).reasserted == ()
    assert len(reads) <= 1, f"такт без долга читал базу {len(reads)} раз"

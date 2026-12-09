"""«Не узнать» состояние юнита обвязки (служба хоста не ответила на опрос) — не «юнит закончил»: ожидание транзакции
env + link опрашивает дальше до срока, итог «не узнать» — как «запускается»; перевыставление при непрочитанном юните
не идёт.

Цена ошибки: включение VPN-транзита ставит пакеты минуты; один отказ опроса из сотни принят за «юнит закончил не
`active`» — транзакция откатывает строки юнита и перезапускает юнит поверх идущего apt (dpkg убит посреди
установки); перевыставление такта или «🚑 Восстановить» при непрочитанном юните — тот же второй прогон.
"""
from __future__ import annotations

import pytest

from awgbot.agent.gw.host.model import REASSERT_WAIT_S, UNIT_UNREAD, UNIT_WAIT_S, Stale
from awgbot.core.route.model import DefaultRoute
from tests5.kit import refused

from ._make import ADMIN, LINK_KA, LINK_TEXT, Scene, env_put, host_stand, link_conf, refusal

# «не узнать»: systemd промолчал (пустой ответ) или служба хоста отказала на самом опросе
UNREAD = ["silent", "refused"]

NEW_ADMIN = "198.51.100.70"
POLL_S = 5                               # опрос юнита — по докстроке сборки
SETTLE_BEFORE_S = 120                    # ожидание юнита до начала транзакции — по договору `apply`
TG = ("198.51.100.200/30",)
MOVED = DefaultRoute(present=True, dev="end0", via="192.0.2.254")      # type: ignore[arg-type]


def _unread(scene: Scene, how: str) -> Scene:
    """Юнит обвязки отныне не прочитать."""
    if how == "silent":
        scene.unit = ""
    else:
        scene.fail("unit.state", refusal("unit.state", "unavailable", "io", ""), times=10_000)
    return scene


def _cut_reassert(scene: Scene) -> None:
    """Перезапуск юнита служба хоста отрезала по сроку вызова — юнит идёт дальше."""
    scene.reasserts.append(refusal("link.gw_reassert", "timeout", "unit"))


# ── ожидание юнита в транзакции ──────────────────────────────────────────────
def test_an_unread_unit_in_the_middle_of_the_wait_does_not_end_it(tmp_path):
    scene = Scene()
    _cut_reassert(scene)
    st, _ = host_stand(tmp_path, scene)
    scene.on("link.gw_reassert", lambda **_: scene.unit_seq.extend(["activating", "", "activating", "", "activating"]))
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), None)
    assert (got.state, got.why) == ("ok", ""), got
    assert not scene.unit_seq, "ожидание оборвалось на непрочитанном юните"
    assert scene.ops().count("link.gw_reassert") == 1, "юнит перезапущен поверх идущего прогона"


@pytest.mark.parametrize("how", UNREAD)
def test_a_unit_unread_through_both_terms_is_retry_and_is_not_rolled_back(tmp_path, how):
    scene = Scene()
    _cut_reassert(scene)
    st, _ = host_stand(tmp_path, scene)
    scene.on("link.gw_reassert", lambda **_: _unread(scene, how))
    start = scene.epoch()
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_KA))
    assert (got.state, got.why, got.back) == ("retry", "still_applying", ""), got
    waited = scene.epoch() - start
    assert REASSERT_WAIT_S + UNIT_WAIT_S - POLL_S <= waited <= REASSERT_WAIT_S + UNIT_WAIT_S + 2 * POLL_S, waited
    assert scene.env.admin_ips == (NEW_ADMIN,) and scene.link_text == LINK_KA, "откат поверх идущего прогона"
    assert scene.ops().count("link.gw_reassert") == 1, "второй перезапуск юнита поверх идущего"


@pytest.mark.parametrize("how", UNREAD)
def test_an_unread_unit_before_the_start_is_waited_for_and_then_busy_unread(tmp_path, how):
    st, scene = host_stand(tmp_path, _unread(Scene(), how))
    start = scene.epoch()
    e = refused(st.api.apply, env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_KA))
    assert (e.name, e.data.get("why")) == ("busy", UNIT_UNREAD), (e.name, e.data)
    assert scene.epoch() - start >= SETTLE_BEFORE_S - POLL_S, "ожидание до начала оборвалось на непрочитанном юните"
    assert scene.writes() == []
    assert scene.env.admin_ips == (ADMIN,) and scene.link_text == LINK_TEXT


def test_a_unit_read_again_before_the_start_lets_the_apply_go(tmp_path):
    st, scene = host_stand(tmp_path, Scene(unit_seq=["", "", "active"]))
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), None)
    assert (got.state, got.changed) == ("ok", ("ADMIN_IPS",)), got


# ── перевыставление ──────────────────────────────────────────────────────────
@pytest.mark.parametrize("how", UNREAD)
def test_an_unread_unit_is_not_restarted_and_is_told_from_a_starting_one(tmp_path, how):
    st, scene = host_stand(tmp_path, _unread(Scene(), how))
    e = refused(st.api.reassert, "repair")
    assert (e.name, e.data.get("why")) == ("busy", UNIT_UNREAD), (e.name, e.data)
    assert "link.gw_reassert" not in scene.ops()


@pytest.mark.parametrize("how", UNREAD)
def test_an_unread_unit_holds_the_heal_of_the_tick(tmp_path, how):
    st, scene = host_stand(tmp_path, _unread(Scene(), how))
    assert st.api.heal(Stale(tg_missing=TG, client_masq=True)).reasserted == ()
    assert "link.gw_reassert" not in scene.ops()


def test_an_unread_unit_skips_the_router_masquerade_recheck(tmp_path):
    """Перепроверка маскарада к роутеру перед перевыставлением: юнит не прочитан — свежий снимок не берётся."""
    scene = Scene(route=MOVED, unit="")
    st, _ = host_stand(tmp_path, scene)
    assert st.api.heal(Stale(router_masq=True)).reasserted == ()
    assert "fw.gw_table" not in scene.ops() and "link.gw_reassert" not in scene.ops()

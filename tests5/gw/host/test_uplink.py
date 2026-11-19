"""Транзакция аплинка (`uplink_put`, `uplink_keys_put`, `uplink_recover`): замок агента без ожидания, замок обвязки
у службы хоста, журнал → ключи признания и конфиг → проба → фиксация либо откат; прерванная — откат по журналу при
старте; занято — журнал остаётся.

Цена ошибки: аплинк — связь агента шлюза с Telegram; не поднявшийся новый конфиг, оставленный на месте, — бот шлюза
молчит до приезда человека; откат без прежних ключей признания — сервер перестаёт признавать устройство; журнал,
стёртый при занятой службе хоста, — прежний аплинк не вернётся никогда; «Применить», ждущее замка минутами, —
человек смотрит на «⏳»; восстановление, принявшее идущую транзакцию за прерванную, — откат посреди своей же пробы.
"""
from __future__ import annotations

import pytest

from awgbot.agent.gw.host.model import APPLYING, UPLINK_PROBE_S
from awgbot.core.link.model import UplinkKeys
from tests5.kit import refused

from ._make import (NEW_PUB, SECRETS, UPLINK_IF, UPLINK_NEW, UPLINK_PUB, UPLINK_TEXT, Killed, Scene, behind, during, env_put,
                    host_stand, overtaken, ran, refusal, restart, uplink_conf)


def _busy(e):
    assert (e.name, e.data.get("why")) == ("busy", APPLYING), (e.name, e.data)


def _back_to_old(scene: Scene) -> None:
    assert scene.uplink == UPLINK_TEXT, "прежний конфиг аплинка не вернулся"
    assert (scene.env.gateway_pubkey, scene.env.gateway_prev_pubkey) == (UPLINK_PUB, None), \
        "прежние ключи признания не вернулись"


def test_a_new_uplink_with_a_handshake_is_committed_with_its_keys(tmp_path):
    st, scene = host_stand(tmp_path)
    got = st.api.uplink_put(uplink_conf())
    assert got.state == "applied"
    assert scene.uplink == UPLINK_NEW and scene.env.gateway_pubkey == NEW_PUB
    begin = scene.calls("link.gw_uplink_begin")[0]
    assert begin["uplink_if"] == UPLINK_IF and begin["wait"] == 20
    assert begin["keys"] == UplinkKeys(pub=NEW_PUB, prev_pub=UPLINK_PUB)
    end = scene.calls("link.gw_uplink_end")
    assert [c["commit"] for c in end] == [True]
    assert not scene.lock_held, "замок обвязки не отпущен"


def test_an_uplink_without_a_handshake_in_a_minute_is_reverted_with_the_old_keys(tmp_path):
    st, scene = host_stand(tmp_path, Scene(uplink_after="none"))
    scene.uplink_age(600)
    start = scene.epoch()
    got = st.api.uplink_put(uplink_conf())
    assert got.state == "reverted"
    assert scene.epoch() - start >= UPLINK_PROBE_S, "проба аплинка короче своего срока"
    end = scene.calls("link.gw_uplink_end")[-1]
    assert end["commit"] is False and end["restore"] == UplinkKeys(pub=UPLINK_PUB, prev_pub=None)
    _back_to_old(scene)


def test_a_previous_uplink_that_does_not_come_back_is_reported_as_such(tmp_path):
    scene = Scene(uplink_after="none")
    scene.uplink_age(600)
    scene.ends.append(ran("refused", why="uplink_down_prev", text="DUMMY"))
    st, _ = host_stand(tmp_path, scene)
    got = st.api.uplink_put(uplink_conf())
    assert (got.state, got.back_why) == ("revert_failed", "uplink_down_prev")


def test_a_conf_refused_by_the_script_touches_nothing(tmp_path):
    scene = Scene()
    scene.begins.append(ran("refused", why="conf_rejected", text="DUMMY"))
    st, _ = host_stand(tmp_path, scene)
    got = st.api.uplink_put(uplink_conf())
    assert (got.state, got.why) == ("refused", "conf_rejected")
    _back_to_old(scene)
    assert st.api.uplink_recover() is None, "после отказа скрипта остался журнал"


def test_an_uplink_that_the_script_already_reverted_is_reverted(tmp_path):
    scene = Scene()
    scene.begins.append(ran("refused", why="uplink_down_reverted"))
    st, _ = host_stand(tmp_path, scene)
    got = st.api.uplink_put(uplink_conf())
    assert (got.state, got.why) == ("reverted", "uplink_down_reverted")
    assert scene.uplink == UPLINK_TEXT


def test_a_busy_plumbing_lock_is_busy_and_leaves_no_journal(tmp_path):
    scene = Scene()
    scene.begins.append(refusal("link.gw_uplink_begin", "busy", "script", ""))
    st, _ = host_stand(tmp_path, scene)
    _busy(refused(st.api.uplink_put, uplink_conf()))
    _back_to_old(scene)
    assert "link.gw_uplink_end" not in scene.ops()
    assert st.api.uplink_recover() is None, "транзакция не начиналась, а журнал остался"


def test_an_uplink_during_an_apply_is_busy_at_once(tmp_path):
    """Агент применяет env + линк (до восьми минут) — «Применить» аплинк не ждёт замка агента."""
    st, scene = host_stand(tmp_path)
    box = during(scene, "link.gw_env_put", lambda: st.api.uplink_put(uplink_conf()))
    st.api.apply(env_put(ADMIN_IPS="198.51.100.70"), None)
    assert box.get("done") is True
    _busy(box["error"])
    assert "link.gw_uplink_begin" not in scene.ops()


def test_an_apply_during_an_uplink_transaction_waits_for_its_end(tmp_path):
    """Как в 4.2.0: документ посреди транзакции аплинка встаёт за ней (замок применения с ожиданием), а не
    отказывает; сама транзакция аплинка чужого применения не ждёт (тест выше)."""
    st, scene = host_stand(tmp_path)
    box = behind(scene, "link.gw_uplink_begin", lambda: st.api.apply(env_put(ADMIN_IPS="198.51.100.70"), None))
    st.api.uplink_put(uplink_conf())
    assert box["alive"] is True and "link.gw_env_put" not in box["early"], "документ не ждал транзакции аплинка"
    box["thread"].join(10)
    assert not box["thread"].is_alive() and "error" not in box, box.get("error")
    assert overtaken(box) == [], f"документ вошёл в службу хоста посреди транзакции аплинка: {overtaken(box)}"
    assert "link.gw_env_put" in scene.ops()


@pytest.mark.parametrize("code, why", [("busy", "script"), ("unavailable", "scripts"), ("failed", "timeout")])
def test_a_revert_the_host_did_not_take_is_pending_and_the_journal_stays(tmp_path, code, why):
    scene = Scene(uplink_after="none")
    scene.uplink_age(600)
    scene.ends.append(refusal("link.gw_uplink_end", code, why, ""))
    st, _ = host_stand(tmp_path, scene)
    assert st.api.uplink_put(uplink_conf()).state == "revert_pending"
    got = st.api.uplink_recover()
    assert got is not None and got.ok is True and got.interrupted is False
    end = scene.calls("link.gw_uplink_end")[-1]
    assert end["commit"] is False and end["restore"] == UplinkKeys(pub=UPLINK_PUB, prev_pub=None)
    _back_to_old(scene)
    assert st.api.uplink_recover() is None, "журнал не убран после доведённого отката"


def test_a_recover_while_the_host_is_still_busy_keeps_the_journal(tmp_path):
    scene = Scene(uplink_after="none")
    scene.uplink_age(600)
    scene.ends.extend([refusal("link.gw_uplink_end", "busy", "script", ""),
                       refusal("link.gw_uplink_end", "busy", "script", "")])
    st, _ = host_stand(tmp_path, scene)
    assert st.api.uplink_put(uplink_conf()).state == "revert_pending"
    assert st.api.uplink_recover() is None
    got = st.api.uplink_recover()
    assert got is not None and got.ok, "журнал стёрт, пока служба хоста была занята"
    _back_to_old(scene)


def test_an_interrupted_transaction_is_rolled_back_by_its_journal_before_the_next_one(tmp_path):
    """Шагов старта у модуля нет: прерванную откатывает такт `gw.cfg` (`uplink_recover`) либо — первым шагом —
    следующая транзакция под теми же замками, до своего начала."""
    scene = Scene(uplink_after="none")
    scene.kill_after("link.gw_uplink_begin")
    st, _ = host_stand(tmp_path, scene)
    with pytest.raises(Killed):
        st.api.uplink_put(uplink_conf())
    assert scene.uplink == UPLINK_NEW                    # убит после постановки, до фиксации
    scene.revive()
    st2 = restart(st, scene)
    st2.start()
    assert "link.gw_uplink_end" not in scene.ops(), "у модуля появился шаг старта"
    scene.uplink_after = "fresh"
    assert st2.api.uplink_put(uplink_conf()).state == "applied"
    w = scene.writes()
    first_end, second_begin = w.index("link.gw_uplink_end"), len(w) - 1 - w[::-1].index("link.gw_uplink_begin")
    assert first_end < second_begin, f"новая транзакция началась до отката прерванной: {w}"
    back = scene.calls("link.gw_uplink_end")[0]
    assert back["commit"] is False and back["restore"] == UplinkKeys(pub=UPLINK_PUB, prev_pub=None), \
        "прерванная не откатана по журналу прежними ключами признания"


def test_the_recover_names_an_interrupted_transaction(tmp_path):
    scene = Scene(uplink_after="none")
    scene.kill_after("link.gw_uplink_begin")
    st, _ = host_stand(tmp_path, scene)
    with pytest.raises(Killed):
        st.api.uplink_put(uplink_conf())
    scene.revive()
    got = restart(st, scene).api.uplink_recover()
    assert got is not None and (got.ok, got.interrupted) == (True, True)
    _back_to_old(scene)


def test_a_running_transaction_is_not_mistaken_for_an_interrupted_one(tmp_path):
    """Журнал уже записан, транзакция идёт в этом процессе (замок агента взят): восстановление молчит."""
    st, scene = host_stand(tmp_path)
    box = during(scene, "link.gw_uplink_begin", lambda: st.api.uplink_recover())
    st.api.uplink_put(uplink_conf())
    assert box.get("done") is True and "error" not in box and box.get("out") is None, box
    assert [c["commit"] for c in scene.calls("link.gw_uplink_end")] == [True], "восстановление откатило идущую"
    assert scene.uplink == UPLINK_NEW


def test_new_recognition_keys_alone_are_written_without_touching_the_uplink(tmp_path):
    st, scene = host_stand(tmp_path)
    got = st.api.uplink_keys_put(uplink_conf(text=UPLINK_TEXT))
    assert got.state == "applied"
    assert (scene.env.gateway_pubkey, scene.env.gateway_prev_pubkey) == (NEW_PUB, UPLINK_PUB)
    assert scene.uplink == UPLINK_TEXT


def test_busy_recognition_keys_are_busy_and_nothing_changes(tmp_path):
    scene = Scene()
    scene.fail("link.gw_env_put", refusal("link.gw_env_put", "busy", "script", ""))
    scene.begins.append(refusal("link.gw_uplink_begin", "busy", "script", ""))
    st, _ = host_stand(tmp_path, scene)
    _busy(refused(st.api.uplink_keys_put, uplink_conf(text=UPLINK_TEXT)))
    assert scene.env.gateway_pubkey == UPLINK_PUB


def test_uplink_outcomes_never_carry_the_device_key(tmp_path):
    scene = Scene()
    scene.begins.append(ran("refused", why="uplink_write", text="DUMMY write"))
    st, _ = host_stand(tmp_path, scene)
    got = st.api.uplink_put(uplink_conf())
    assert all(s not in repr(got) for s in SECRETS)
    assert st.events.kinds() == []


# ── первый аплинк, отказы по существу ────────────────────────────────────────
def test_a_first_uplink_without_an_interface_goes_under_the_default_name(tmp_path):
    """Шлюз, подключённый командой: аплинка ещё нет — имя по умолчанию скрипта обвязки."""
    scene = Scene()
    scene.uplink = None
    st, _ = host_stand(tmp_path, scene)
    st.api.uplink_put(uplink_conf(), fresh=True)
    assert scene.calls("link.gw_uplink_begin")[0]["uplink_if"] == "awg0"


def test_without_an_interface_and_not_first_the_uplink_is_refused_untouched(tmp_path):
    scene = Scene()
    scene.uplink = None
    st, _ = host_stand(tmp_path, scene)
    got = st.api.uplink_put(uplink_conf())
    assert (got.state, got.why) == ("refused", "uplink_unnamed")
    assert scene.writes() == []


def test_recognition_keys_refused_in_substance_are_refused_with_the_host_code(tmp_path):
    scene = Scene()
    scene.fail("link.gw_env_put", refusal("link.gw_env_put", "failed", "write"))
    st, _ = host_stand(tmp_path, scene)
    got = st.api.uplink_keys_put(uplink_conf(text=UPLINK_TEXT))
    assert (got.state, got.why) == ("refused", "write")
    assert scene.env.gateway_pubkey == UPLINK_PUB


def test_recognition_keys_with_the_host_out_of_reach_are_busy(tmp_path):
    scene = Scene()
    scene.fail("link.gw_env_put", refusal("link.gw_env_put", "unavailable", "connect"))
    st, _ = host_stand(tmp_path, scene)
    _busy(refused(st.api.uplink_keys_put, uplink_conf(text=UPLINK_TEXT)))


def test_a_revert_refused_for_its_form_is_failed_and_leaves_no_journal(tmp_path):
    """Отказ формы повтором не лечится: журнал не копится вечно."""
    scene = Scene(uplink_after="none")
    scene.uplink_age(600)
    scene.ends.append(refusal("link.gw_uplink_end", "invalid", "shape", ""))
    st, _ = host_stand(tmp_path, scene)
    assert st.api.uplink_put(uplink_conf()).state == "revert_failed"
    assert st.api.uplink_recover() is None

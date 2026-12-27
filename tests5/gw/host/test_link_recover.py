"""Постановка конфига линка с сервера, оставшаяся без исхода: прежний конфиг — журналом в базе, такт возвращает его.

Цена ошибки: сервер прислал конфиг с нерабочим адресом, а агент перезапустился посреди пробы (или обвязка была занята
в откате) — линк, по которому пришла бы правка, мёртв навсегда: шлюз чинят только на месте.
"""
from __future__ import annotations

import pytest

from awgbot.agent.gw.host.model import LINK_PROBE_S
from awgbot.agent.kernel.errors import WriteBusy

from ._make import (ADMIN, LINK_MOVED, LINK_TEXT, Killed, Scene, env_put, host_stand, link_conf, refusal,
                    restart)

NEW_ADMIN = "198.51.100.70"
LINK_REKEYED = LINK_TEXT.replace("PrivateKey = ", "PrivateKey = A", 1)


def _dead() -> Scene:
    scene = Scene(link_how="restarted", link_after="none")
    scene.link_age(600)
    return scene


def _killed(tmp_path, **env):
    """Агент убит посреди пробы нового конфига и поднят заново."""
    st, scene = host_stand(tmp_path, _dead())
    scene.kill_on_sleep = True
    with pytest.raises(Killed):
        st.api.apply(env_put(**env), link_conf(LINK_MOVED))
    assert scene.link_text == LINK_MOVED
    return restart(st, scene), scene


def _dead_for(st, scene, seconds: int = LINK_PROBE_S + 5) -> bool:
    first = st.api.link_recover()
    assert first is False, "прежний конфиг вернули, не дав линку срока"
    scene.clock.shift(seconds=seconds)
    return st.api.link_recover()


def test_a_restart_in_the_probe_brings_the_old_link_and_the_old_unit_lines_back(tmp_path):
    st, scene = _killed(tmp_path, ADMIN_IPS=NEW_ADMIN)
    assert scene.env.admin_ips == (NEW_ADMIN,)
    assert _dead_for(st, scene) is True
    assert scene.link_text == LINK_TEXT and scene.env.admin_ips == (ADMIN,)
    n = len(scene.writes())
    assert _again(st, scene) is False and len(scene.writes()) == n, "возврат повторён после удачи"


def _again(st, scene) -> bool:
    scene.clock.shift(seconds=LINK_PROBE_S + 5)
    return st.api.link_recover()


def test_a_link_that_came_up_after_the_restart_keeps_the_new_conf(tmp_path):
    st, scene = _killed(tmp_path)
    scene.link_age(5)
    assert _again(st, scene) is False and scene.link_text == LINK_MOVED
    scene.link_age(6000)
    assert _dead_dead(st, scene) is False, "линк лёг позже по другой причине, а вернули давний конфиг"
    assert scene.link_text == LINK_MOVED


def _dead_dead(st, scene) -> bool:
    st.api.link_recover()
    return _again(st, scene)


def test_an_unknown_outcome_of_a_dead_link_is_returned_by_the_tick(tmp_path):
    scene = _dead()
    st, _ = host_stand(tmp_path, scene)
    scene.link_runs.append(refusal("link.gw_link_apply", "timeout", "", ""))
    assert st.api.apply(env_put(), link_conf(LINK_MOVED)).why == "unknown"
    scene.link_text = LINK_MOVED                          # скрипт довёл сам
    assert _dead_for(st, scene) is True and scene.link_text == LINK_TEXT


def test_an_old_conf_that_did_not_come_back_is_retried_until_it_does(tmp_path):
    st, scene = _killed(tmp_path)
    st.api.link_recover()
    scene.clock.shift(seconds=LINK_PROBE_S + 5)
    scene.fail("link.gw_link_apply", refusal("link.gw_link_apply", "busy", "applying", ""))
    assert st.api.link_recover() is False and scene.link_text == LINK_MOVED
    assert st.api.link_recover() is True and scene.link_text == LINK_TEXT


def test_an_unread_handshake_never_starts_the_return(tmp_path):
    """Служба хоста не отдаёт рукопожатие дольше срока пробы, а конфиг читается: линк, возможно, работает — прежний
    конфиг поверх него не ставится. Срок «мёртв» начинается с первого прочитанного рукопожатия, журнал его ждёт."""
    st, scene = _killed(tmp_path, ADMIN_IPS=NEW_ADMIN)
    n = len(scene.writes())
    scene.fail("iface.handshake", refusal("iface.handshake", "unavailable", "connect"), times=3)
    for _ in range(3):
        assert _again(st, scene) is False, "рукопожатие не узнано, а прежний конфиг вернули"
    assert len(scene.writes()) == n and scene.link_text == LINK_MOVED, "хост тронут, хотя о линке ничего не узнано"
    assert scene.env.admin_ips == (NEW_ADMIN,)
    scene.mend("iface.handshake")
    assert _dead_for(st, scene) is True, "после «не узнать» журнал потерян: мёртвый линк остался на новом конфиге"
    assert scene.link_text == LINK_TEXT and scene.env.admin_ips == (ADMIN,)


def test_a_link_put_anew_with_other_keys_is_not_touched(tmp_path):
    st, scene = _killed(tmp_path)
    scene.link_text = LINK_REKEYED
    assert _dead_dead(st, scene) is False and scene.link_text == LINK_REKEYED


def test_without_a_record_in_the_base_the_new_conf_is_not_put(tmp_path, monkeypatch):
    st, scene = host_stand(tmp_path, _dead())
    store = st.api._envlink._back._store
    monkeypatch.setattr(store._state, "put", _busy_on(store._state.put, "link_txn"))
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_MOVED))
    assert (got.state, got.why) == ("failed", "store_write") and scene.writes() == []
    assert scene.link_text == LINK_TEXT and scene.env.admin_ips == (ADMIN,)


def _busy_on(real, key):
    def put(name, *a, **kw):
        if name == key:
            raise WriteBusy()
        return real(name, *a, **kw)
    return put


def test_a_settled_apply_leaves_no_record_with_the_keys(tmp_path):
    scene = Scene(link_how="restarted", link_after="fresh")
    scene.link_age(600)
    st, _ = host_stand(tmp_path, scene)
    assert st.api.apply(env_put(), link_conf(LINK_MOVED)).state == "ok"
    assert st.api._envlink._back._store.link_journal() is None

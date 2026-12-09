"""Транзакция env + link (`apply`): юнит → конфиг линка → проба рукопожатия (только после перезапуска линка) →
перевыставление; отказ на любом шаге — юнит прежним текстом, прежний конфиг линка, перевыставление.

Цена ошибки: линк, не давший рукопожатия, оставлен на новом конфиге — шлюз без канала, по которому пришла бы правка,
до приезда человека; юнит с новыми строками при старом линке — обвязка расходится с документом и следующий прогон
ставит непроверенное; проба после ожидания юнита — линк, упавший при перезапуске, «живой» ещё пять минут; откат,
оборванный первым отказом, — РФ-доступ у всех на не поднявшемся конфиге.
"""
from __future__ import annotations

from awgbot.agent.gw.host.model import ACTIVATING, LINK_PROBE_S
from tests5.kit import refused

from ._make import (ADMIN, ENV, LAN, LINK_KA, LINK_MOVED, LINK_TEXT, SECRETS, Scene, env_put, host_stand, link_conf,
                    ran, refusal)

NEW_ADMIN = "198.51.100.70"


def _restarting(after: str = "fresh") -> Scene:
    scene = Scene(link_how="restarted", link_after=after)
    scene.link_age(600)               # прежнее рукопожатие — до перезапуска
    return scene


def test_env_alone_rewrites_the_unit_and_reasserts_once_without_the_link_script(tmp_path):
    st, scene = host_stand(tmp_path)
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), None)
    assert (got.state, got.changed, got.why) == ("ok", ("ADMIN_IPS",), "")
    assert scene.env.admin_ips == (NEW_ADMIN,)
    assert scene.ops().count("link.gw_reassert") == 1
    assert "link.gw_link_apply" not in scene.ops()


def test_the_same_document_twice_changes_nothing_the_second_time(tmp_path):
    """Повтор доставки (сессия умерла до ответа): ни перезаписи юнита, ни перезапуска линка, ни перевыставления."""
    st, scene = host_stand(tmp_path)
    got = st.api.apply(env_put(), link_conf(LINK_TEXT))
    assert (got.state, got.changed) == ("ok", ())
    assert "link.gw_reassert" not in scene.ops() and "link.gw_link_apply" not in scene.ops()


def test_a_keepalive_change_goes_by_syncconf_without_a_probe(tmp_path):
    st, scene = host_stand(tmp_path)
    got = st.api.apply(env_put(), link_conf(LINK_KA))
    assert (got.state, got.changed, got.how) == ("ok", ("link",), "syncconf")
    assert scene.link_text == LINK_KA
    assert scene.sleeps == [], "проба рукопожатия без перезапуска линка"
    assert scene.ops().count("link.gw_reassert") == 1


def test_env_and_link_go_in_one_transaction_unit_first(tmp_path):
    st, scene = host_stand(tmp_path)
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_KA))
    assert set(got.changed) == {"ADMIN_IPS", "link"}
    w = scene.writes()
    assert w == ["link.gw_env_put", "link.gw_link_apply", "link.gw_reassert"], w


def test_a_restarted_link_with_a_fresh_handshake_is_kept(tmp_path):
    st, scene = host_stand(tmp_path, _restarting("fresh"))
    got = st.api.apply(env_put(), link_conf(LINK_MOVED))
    assert (got.state, got.how) == ("ok", "restarted")
    assert scene.link_text == LINK_MOVED
    ops = scene.ops()
    probe = max(i for i, op in enumerate(ops) if op in ("iface.handshake", "iface.show"))
    assert ops.index("link.gw_link_apply") < probe < ops.index("link.gw_reassert"), \
        "проба рукопожатия не между перезапуском линка и перевыставлением"


def test_a_restarted_link_without_a_handshake_in_90_seconds_is_rolled_back(tmp_path):
    st, scene = host_stand(tmp_path, _restarting("none"))
    start = scene.epoch()
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_MOVED))
    assert (got.state, got.why) == ("failed", "no_handshake")
    assert scene.epoch() - start >= LINK_PROBE_S, "проба короче своего срока"
    assert scene.link_text == LINK_TEXT, "прежний конфиг линка не вернулся"
    assert scene.env.admin_ips == (ADMIN,), "юнит не вернулся к прежним строкам"
    w = scene.writes()
    assert w[-3:] == ["link.gw_env_put", "link.gw_link_apply", "link.gw_reassert"], \
        f"откат не в порядке «юнит → конфиг линка → перевыставление»: {w}"


def test_a_stale_handshake_from_the_old_conf_is_not_a_live_link(tmp_path):
    """Рукопожатие, бывшее до перезапуска, — от прежнего конфига: новый линк не поднялся."""
    scene = _restarting("none")
    scene.link_age(20)                # свежее, но до перезапуска
    st, _ = host_stand(tmp_path, scene)
    assert st.api.apply(env_put(), link_conf(LINK_MOVED)).why == "no_handshake"
    assert scene.link_text == LINK_TEXT


def test_the_link_script_refusing_the_conf_returns_the_unit(tmp_path):
    scene = Scene()
    scene.link_runs.append(ran("refused", why="conf_rejected", text="DUMMY"))
    st, _ = host_stand(tmp_path, scene)
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_KA))
    assert (got.state, got.why) == ("failed", "link_refused")
    assert scene.env.admin_ips == (ADMIN,) and scene.link_text == LINK_TEXT
    assert scene.writes()[-1] == "link.gw_reassert", "после отката обвязка не перевыставлена"


def test_a_unit_that_cannot_be_rewritten_fails_without_touching_the_link(tmp_path):
    scene = Scene()
    scene.fail("link.gw_env_put", refusal("link.gw_env_put", "failed", "reload"))
    st, _ = host_stand(tmp_path, scene)
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_KA))
    assert (got.state, got.why) == ("failed", "unit_write")
    assert "link.gw_link_apply" not in scene.ops() and scene.link_text == LINK_TEXT


def test_a_failed_reassert_rolls_back_both(tmp_path):
    scene = Scene()
    scene.reasserts.append(ran("refused", why="nft_rejected"))
    st, _ = host_stand(tmp_path, scene)
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_KA))
    assert (got.state, got.why) == ("failed", "reassert")
    assert scene.env.admin_ips == (ADMIN,) and scene.link_text == LINK_TEXT
    assert scene.ops().count("link.gw_reassert") == 2, "после отката нет второго перевыставления"


def test_a_rollback_whose_unit_step_fails_still_returns_the_link_and_reasserts(tmp_path):
    scene = _restarting("none")
    st, _ = host_stand(tmp_path, scene)
    scene.on("link.gw_link_apply", lambda **_: scene.fail("link.gw_env_put"))   # вернуть строки юнита не выйдет
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_MOVED))
    assert got.state == "failed"
    assert scene.link_text == LINK_TEXT, "отказ шага юнита оборвал откат линка"
    assert scene.writes()[-1] == "link.gw_reassert"


def test_an_activating_unit_before_the_start_is_busy_and_nothing_is_touched(tmp_path):
    st, scene = host_stand(tmp_path, Scene(unit="activating"))
    e = refused(st.api.apply, env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_KA))
    assert (e.name, e.data.get("why")) == ("busy", ACTIVATING)
    assert scene.writes() == []


def test_a_busy_plumbing_at_the_first_write_is_busy_and_nothing_is_touched(tmp_path):
    scene = Scene()
    scene.fail("link.gw_env_put", refusal("link.gw_env_put", "busy", "script", ""))
    st, _ = host_stand(tmp_path, scene)
    e = refused(st.api.apply, env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_KA))
    assert e.name == "busy", e
    assert "link.gw_link_apply" not in scene.ops() and "link.gw_reassert" not in scene.ops()
    assert scene.env.admin_ips == (ADMIN,)


def test_a_unit_still_running_is_waited_for_and_then_the_apply_is_done(tmp_path):
    scene = Scene()
    scene.reasserts.append(refusal("link.gw_reassert", "timeout", "unit"))
    scene.on("link.gw_reassert", lambda **_: scene.unit_seq.extend(["activating", "activating"]))
    st, _ = host_stand(tmp_path, scene)
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), None)
    assert got.state == "ok" and scene.env.admin_ips == (NEW_ADMIN,)


def test_a_unit_not_done_within_its_wait_is_retry_and_nothing_is_rolled_back(tmp_path):
    """Юнит ещё применяет — своё не откатывать: доработает сам, сервер пришлёт документ снова."""
    scene = Scene()
    scene.reasserts.append(refusal("link.gw_reassert", "timeout", "unit"))
    st, _ = host_stand(tmp_path, scene)
    scene.on("link.gw_reassert", lambda **_: setattr(scene, "unit", "activating"))
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_KA))
    assert (got.state, got.why) == ("retry", "still_applying")
    assert scene.env.admin_ips == (NEW_ADMIN,) and scene.link_text == LINK_KA, "откат поверх идущего прогона"
    assert scene.ops().count("link.gw_reassert") == 1


def test_the_probe_comes_before_waiting_for_the_unit(tmp_path):
    """Линк не поднялся — откат сразу после пробы, а не после пяти минут ожидания юнита."""
    scene = _restarting("none")
    st, _ = host_stand(tmp_path, scene)
    start = scene.epoch()
    st.api.apply(env_put(), link_conf(LINK_MOVED))
    ops = scene.ops()
    assert ops.index("link.gw_link_apply") < ops.index("link.gw_reassert")
    assert scene.epoch() - start < LINK_PROBE_S + 60, "до отката ждали юнит"


def test_failures_carry_codes_and_never_the_link_keys(tmp_path):
    scene = Scene()
    scene.link_runs.append(ran("refused", why="conf_rejected", text="DUMMY rejected"))
    st, _ = host_stand(tmp_path, scene)
    got = st.api.apply(env_put(), link_conf(LINK_KA))
    assert all(s not in repr(got) for s in SECRETS), "ключ линка в исходе транзакции"
    assert st.events.kinds() == []


# ── строки юнита не прочитались ──────────────────────────────────────────────
def test_a_silent_host_on_the_unit_lines_is_a_refusal_and_nothing_is_written(tmp_path):
    scene = Scene()
    scene.fail("link.gw_env", refusal("link.gw_env", "unavailable", "connect"))
    st, _ = host_stand(tmp_path, scene)
    e = refused(st.api.apply, env_put(ADMIN_IPS=NEW_ADMIN), None)
    assert (e.name, e.data.get("via"), e.data.get("op")) == ("unavailable", "core", "link.gw_env")
    assert scene.writes() == []


def test_unreadable_unit_lines_are_all_rewritten(tmp_path):
    """Юнит не прочитан по существу — сравнивать не с чем: пишутся все ключи (иначе повреждённый юнит не починить)."""
    scene = Scene()
    scene.fail("link.gw_env", refusal("link.gw_env", "failed", "read"))
    st, _ = host_stand(tmp_path, scene)
    got = st.api.apply(env_put(), None)
    assert got.state == "ok" and set(got.changed) == set(ENV)
    [put] = scene.calls("link.gw_env_put")
    written = {k for k, v in vars(put["patch"]).items() if v is not None}
    assert written >= {"client_subnet", "admin_ips", "lan_mode", "lan_subnets", "resolver", "peer_lan_nets",
                       "link_channel_port"}, written


# ── обвязка занята посреди транзакции ────────────────────────────────────────
def test_a_busy_plumbing_after_the_unit_was_written_is_retry_with_the_unit_lines_back(tmp_path):
    scene = Scene()
    scene.link_runs.append(refusal("link.gw_link_apply", "busy", "script", ""))
    st, _ = host_stand(tmp_path, scene)
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_KA))
    assert (got.state, got.why) == ("retry", "busy")
    assert scene.env.admin_ips == (ADMIN,), "строки юнита не возвращены"
    assert scene.link_text == LINK_TEXT


def test_a_busy_plumbing_on_the_link_alone_is_busy_and_nothing_is_touched(tmp_path):
    scene = Scene()
    scene.link_runs.append(refusal("link.gw_link_apply", "busy", "script", ""))
    st, _ = host_stand(tmp_path, scene)
    e = refused(st.api.apply, env_put(), link_conf(LINK_KA))
    assert e.name == "busy"
    assert "link.gw_env_put" not in scene.ops() and "link.gw_reassert" not in scene.ops()


def test_the_link_rule_gets_the_subnets_of_the_default_route_interface(tmp_path):
    """`AllowedIPs` линка не вправе пересекаться с подсетями интерфейса маршрута по умолчанию — тот же список уходит
    второму рубежу проверки (скрипту)."""
    st, scene = host_stand(tmp_path)
    st.api.apply(env_put(), link_conf(LINK_KA))
    assert scene.calls("link.gw_link_apply")[0]["iface_nets"] == (LAN,)


def test_a_reassert_cut_by_its_term_while_the_unit_comes_up_is_done(tmp_path):
    scene = Scene()
    scene.reasserts.append(ran("timeout", text="DUMMY"))
    scene.on("link.gw_reassert", lambda **_: scene.unit_seq.extend(["activating"]))
    st, _ = host_stand(tmp_path, scene)
    assert st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), None).state == "ok"

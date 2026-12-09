"""Транзакция env + link: исход записи строк юнита или постановки конфига линка, которого не узнать, — `retry{unknown}`
без отката; прежний конфиг линка, не вернувшийся в откате, ответ называет.

Цена ошибки: служба хоста — отдельный процесс; срок вызова вышел или вызов оборвался, а скрипт ещё ставит конфиг —
откат поверх него — второй прогон посреди первого, и ответ «не встало, прежнее на месте» при вставшем новом; откат,
в котором прежний конфиг линка не вернулся, отвеченный как исполненный, — сервер считает шлюз на прежнем конфиге,
а линк стоит на новом, не поднявшемся.
"""
from __future__ import annotations

from typing import Any

import pytest

from ._make import ADMIN, LINK_KA, LINK_MOVED, LINK_TEXT, Scene, env_put, host_stand, link_conf, ran, refusal

NEW_ADMIN = "198.51.100.70"
UNSURE = [("timeout", ""), ("unavailable", "io"), ("unavailable", "closed"), ("unavailable", "internal")]


def _no_handshake() -> Scene:
    scene = Scene(link_how="restarted", link_after="none")
    scene.link_age(600)
    return scene


# ── строки юнита ─────────────────────────────────────────────────────────────
@pytest.mark.parametrize("code, why", UNSURE)
def test_an_unknown_outcome_of_the_unit_write_is_retry_unknown_without_rollback(tmp_path, code, why):
    scene = Scene()
    scene.fail("link.gw_env_put", refusal("link.gw_env_put", code, why, ""))
    st, _ = host_stand(tmp_path, scene)
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_KA))
    assert (got.state, got.why, got.back) == ("retry", "unknown", ""), got
    assert scene.writes() == ["link.gw_env_put"], "после неизвестного исхода записи строк юнита что-то тронуто"


# ── конфиг линка ─────────────────────────────────────────────────────────────
@pytest.mark.parametrize("code, why", [*UNSURE, ("failed", "output")])
def test_an_unknown_outcome_of_the_link_step_is_retry_unknown_without_rollback(tmp_path, code, why):
    scene = Scene()
    scene.link_runs.append(refusal("link.gw_link_apply", code, why, ""))
    st, _ = host_stand(tmp_path, scene)
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_KA))
    assert (got.state, got.why, got.back) == ("retry", "unknown", ""), got
    assert scene.writes() == ["link.gw_env_put", "link.gw_link_apply"], "откат поверх, возможно, идущего скрипта"
    assert scene.env.admin_ips == (NEW_ADMIN,)


def test_a_link_script_cut_by_its_term_is_failed_and_rolled_back(tmp_path):
    """Служба хоста отвечает «срок», уже сняв скрипт: второго прогона поверх нет, а линк мог остаться опущенным."""
    scene = Scene()
    scene.link_runs.append(ran("timeout", text="DUMMY"))
    st, _ = host_stand(tmp_path, scene)
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_KA))
    assert (got.state, got.why, got.back) == ("failed", "link_refused", ""), got
    assert scene.writes().count("link.gw_link_apply") == 2, "прежний конфиг линка не ставился"
    assert scene.env.admin_ips == (ADMIN,) and scene.link_text == LINK_TEXT
    assert scene.writes()[-1] == "link.gw_reassert"


@pytest.mark.parametrize("code, why", [("invalid", "whitelist"), ("denied", "class"), ("limit", "file"),
                                       ("stale", ""), ("unavailable", "scripts"), ("failed", "read"),
                                       ("failed", "write"), ("failed", "spawn")])
def test_a_link_refused_before_the_script_ran_brings_back_only_the_unit(tmp_path, code, why):
    """Служба хоста не запустила скрипт линка — линк не тронут: прежний конфиг не ставится (тот же вызов отказал бы
    так же, и ответ назвал бы невернувшийся линк), обвязка не перезапускается (строки вернулись байт в байт)."""
    scene = Scene()
    scene.link_runs.append(refusal("link.gw_link_apply", code, why, ""))
    st, _ = host_stand(tmp_path, scene)
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_KA))
    assert (got.state, got.why, got.back) == ("failed", "link_not_run", ""), got
    assert scene.env.admin_ips == (ADMIN,) and scene.link_text == LINK_TEXT
    assert scene.writes().count("link.gw_link_apply") == 1, "прежний конфиг линка ставился поверх нетронутого"
    assert "link.gw_reassert" not in scene.writes(), "перевыставление при нетронутом линке и прежних строках"


# ── откат: прежний конфиг линка ──────────────────────────────────────────────
@pytest.mark.parametrize("second", ["refused", "script"])
def test_an_old_link_that_did_not_come_back_is_named_in_the_answer(tmp_path, second):
    scene = _no_handshake()
    back: Any = refusal("link.gw_link_apply") if second == "refused" else ran("refused", why="conf_rejected")
    scene.link_runs.extend([ran("ok"), back])
    st, _ = host_stand(tmp_path, scene)
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_MOVED))
    assert (got.state, got.why, got.back) == ("failed", "no_handshake", "link_restore"), got
    assert scene.env.admin_ips == (ADMIN,), "строки юнита не возвращены"
    assert scene.writes()[-1] == "link.gw_reassert", "после отказа линка откат не дошёл до перевыставления"


def test_both_restore_steps_failed_are_told_apart_from_each_one(tmp_path):
    scene = _no_handshake()
    scene.link_runs.extend([ran("ok"), refusal("link.gw_link_apply")])
    st, _ = host_stand(tmp_path, scene)
    scene.on("link.gw_link_apply", lambda **_: scene.fail("link.gw_env_put"))
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_MOVED))
    assert (got.state, got.back) == ("failed", "unit_link_restore"), got


def test_a_rollback_that_returned_everything_names_nothing(tmp_path):
    st, scene = host_stand(tmp_path, _no_handshake())
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_MOVED))
    assert (got.state, got.back) == ("failed", ""), got
    assert scene.link_text == LINK_TEXT

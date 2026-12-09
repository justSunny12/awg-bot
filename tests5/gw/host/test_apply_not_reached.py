"""Транзакция env + link: вызов линка (чтение прежнего конфига или постановка нового) не дошёл до службы хоста —
линк не тронут: возвращаются только строки юнита, ответ `retry{busy}`; возврат строк повторяется и при временном
отказе.

Цена ошибки: полный откат — прежний конфиг линка и перевыставление в службу хоста, которой нет, — отказывает сам, а
ответ `failed` без повтора оставляет строки юнита новыми при прежнем линке навсегда: следующий запуск обвязки встанет
по новым строкам при прежнем линке — то расхождение, от которого транзакция защищает.
"""
from __future__ import annotations

import pytest

from tests5.kit import refused

from ._make import ADMIN, LINK_KA, LINK_TEXT, Scene, env_put, host_stand, link_conf, refusal

NEW_ADMIN = "198.51.100.70"
LATER = [("unavailable", "connect"), ("unavailable", "absent"), ("unavailable", "unsent")]


def _apply_refused(scene: Scene, code: str, why: str) -> None:
    scene.link_runs.append(refusal("link.gw_link_apply", code, why, ""))


def _get_refused(scene: Scene, code: str, why: str) -> None:
    # первое чтение — сравнение «отличается ли» (не прочитан — ставим), второе — прежний конфиг для отката
    scene.fail("link.gw_link_get", refusal("link.gw_link_get", code, why, ""), times=2)


STEPS = {"apply": _apply_refused, "get": _get_refused}
# занятая обвязка на постановке линка — своя ветка транзакции (`busy` до прогона); на чтении прежнего — «не дошёл»
NOT_REACHED = [(step, code, why) for step in STEPS for code, why in LATER] + [("get", "busy", "script")]


@pytest.mark.parametrize("step, code, why", NOT_REACHED)
def test_a_link_call_that_did_not_reach_the_host_is_retry_and_only_the_unit_comes_back(tmp_path, step, code, why):
    scene = Scene()
    STEPS[step](scene, code, why)
    st, _ = host_stand(tmp_path, scene)
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_KA))
    assert (got.state, got.why, got.back) == ("retry", "busy", ""), got
    assert scene.env.admin_ips == (ADMIN,), "строки юнита не возвращены"
    assert scene.link_text == LINK_TEXT
    assert scene.writes().count("link.gw_link_apply") <= 1, "прежний конфиг линка ставился поверх нетронутого"
    assert "link.gw_reassert" not in scene.writes(), "перевыставление при нетронутом линке и прежних строках"


@pytest.mark.parametrize("step", list(STEPS))
def test_a_link_call_that_did_not_reach_the_host_with_the_unit_untouched_is_a_refusal(tmp_path, step):
    scene = Scene()
    STEPS[step](scene, "unavailable", "connect")
    st, _ = host_stand(tmp_path, scene)
    e = refused(st.api.apply, env_put(ADMIN_IPS=ADMIN), link_conf(LINK_KA))
    assert e.name == "unavailable", (e.name, e.data)
    assert "link.gw_reassert" not in scene.writes() and "link.gw_env_put" not in scene.writes()
    assert scene.link_text == LINK_TEXT


@pytest.mark.parametrize("code, why", [("failed", "read"), ("timeout", "")])
def test_an_old_link_not_read_by_substance_is_failed_and_rolled_back(tmp_path, code, why):
    """Чтение прежнего конфига линка дошло и отказало (или исход не узнан) — не «не дошёл»: откат целиком."""
    scene = Scene()
    _get_refused(scene, code, why)
    st, _ = host_stand(tmp_path, scene)
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_KA))
    assert (got.state, got.why) == ("failed", "link_write"), got
    assert scene.env.admin_ips == (ADMIN,), "строки юнита не возвращены"
    assert scene.writes()[-1] == "link.gw_reassert", "откат без перевыставления"


def test_the_unit_lines_are_put_back_through_a_temporary_refusal(tmp_path):
    scene = Scene()
    _apply_refused(scene, "unavailable", "connect")
    st, _ = host_stand(tmp_path, scene)
    scene.on("link.gw_link_apply",
             lambda **_: scene.fail("link.gw_env_put", refusal("link.gw_env_put", "unavailable", "absent", "")))
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_KA))
    assert (got.state, got.why, got.back) == ("retry", "busy", ""), got
    assert scene.env.admin_ips == (ADMIN,), "возврат строк юнита не повторён после временного отказа"
    assert scene.writes().count("link.gw_env_put") == 3, scene.writes()

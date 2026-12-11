"""Прогон обвязки после отказа (`retrying`): `activating` с заданием systemd и `NRestarts` > 0 — по таблице замера
systemd 255 (с 257 ручной перезапуск в паузе счётчик обнуляет — первый прогон). Прогон идёт — замок
перевыставления и ожидание транзакций держат его, как первый прогон; но обвязка уже
падала — проверка `guard` красная, замечание «прогон не удался». Пауза перед самоперезапуском — `failed`, как прежде;
первый прогон (счётчик ноль: после загрузки или ручного перезапуска посреди прогона) и непрочитанный счётчик —
`activating`.

Цена ошибки: обвязка, падающая раз в минуту, на каждом такте, заставшем попытку, зелёная — серия тревоги не
набирается; «🚑» поверх идущей попытки рвёт её посреди apt; свой перезапуск в паузе, исход которого не узнан, а юнит
уже в новой попытке, назван «начат ли — не узнано», и долг перевыставления гоняет юнит ещё раз.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from awgbot.agent.gw.host.lock import POLL_S
from awgbot.agent.gw.host.model import REASSERT_WAIT_S, UNSURE
from awgbot.agent.gw.host.model import RETRYING as BUSY_RETRYING
from awgbot.core.unit.model import UnitState as CoreUnit
from tests5.kit import refused

from ._make import LINK_KA, Scene, env_put, host_stand, link_conf, refusal

NEW_ADMIN = "198.51.100.70"
UNIT = "awg-link-gw.service"

# (active, job, result, restarts) — строки замера
PAUSE = ("activating", False, "exit-code", 1)
QUEUED = ("activating", True, "exit-code", 1)                  # auto-restart-queued: задание уже стоит
AFTER_AUTO = ("activating", True, "success", 3)
AFTER_MANUAL_IN_PAUSE = ("activating", True, "success", 2)     # «🚑» в паузе: systemd до 256 счётчик держит
FRESH = ("activating", True, "success", 0)                     # загрузка, ручной посреди прогона; с 257 — и в паузе
UNREAD_COUNT = ("activating", True, "success", None)
ACTIVE = ("active", False, "success", 3)
RETRYING = [QUEUED, AFTER_AUTO, AFTER_MANUAL_IN_PAUSE]
RETRY_IDS = ["queued", "after_auto", "after_manual_in_pause"]


def _scene(row: tuple[str, bool, str, int | None], scene: Scene | None = None) -> Scene:
    scene = scene or Scene()
    scene.unit, scene.unit_job, scene.unit_result, scene.unit_restarts = row
    return scene


def _restarts(scene: Scene) -> int:
    return scene.ops().count("link.gw_reassert")


@pytest.mark.parametrize("row, want", [(PAUSE, "failed"), (QUEUED, "retrying"), (AFTER_AUTO, "retrying"),
                                       (AFTER_MANUAL_IN_PAUSE, "retrying"), (FRESH, "activating"),
                                       (UNREAD_COUNT, "activating"), (ACTIVE, "active")],
                         ids=["pause", *RETRY_IDS, "fresh", "count_unread", "active"])
def test_the_unit_word_follows_the_measured_table(tmp_path, row, want):
    st, _ = host_stand(tmp_path, _scene(row))
    assert st.api.unit() == want
    assert st.api.probe().plumbing.unit == want


# ── замок и транзакции ───────────────────────────────────────────────────────

@pytest.mark.parametrize("row", RETRYING, ids=RETRY_IDS)
def test_repair_over_a_retrying_run_is_busy_and_restarts_nothing(tmp_path, row):
    scene = _scene(row)
    st, _ = host_stand(tmp_path, scene)
    e = refused(st.api.reassert, "repair")
    assert (e.name, e.data.get("why")) == ("busy", BUSY_RETRYING), (e.name, e.data)
    assert _restarts(scene) == 0


def test_repair_in_the_pause_goes(tmp_path):
    scene = _scene(PAUSE)
    st, _ = host_stand(tmp_path, scene)
    assert st.api.reassert("repair").state == "done"
    assert _restarts(scene) == 1


def test_a_server_document_over_a_retrying_run_that_does_not_end_is_busy_and_touches_nothing(tmp_path):
    scene = _scene(AFTER_AUTO)
    st, _ = host_stand(tmp_path, scene)
    e = refused(st.api.apply, env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_KA))
    assert (e.name, e.data.get("why")) == ("busy", BUSY_RETRYING), (e.name, e.data)
    assert scene.writes() == []


def test_a_server_document_waits_out_a_retrying_run_and_then_applies(tmp_path):
    """Две попытки после отказа подряд, потом прогон прошёл (`active` под тем же счётчиком)."""
    scene = _scene(AFTER_AUTO)
    scene.unit = "active"
    scene.unit_seq = ["activating", "activating"]
    st, _ = host_stand(tmp_path, scene)
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_KA))
    assert got.state == "ok", got
    assert not scene.unit_seq and scene.sleeps, "транзакция не ждала попытку после отказа"
    assert _restarts(scene) == 1


def test_an_unsure_repair_in_the_pause_seen_retrying_afterwards_is_a_plain_timeout(tmp_path):
    """Свой перезапуск в паузе systemd до 256 счётчиком не обнуляет: идущий после него прогон — `retrying`, и это
    свидетельство, что перезапуск начат (как `activating`), а не «не узнано»."""
    scene = _scene(PAUSE)
    scene.reasserts.append(refusal("link.gw_reassert", "unavailable", "closed", ""))
    scene.on("link.gw_reassert", lambda **_: _scene(AFTER_MANUAL_IN_PAUSE, scene))
    st, _ = host_stand(tmp_path, scene)
    got = st.api.reassert("repair")
    assert (got.state, got.why) == ("timeout", ""), got
    assert got.why != UNSURE and _restarts(scene) == 1


# ── проверка и замечания ─────────────────────────────────────────────────────

def _guard(st: Any) -> Any:
    return next((c for c in st.api.probe().checks if c.code == "guard"), None)


@pytest.mark.parametrize("row", RETRYING, ids=RETRY_IDS)
def test_a_retrying_run_over_a_standing_table_is_a_red_guard_naming_the_unit(tmp_path, row):
    st, _ = host_stand(tmp_path, _scene(row))
    g = _guard(st)
    assert g is not None and g.ok is False and g.note is not None and g.note.code == "failed", g
    assert tuple(str(n) for n in g.note.names) == (UNIT,), g.note


@pytest.mark.parametrize("row", [FRESH, UNREAD_COUNT], ids=["fresh", "count_unread"])
def test_a_first_run_over_a_standing_table_has_no_guard_line(tmp_path, row):
    st, _ = host_stand(tmp_path, _scene(row))
    assert _guard(st) is None


@pytest.mark.parametrize("row", RETRYING, ids=RETRY_IDS)
def test_a_retrying_run_is_a_failed_run_in_the_remarks(tmp_path, row):
    st, _ = host_stand(tmp_path / "standing", _scene(row))
    assert [r.code for r in st.remarks()] == ["guard_script_failed"]
    scene = _scene(row)
    scene.table = replace(scene.table, present=False)
    st, _ = host_stand(tmp_path / "absent", scene)
    assert [r.code for r in st.remarks()] == ["guard_failed"]


def test_a_first_run_without_the_table_is_silent_in_the_remarks(tmp_path):
    scene = _scene(FRESH)
    scene.table = replace(scene.table, present=False)
    st, _ = host_stand(tmp_path, scene)
    assert [r.code for r in st.remarks()] == []


# ── транзакция: прогон после отказа встал сам между записью строк и перевыставлением ──

def _reads(scene: Scene, first: CoreUnit, middle: CoreUnit, n: int, last: CoreUnit) -> list[CoreUnit]:
    left = [first] + [middle] * n

    def answer(name: str) -> CoreUnit:
        if name != UNIT:
            return CoreUnit("active", "enabled", "success")
        return left.pop(0) if left else last
    scene.host.reset("unit.state").answer_with("unit.state", answer)
    return left


def test_a_retry_started_by_systemd_during_the_document_is_waited_out_without_a_restart(tmp_path):
    """Предпроверка видит паузу, а после записи строк systemd сам начал попытку (по новым строкам) и она идёт
    дольше `REASSERT_WAIT_S`: перезапуска поверх неё нет, поздний `active` — «перевыставлено»."""
    scene = Scene()
    left = _reads(scene, CoreUnit("activating", "enabled", "exit-code", restarts=1),
                  CoreUnit("activating", "enabled", "success", job=True, restarts=2), REASSERT_WAIT_S // POLL_S + 3,
                  CoreUnit("active", "enabled", "success", restarts=2))
    st, _ = host_stand(tmp_path, scene)
    got = st.api.apply(env_put(ADMIN_IPS=NEW_ADMIN), link_conf(LINK_KA))
    assert got.state == "ok", got
    assert not left and _restarts(scene) == 0


def test_systemd_257_repair_in_the_pause_reads_a_first_run_and_is_a_plain_timeout(tmp_path):
    """С systemd 257 запуск обнуляет счётчик и в паузе: после «🚑» юнит — первый прогон (`activating`); исход для
    замка тот же — `timeout` без «не узнано»."""
    scene = _scene(PAUSE)
    scene.reasserts.append(refusal("link.gw_reassert", "unavailable", "closed", ""))
    scene.on("link.gw_reassert", lambda **_: _scene(FRESH, scene))
    st, _ = host_stand(tmp_path, scene)
    got = st.api.reassert("repair")
    assert (got.state, got.why) == ("timeout", ""), got
    assert st.api.unit() == "activating"


# ── узкое чтение таблицы ─────────────────────────────────────────────────────

def test_the_table_is_one_read_absent_is_not_unread(tmp_path):
    st, scene = host_stand(tmp_path)
    got = st.api.table()
    assert got.present and "input" in got.chains, got
    assert scene.ops() == ["fw.gw_table"], scene.ops()
    scene.table = replace(scene.table, present=False)
    assert st.api.table().present is False
    scene.fail("fw.gw_table")
    e = refused(st.api.table)
    assert (e.name, e.data.get("op")) == ("unavailable", "fw.gw_table"), e.data

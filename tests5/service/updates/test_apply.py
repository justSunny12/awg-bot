"""Своя установка: скачивание, сверка sha256, передача службе хоста, отказы; перезапуск службы.

Цена ошибки: агент ставит выпуск старше установленного (подпись удостоверяет подлинность, не свежесть); архив с
чужим sha256 уходит установщику; после отказа на диске остаются архив и подпись, и следующий запуск путает их со
свежими; отказ проверки подписи назван «сеть недоступна»; установка начинается, когда пользователи у второго
сервера (решения пишет он) или идёт ход резерва; установка ядра другого поколения посреди переезда профилей
обрывает его; перезапуск без паузы кворума — голосующие считают молчание сервера отказом.
"""
from __future__ import annotations

import pytest

from awgbot.agent.migration.model import MigrationState
from awgbot.agent.updates.model import Held, ReleaseRef
from awgbot.core.update.model import UpdateState
from tests5.kit import refused

from ._make import NEWER, OLDER, VERSION, accept_apply, archive_of, bare, sha_of


def _target(u, version: str = NEWER, **kw) -> ReleaseRef:
    u.p.gh.add(VERSION)
    u.p.gh.add(version, **kw)
    u.api.check()
    found = [r for r in u.api.releases() if bare(r.tag) == version]
    assert found, f"выпуска {version} нет в сохранённом списке"
    return found[0]


def test_the_archive_signature_and_sha_go_to_the_host_service(u):
    t = _target(u)
    got = accept_apply(u.p)
    u.api.apply(t)
    assert len(got) == 1, "архив не передан службе хоста"
    assert got[0].archive == archive_of("v" + NEWER), "службе хоста ушёл не тот архив"
    assert got[0].sha256 == sha_of(archive_of("v" + NEWER)) == t.sha256
    assert got[0].sig == f"DUMMY-sig-v{NEWER}", "подпись выпуска не передана"
    assert got[0].hold == "", "одиночная установка названа шагом набора"


def test_a_step_of_the_fleet_names_its_run(u):
    t = _target(u)
    got = accept_apply(u.p)
    u.api.apply(t, hold="ab12cd34")
    assert got[0].hold == "ab12cd34"


def test_a_release_without_a_signature_goes_with_an_empty_signature(u):
    t = _target(u, sig=False)
    got = accept_apply(u.p, signed=False)
    u.api.apply(t)
    assert got[0].sig == ""


def test_an_older_release_is_refused_before_the_network(u):
    # выпуск ниже установленного и ниже своей линии в сохранённый список не входит (как в 4.2.0): ссылка — как её
    # принёс бы зовущий
    t = ReleaseRef(tag="v" + OLDER, asset_url=f"https://github.com/example/r/v{OLDER}/a.tar.gz",
                   sha256=sha_of(archive_of("v" + OLDER)), sig_url=None, generation=0)
    n = len(u.p.gh.asked)
    e = refused(u.api.apply, t)
    assert (e.name, e.data["why"]) == ("failed", "older")
    assert (bare(str(e.data["installed"])), bare(str(e.data["target"]))) == (VERSION, OLDER)
    assert len(u.p.gh.asked) == n, "за выпуском старше установленного сходили в сеть"
    assert "update.apply" not in u.p.host.ops()


def test_a_sha_mismatch_is_a_fetch_failure_and_nothing_reaches_the_host_service(u):
    t = _target(u, digest="sha256:" + "0" * 64)
    e = refused(u.api.apply, t)
    assert (e.name, e.data["why"]) == ("failed", "fetch_failed")
    assert "update.apply" not in u.p.host.ops(), "архив с чужим sha256 ушёл установщику"


def test_a_download_failure_is_a_fetch_failure(u):
    t = _target(u)
    u.p.gh.down = True
    e = refused(u.api.apply, t)
    assert (e.name, e.data["why"]) == ("failed", "fetch_failed")
    assert "update.apply" not in u.p.host.ops()


@pytest.mark.parametrize("check, signed", [("bad_signature", True), ("unknown_key", True), ("sig_shape", True),
                                           ("no_sig", False), ("sha_mismatch", False), ("version_mismatch", True)])
def test_an_archive_refused_by_the_check_names_the_check_code(u, check, signed):
    t = _target(u, sig=signed)
    u.p.host.refuse("update.apply", "denied", why=check)
    e = refused(u.api.apply, t)
    assert (e.name, e.data["why"], e.data["check"]) == ("failed", "archive", check), \
        "отказ проверки подписи назван не своим кодом"
    assert e.data["signed"] is signed


def test_the_older_refusal_of_the_host_service_is_the_same_code(u):
    """Второй рубеж: служба хоста узнала понижение по самому архиву — тот же код `older`."""
    t = _target(u)
    u.p.host.refuse("update.apply", "denied", why="older")
    e = refused(u.api.apply, t)
    assert e.data["why"] in ("older", "archive")
    if e.data["why"] == "archive":
        assert e.data["check"] == "older"


def test_another_installation_in_progress_is_the_host_refusal_as_is(u):
    t = _target(u)
    u.p.host.refuse("update.apply", "busy", why="update")
    e = refused(u.api.apply, t)
    assert (e.name, e.data["via"], e.data["code"], e.data["why"]) == ("unavailable", "core", "busy", "update")


@pytest.mark.parametrize("held", [Held(why="away", peer="Beta"), Held(why="reserve_hosting", peer="Beta"),
                                  Held(why="reserve_waiting", peer="Beta", wait="journal"),
                                  Held(why="reserve_busy", peer="Beta", busy="leaving")])
def test_the_pair_holds_the_installation_and_nothing_is_fetched(u, held):
    t = _target(u)
    n = len(u.p.gh.asked)
    u.p.hold.reset("held").answer("held", held)
    e = refused(u.api.apply, t)
    assert (e.name, e.data["why"], e.data["peer"]) == ("failed", held.why, "Beta")
    if held.wait:
        assert e.data["wait"] == held.wait
    if held.busy:
        assert e.data["busy"] == held.busy
    assert len(u.p.gh.asked) == n and "update.apply" not in u.p.host.ops()


def test_a_kernel_of_another_generation_waits_for_the_running_migration(u):
    """Как в 4.2.0: мешает только поколение дальше цели идущего переезда (ниже или то же — не мешает)."""
    u.p.migration.reset("state").answer("state", MigrationState(stage="running", blocked="generation", generation=2))
    t = _target(u, gen=3)
    st = u.api.state()
    assert st.blocked is not None and (st.blocked.why, st.blocked.generation, st.blocked.release_generation) == \
        ("migration_generation", 2, 3)
    e = refused(u.api.apply, t)
    assert e.data["why"] == "migration_generation"
    assert "update.apply" not in u.p.host.ops()


def test_a_kernel_not_beyond_the_migration_target_does_not_wait(u):
    u.p.migration.reset("state").answer("state", MigrationState(stage="running", blocked="generation", generation=2))
    _target(u, gen=1)
    assert u.api.state().blocked is None


def test_a_refused_installation_leaves_no_files_behind(u, tmp_path):
    """При отказе не остаётся ни отметки, ни файла, ни подписи — ни в каталоге меток, ни рядом с базой."""
    before = {p.relative_to(tmp_path) for p in tmp_path.rglob("*") if p.is_file()}
    t = _target(u)
    u.p.host.refuse("update.apply", "denied", why="bad_signature")
    refused(u.api.apply, t)
    after = {p.relative_to(tmp_path) for p in tmp_path.rglob("*") if p.is_file()}
    left = {p for p in after - before if not p.name.startswith("agent.db")}
    assert left == set(), f"после отказа остались файлы: {sorted(map(str, left))}"


# ── итог после перезапуска ───────────────────────────────────────────────────

def test_the_new_version_tells_applied_once_after_restart(u):
    t = _target(u)
    accept_apply(u.p)
    u.api.apply(t)
    from ._make import installed_as
    installed_as(u.monkeypatch, NEWER)
    u.restart()
    u.st.start(after_listen=False)
    told = u.st.events.of("evt_softwareUpdate_applied")
    assert [e.fields["version"] for e in told] == [NEWER], "итог обновления не сказан или сказан не тот"
    from ._make import ack
    ack(u.st, "updates.result_shown", told[0])
    u.restart()
    u.st.start(after_listen=False)
    assert u.st.events.of("evt_softwareUpdate_applied") == [], "итог обновления сказан второй раз"


def test_the_old_version_after_restart_tells_not_applied(u):
    t = _target(u)
    accept_apply(u.p)
    u.api.apply(t)
    u.restart()
    u.st.start(after_listen=False)
    told = u.st.events.of("evt_softwareUpdate_not_applied")
    assert [(e.fields["version"], e.fields["installed"]) for e in told] == [(NEWER, VERSION)]
    assert u.st.events.of("evt_softwareUpdate_applied") == []


def test_a_first_failed_mark_ends_the_wait_without_not_applied(u):
    t = _target(u)
    accept_apply(u.p)
    u.api.apply(t)
    u.p.marks.put("update-first-failed", "")
    u.restart()
    u.st.start(after_listen=False)
    assert u.st.events.of("evt_softwareUpdate_not_applied") == [], \
        "первый запуск не удался — а сказано «не обновился»"
    u.restart()
    u.st.start(after_listen=False)
    assert u.st.events.of("evt_softwareUpdate_not_applied") == [], "второй старт сказал «не обновился»"


def test_no_result_is_told_without_a_pending_update(u):
    u.st.start(after_listen=False)
    assert not {k for k, _ in u.st.events.kinds()} & {"evt_softwareUpdate_applied", "evt_softwareUpdate_not_applied"}


# ── перезапуск службы кнопкой ────────────────────────────────────────────────

def test_restart_pauses_the_pair_before_ordering_the_host_service(u):
    order: list[str] = []
    u.p.restarts.reset("ahead").answer_with("ahead", lambda: order.append("pause"))
    u.p.host.answer_with("unit.restart", lambda name: order.append(f"restart:{name}"))
    u.api.restart()
    assert order == ["pause", "restart:awg-agent.service"], "перезапуск до паузы кворума"
    assert u.p.restarts.calls_of("cancelled") == []


def test_a_refused_restart_lifts_the_pause_and_refuses(u):
    u.p.host.refuse("unit.restart", "failed", why="restart", detail="DUMMY")
    e = refused(u.api.restart)
    assert (e.name, e.data["via"], e.data["op"]) == ("unavailable", "core", "unit.restart")
    assert len(u.p.restarts.calls_of("ahead")) == 1 and len(u.p.restarts.calls_of("cancelled")) == 1, \
        "приказ не принят, а пауза кворума осталась"


# ── занятость установщика ────────────────────────────────────────────────────

def test_install_tells_busy_and_the_armed_guard(u):
    assert (u.api.install().busy, u.api.install().guard) == (False, False)
    u.p.host.reset("update.state").answer("update.state", UpdateState(busy=True))
    u.p.marks.guard()
    got = u.api.install()
    assert (got.busy, got.guard) == (True, True)


def test_install_busy_unknown_is_a_refusal_not_free(u):
    u.p.host.reset("update.state").refuse("update.state", "failed", why="exit")
    e = refused(u.api.install)
    assert (e.name, e.data["via"], e.data["op"]) == ("unavailable", "core", "update.state"), \
        "не узнать занятость — прочитано как «свободен»"


def test_installed_names_the_version_and_the_release_build(u):
    u.p.gh.add(VERSION)
    u.api.check()
    got = u.api.installed()
    assert bare(got.version) == VERSION and got.digest == "sha256:" + sha_of(archive_of("v" + VERSION))
    assert got.release_build is True


def test_a_build_not_from_a_release_is_said_so(make, tmp_path):
    from ._make import ports
    p = ports(tmp_path)
    p.marks.drop("installed-digest")                     # установщик digest не клал: сборка не из выпуска
    u = make(p=p)
    got = u.api.installed()
    assert (got.digest, got.release_build) == ("", False)
    u.p.gh.add(NEWER)                                    # своей версии среди выпусков нет (как в 4.2.0: по версии)
    u.api.check()
    assert u.api.installed().release_build is False
    g = u.api.gate("v" + NEWER)
    assert g is not None and g.why == "not_release", "сборка не из выпуска ведёт набор"

"""Что видно по ответам основного модуля после стыка: «шлюз обновился» в сборке шлюза, ожидание переподключения шлюзов
после перезапуска сервера, «повторов догона больше нет», выпуск для подключения шлюза к серверу на своей сборке.

Цена ошибки: администратор не узнаёт, что шлюз встал на выпуск по команде (или узнаёт о каждой промежуточной
ступени); новый процесс сервера считает шлюзы, ещё не переподключившиеся после его перезапуска, недоступными и
фиксирует набор без них; неудачный догон повторяется бесконечно или молча перестаёт; команда подключения шлюза к
серверу на своей сборке ведёт на GitHub, где такого выпуска нет.
"""
from __future__ import annotations

from awgbot.core.update.model import Accepted

from ._make import NEWER, NEWEST, VERSION, Gw, accept_apply, bare, release_as, ports, releases_port, rider, \
    upd_ack

FAIL = {"c": "install", "d": "DUMMY installer said no"}


def _step_ref(u, version: str):
    found = [r for r in u.api.releases() if bare(r.tag) == version]
    assert found, f"выпуска {version} нет в сохранённом списке"
    return found[0]


# ── «шлюз обновился» — шаг старта сборки шлюза ───────────────────────────────

def _gateway_stepped(make, version: str = NEWER):
    u = make(role="gateway")
    u.p.gh.add(VERSION)
    u.p.gh.add(version)
    u.api.check()
    u.p.host.answer_with("update.apply", lambda archive, sig, hold, sha256: Accepted(version=version,
                                                                                    sha256=sha256, signed=True))
    u.api.apply(_step_ref(u, version), hold="ab12cd34")   # ступень по команде сервера (её ведёт `gw.upd`)
    return u


def test_a_gateway_step_to_the_command_target_tells_updated_once(make):
    u = _gateway_stepped(make)
    release_as(u.monkeypatch, NEWER)
    u.restart()
    u.st.start()
    told = u.st.events.of("evt_gateway_updated")
    assert [e.fields["version"] for e in told] == [NEWER], "шлюз встал на выпуск, а «обновился» не сказано"
    assert u.st.events.of("evt_softwareUpdate_applied") == [], "шлюз сказал итог своего обновления, как сервер"
    u.restart()
    u.st.start()
    assert u.st.events.of("evt_gateway_updated") == [], "«шлюз обновился» сказано второй раз"


def test_a_gateway_step_that_did_not_land_is_silent(make):
    """Неудачу ступени говорит сторона шлюза, ведущая команду (`gw.upd`), а не шаг старта."""
    u = _gateway_stepped(make)
    u.restart()
    u.st.start()
    assert not {k for k, _ in u.st.events.kinds()} & {"evt_gateway_updated", "evt_softwareUpdate_not_applied"}


def test_an_intermediate_gateway_step_is_silent(make):
    """Как в 4.2.0: по команде сервера к NEWEST шлюз идёт ступенью NEWER (минимум прямого прыжка) — промежуточная
    ступень молча, «обновился» — только на цели команды. Цель команды называет сторона шлюза, ведущая ступени
    (`goal`)."""
    u = make(role="gateway")
    u.p.gh.add(VERSION)
    u.p.gh.add(NEWER)
    u.p.gh.add(NEWEST, requires=NEWER)
    u.api.check()
    u.p.host.answer_with("update.apply", lambda archive, sig, hold, sha256: Accepted(version=NEWER,
                                                                                    sha256=sha256, signed=True))
    u.api.apply(_step_ref(u, NEWER), hold="ab12cd34", goal=_step_ref(u, NEWEST).tag)   # команда — к NEWEST
    release_as(u.monkeypatch, NEWER)
    u.restart()
    u.st.start()
    assert u.st.events.of("evt_gateway_updated") == [], "промежуточная ступень сказана как «шлюз обновился»"


def test_the_last_step_of_a_command_says_the_gateway_is_updated_once(make):
    """Ступень, равная цели команды, — «обновился», один раз."""
    u = make(role="gateway")
    u.p.gh.add(VERSION)
    u.p.gh.add(NEWER)
    u.api.check()
    u.p.host.answer_with("update.apply", lambda archive, sig, hold, sha256: Accepted(version=NEWER,
                                                                                    sha256=sha256, signed=True))
    ref = _step_ref(u, NEWER)
    u.api.apply(ref, hold="ab12cd34", goal=ref.tag)
    release_as(u.monkeypatch, NEWER)
    u.restart()
    u.st.start()
    assert len(u.st.events.of("evt_gateway_updated")) == 1, "цель команды поставлена — шлюз промолчал"


# ── ход ждёт переподключения шлюзов после перезапуска сервера ────────────────

def _to_server_step(make):
    u = make(Gw(1))
    u.p.gh.add(VERSION)
    u.p.gh.add(NEWER)
    u.api.fleet_start("v" + NEWER)
    u.st.tick("updates.fleet")
    s1, c1 = u.p.fleet.words("upd")[-1]
    upd_ack(u.st, s1, c1, "done", version=NEWER)
    accept_apply(u.p)
    u.st.tick("updates.fleet")                           # шаг сервера: установщик ушёл, процесс сменится
    assert "update.apply" in u.p.host.ops()
    return u


def _new_server(u):
    release_as(u.monkeypatch, NEWER)
    u.p.marks.guard(NEWER)
    u.p.host.answer("update.alive", None)
    u.p.host.answer("update.commit", None)
    u.restart()
    u.st.start()
    u.api.alive("telegram")
    u.p.marks.drop("update-guard")                       # сторож снят службой хоста по отметке жизни


def test_after_its_restart_the_server_waits_for_the_gateways_to_reconnect(make):
    u = _to_server_step(make)
    u.p.fleet.gws[1].online = False                      # шлюз ещё не переподключился к новому процессу
    _new_server(u)
    u.st.tick("updates.fleet")
    assert u.api.run().state == "running", "набор зафиксирован без шлюза, который ещё переподключается"
    plan = u.api.plan()
    assert plan.expect is not None and plan.expect.slots == [1]
    assert plan.wait is not None and plan.wait.why == "reconnect"
    assert u.p.fleet.words("upd_commit") == []
    u.p.fleet.gws[1].online = True
    rider(u.st).opened(1, NEWER)
    u.st.tick("updates.fleet")
    assert u.api.run().state == "done"
    assert [s for s, _ in u.p.fleet.words("upd_commit")] == [1], "вернувшемуся шлюзу не сказано зафиксировать"


def test_the_wait_for_reconnecting_gateways_ends_after_fifteen_minutes(make):
    u = _to_server_step(make)
    u.p.fleet.gws[1].online = False
    _new_server(u)
    u.st.tick("updates.fleet")
    assert u.api.run().state == "running"
    u.st.clock.shift(minutes=15, seconds=1)
    u.st.tick("updates.fleet")
    assert u.api.run().state == "done", "ход ждёт пропавший шлюз дольше срока"
    assert u.api.plan().expect is None


# ── «повторов больше нет» ────────────────────────────────────────────────────

def test_a_catchup_failing_past_its_retries_is_final(make):
    u = make(Gw(1, version=VERSION))
    u.p.gh.add(VERSION)
    u.p.gh.add(NEWER)
    u.api.check()
    release_as(u.monkeypatch, NEWER)                   # сервер встал на NEWER сам — шлюз следует за ним
    u.p.gh.asked.clear()
    u.restart()
    u.st.start()
    u.api.check()
    variants: list[str] = []
    for _ in range(4):
        u.st.tick("updates.fleet")
        sent = u.p.fleet.words("upd")
        assert sent, "команды вне хода не ушло"
        upd_ack(u.st, 1, sent[-1][1], "failed", version=VERSION, why=FAIL)
        u.st.tick("updates.fleet")
        variants = [e.variant for e in u.st.events.of("evt_gateway_catchup_failed")]
        u.st.clock.shift(hours=9)                        # дальше самого долгого повтора (6 ч + 40 %)
    assert variants == ["retry", "retry", "retry", "final"], "после трёх повторов не сказано «повторов больше нет»"
    step = u.api.gateway(1).step
    assert step is not None and step.final is True and step.next_at is None
    n = len(u.p.fleet.words("upd"))
    u.st.tick("updates.fleet")
    assert len(u.p.fleet.words("upd")) == n, "после последнего повтора догон идёт сам"


# ── выпуск для подключения шлюза ─────────────────────────────────────────────

def test_a_server_on_its_own_build_joins_gateways_from_its_kit(make, tmp_path):
    """Своя сборка (её версии среди выпусков нет): выпуска на GitHub для шлюза нет — версия сервера и «только из
    набора»."""
    p = ports(tmp_path)
    p.marks.drop("installed-digest")
    u = make(p=p)
    u.p.gh.add(NEWER)
    u.api.check()
    got = releases_port(u.st).for_join()
    assert got is not None and (bare(got.version), got.kit) == (VERSION, True)


def test_a_server_on_a_release_deleted_from_github_joins_gateways_from_its_kit(make):
    """Выпуска версии сервера в списке нет (удалён с GitHub), а хотфикс той же базы есть: сервер считается на сборке
    из выпуска, но скачать шлюзу нечего — версия сервера и «только из набора»."""
    u = make()
    u.p.gh.add(VERSION + ".1")
    u.api.check()
    got = releases_port(u.st).for_join()
    assert got is not None and (bare(got.version), got.kit) == (VERSION, True)

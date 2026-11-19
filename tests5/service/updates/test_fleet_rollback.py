"""Откат набора — неудачные исходы и конец отката: шлюз не вернулся (ответил `revert_failed` или молчит на
`upd_revert`), сервер откатывается один раз за ход, откат без шагов доходит до конечного `rolled_back`.

Цена ошибки: шлюз, не сумевший вернуться, записан «откачен» — администратор видит «набор откачен», а шлюз стоит
на новом выпуске с несогласованным сервером; или наоборот, после неудачного отката такт сам шлёт шлюзу команды
снова и снова, хотя правило — ничего автоматически до «🔁 Повторить»; сервер откатывается дважды (второй откат
уходит на промежуточную версию или ломает удержание); откат, которому нечего откатывать, висит в «откатывается»
и держит ход, а итоговое слово хода не приходит.
"""
from __future__ import annotations

from awgbot.core.update.model import UpdateState

from ._make import NEWER, OLDER, VERSION, Gw, accept_apply, bare, installed_as, rider, upd_ack

FAIL = {"c": "install", "d": "DUMMY installer said no"}


def _fleet(make, *gws: Gw, active: int | None = None):
    u = make(*gws, active=active)
    u.p.gh.add(OLDER)                                    # шлюз на нём — сборка из выпуска (участник догона)
    u.p.gh.add(VERSION)
    u.p.gh.add(NEWER)
    return u


def _start(u) -> str:
    run = u.api.fleet_start("v" + NEWER)
    assert run, "ход не начат"
    return run


def _step(u) -> tuple[int, dict]:
    u.st.tick("updates.fleet")
    words = u.p.fleet.words("upd")
    assert words, "шлюзу не ушло ни одной команды"
    return words[-1]


def _progress(u) -> list[str]:
    return [e.variant for e in u.st.events.of("evt_softwareUpdate_fleet_progress")]


def _to_revert_of_first(u) -> tuple[int, dict]:
    """Ход по двум шлюзам: первый обновился, второй отказал — откат шлёт первому `upd_revert`."""
    _start(u)
    s1, c1 = _step(u)
    upd_ack(u.st, s1, c1, "done", version=NEWER)
    s2, c2 = _step(u)
    assert s2 != s1
    upd_ack(u.st, s2, c2, "failed", version=VERSION, why=FAIL)
    u.st.tick("updates.fleet")
    reverts = u.p.fleet.words("upd_revert")
    assert [s for s, _ in reverts] == [s1], "откат не послал первому шлюзу `upd_revert`"
    assert u.api.run().state == "rolling_back"
    return s1, reverts[0][1]


# ── шлюз не вернулся ─────────────────────────────────────────────────────────

def test_a_gateway_answering_revert_failed_ends_the_run_rollback_failed(make):
    u = _fleet(make, Gw(1), Gw(2))
    s1, rev = _to_revert_of_first(u)
    upd_ack(u.st, s1, rev, "revert_failed", version=NEWER)
    u.st.tick("updates.fleet")
    run = u.api.run()
    assert run.state == "rollback_failed", f"шлюз не вернулся, а итог хода — {run.state!r}"
    assert run.revert_failed == [s1], "итог не называет шлюз, который не вернулся"
    assert run.revert_failed_main is False, "сервер записан не вернувшимся, хотя его шага в ходе не было"
    assert _progress(u)[-1] == "rollback_failed", "итоговое слово хода — не «откат не прошёл»"
    assert _progress(u).count("rollback_failed") == 1


def test_after_rollback_failed_no_automatic_command_goes_until_retry(make):
    """Шлюз, не вернувшийся при откате, позже выходит на связь версией ниже выпуска набора — без запрета догон ушёл
    бы сам; до «🔁 Повторить» такт ему ничего не шлёт, сколько бы ни прошло времени."""
    u = _fleet(make, Gw(1), Gw(2))
    s1, rev = _to_revert_of_first(u)
    upd_ack(u.st, s1, rev, "revert_failed", version=NEWER)
    u.st.tick("updates.fleet")
    assert u.api.run().state == "rollback_failed"
    before = len(u.p.fleet.said)
    u.p.fleet.gws[s1].version = OLDER
    again = rider(u.st).opened(s1, OLDER)
    assert list(again) == [], f"приветствию после неудачного отката ответили командами: {again!r}"
    for _ in range(4):
        u.st.clock.shift(hours=3)
        u.st.tick("updates.fleet")
    assert u.p.fleet.said[before:] == [], "после неудачного отката такт сам послал шлюзам команды до повтора"
    # повтор открыт: новый ход, и он сам шлёт шлюзам
    first = u.api.run().id
    again_run = u.api.fleet_retry()
    assert again_run and again_run != first, "после неудачного отката повтор не открыл нового хода"
    assert _progress(u).count("started") == 2


def test_a_gateway_silent_on_revert_past_the_deadline_ends_rollback_failed(make):
    u = _fleet(make, Gw(1), Gw(2))
    s1, _ = _to_revert_of_first(u)
    u.st.clock.shift(minutes=29)
    u.st.tick("updates.fleet")
    assert u.api.run().state == "rolling_back", "молчание на откат признано раньше срока ответа шлюза"
    u.st.clock.shift(minutes=2)
    u.st.tick("updates.fleet")
    run = u.api.run()
    assert run.state == "rollback_failed", f"шлюз молчит на откат дольше срока, а итог — {run.state!r}"
    assert run.revert_failed == [s1]
    step = u.api.gateway(s1).step
    assert step is not None and step.state == "revert_failed"
    assert step.error is not None and step.error.why == "gw_revert_no_answer", "у шлюза не та причина неудачи отката"
    assert _progress(u)[-1] == "rollback_failed"
    n = len(u.p.fleet.said)
    u.p.fleet.gws[s1].version = OLDER                    # ниже выпуска набора: без запрета ушёл бы догон
    rider(u.st).opened(s1, OLDER)
    u.st.clock.shift(hours=7)
    u.st.tick("updates.fleet")
    assert u.p.fleet.said[n:] == [], "молчащему шлюзу после неудачного отката снова пошли команды"


# ── сервер откатывается один раз ─────────────────────────────────────────────

def test_after_the_server_step_the_rollback_reverts_the_server_once_to_the_version_before_the_run(make):
    """Шлюз 2 не был на связи до шага сервера и вышел после него: ход шлёт ему шаг уже после сервера, шлюз отказал —
    откат с конца проходит через шаг сервера: `update.revert` уходит службе хоста ровно один раз, удержание у
    сервера одно — то, что взято при его шаге этого хода (версия до хода); сервер вернулся на неё — откат идёт к
    шлюзу 1 и кончается `rolled_back`."""
    u = _fleet(make, Gw(1), Gw(2, online=False))
    run = _start(u)
    applied = accept_apply(u.p)
    s1, c1 = _step(u)
    assert s1 == 1
    upd_ack(u.st, s1, c1, "done", version=NEWER)
    u.st.tick("updates.fleet")                           # шаг сервера
    assert len(applied) == 1 and applied[0].hold == run, "шаг сервера не встал под удержанием этого хода"
    installed_as(u.monkeypatch, NEWER)
    u.p.marks.guard(NEWER)
    u.p.host.answer("update.alive", None)
    u.p.host.answer("update.commit", None)
    u.p.host.answer("update.revert_ready", True)
    u.p.host.answer("update.revert", None)
    u.restart()
    u.st.start()
    u.api.alive("telegram")
    u.p.marks.drop("update-guard")
    u.p.fleet.gws[2].online = True
    rider(u.st).opened(2, VERSION)
    s2, c2 = _step(u)
    assert s2 == 2, "шлюз, вышедший на связь после шага сервера, не получил шага хода"
    upd_ack(u.st, s2, c2, "failed", version=VERSION, why=FAIL)
    u.st.tick("updates.fleet")
    assert u.p.host.ops().count("update.revert") == 1, "откат сервера не запущен (или запущен не один раз)"
    assert u.p.fleet.words("upd_revert") == [], "шлюз 1 откачен раньше сервера — откат не с конца"
    # прежний процесс сервера встал: версия до хода
    installed_as(u.monkeypatch, VERSION)
    u.p.host.reset("update.state").answer("update.state", UpdateState(busy=False))
    u.restart()
    u.st.start()
    u.p.fleet.gws[1].online = True
    rider(u.st).opened(1, NEWER)
    rider(u.st).opened(2, VERSION)
    u.st.tick("updates.fleet")
    reverts = u.p.fleet.words("upd_revert")
    assert [s for s, _ in reverts] == [1], "после сервера откат не дошёл до шлюза 1"
    assert bare(reverts[0][1]["to"]) == VERSION
    upd_ack(u.st, 1, reverts[0][1], "reverted", version=VERSION)
    u.st.tick("updates.fleet")
    for _ in range(3):
        u.st.clock.shift(minutes=20)
        u.st.tick("updates.fleet")
    assert u.api.run().state == "rolled_back", f"откат через шаг сервера не кончился — {u.api.run().state!r}"
    assert u.p.host.ops().count("update.revert") == 1, "сервер откачен второй раз"
    assert u.p.host.ops().count("update.apply") == 1, "откат снова ставил сервер"


# ── откат без шагов доходит до конца ─────────────────────────────────────────

def test_a_silent_first_gateway_ends_the_run_rolled_back_with_its_reason(make):
    """Первый же шлюз молчит дальше срока: откатывать нечего — ход кончается `rolled_back` (а не висит
    в «откатывается»), причина — молчание шлюза, итоговое слово — одно."""
    u = _fleet(make, Gw(1), Gw(2))
    _start(u)
    s1, _ = _step(u)
    u.st.clock.shift(minutes=31)
    u.st.tick("updates.fleet")
    u.st.tick("updates.fleet")
    run = u.api.run()
    assert run.state == "rolled_back", f"откат без шагов не дошёл до конца — {run.state!r}"
    assert run.reason is not None and run.reason.why == "gw_no_answer" and run.failed_slot == s1
    assert _progress(u).count("rolled_back") == 1, "итоговое слово отката сказано не один раз"
    assert u.p.fleet.words("upd_revert") == [], "шлюзу, не сделавшему шаг, ушёл откат"
    assert u.api.running() is False, "конченный откат держит ход идущим"


def test_a_refusing_only_gateway_ends_the_run_rolled_back_and_the_retry_is_new(make):
    u = _fleet(make, Gw(1))
    first = _start(u)
    s1, c1 = _step(u)
    upd_ack(u.st, s1, c1, "failed", version=VERSION, why=FAIL)
    u.st.tick("updates.fleet")
    u.st.tick("updates.fleet")
    run = u.api.run()
    assert run.state == "rolled_back", f"отказ единственного шлюза — ход не кончился откатом ({run.state!r})"
    assert (run.reason.why, run.reason.code) == ("gateway", "install")
    final = u.st.events.of("evt_softwareUpdate_fleet_progress")[-1]
    assert (final.variant, final.fields["reason"], final.fields["code"]) == ("rolled_back", "gateway", "install")
    assert u.api.running() is False
    again = u.api.fleet_retry()
    assert again and again != first

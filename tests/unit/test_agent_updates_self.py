"""Модуль своей установки агента (`agent/updates/self`) на подставных портах:
операции договора своей части — ответы его типами, отказы кодами; порядок
ступени (отказы над хостом → поколение → архив → пауза кворума → отметка
ожидания → установка, отметка снимается при отказе); отметка похода до запроса;
одно уведомление о версии; итог после перезапуска фактом; память выбора — у
сборки и в потоке вызова.

Цена ошибки: отметка ожидания, оставшаяся после отказа установки, — ложное
«не обновился до X» на следующем старте; отметка «уведомлён» после отправки,
а не до, — повтор уведомления при оборванной доставке; признак сбоя сети,
общий для потоков, — кнопка показывает «GitHub не ответил» по чужой проверке;
код отказа вместо причины резерва — экран не скажет, почему обновление ждёт;
операция чужой части в этом классе — второе исполнение набора рядом с его
модулем.
"""
from __future__ import annotations

import inspect
import logging
import threading

import pytest

from awgbot.agent.updates import api as updates_api
from awgbot.agent.updates import model as um
from awgbot.agent.updates.github.release import UpdateError
from awgbot.agent.updates.self import _common, install
from awgbot.agent.updates.self.ops import SelfUpdate
from awgbot.core.update.model import PrevData
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.ops import ops_of
from tests.updatesselfstand import INSTALLED, SHA, Stand, rel

pytestmark = pytest.mark.unit

OWN = {"state", "check", "mute", "restart", "apply", "tick_check", "on_start", "prev_sweep", "alive",
       "reports_put", "reports_pop", "restart_wait_put", "restart_wait_pop"}


@pytest.fixture
def st() -> Stand:
    return Stand()


def _why(call) -> str:
    with pytest.raises(ApiError) as ei:
        call()
    assert ei.value.name == "failed", ei.value
    return str(ei.value.data["why"])


def _ref(tag: str = "v5.0.0", gen: int = 0, sha: str | None = SHA) -> um.ReleaseRef:
    return um.ReleaseRef(tag=tag, asset_url=f"https://example.org/{tag}", sha256=sha, sig_url=None, generation=gen)


# ── своя часть договора ──────────────────────────────────────────────────────

def test_the_module_carries_its_own_operations_of_the_contract_and_only_them():
    """Набор, слот, переход на выпуск копии и живое сообщение хода — соседние части."""
    contract = dict(ops_of(updates_api.Api, "updates"))
    have = {n for n in contract if callable(getattr(SelfUpdate, n, None))}
    assert have == OWN, sorted(have ^ OWN)
    for name in OWN:
        want = [p for p in inspect.signature(contract[name]).parameters if p != "self"]
        got = [p for p in inspect.signature(getattr(SelfUpdate, name)).parameters if p != "self"]
        assert got == want, f"{name}: {got} вместо {want}"


# ── состояние без сети ───────────────────────────────────────────────────────

def test_the_state_is_read_without_the_network(st):
    st.db.data[_common.AVAILABLE_KEY] = "v5.0.0"
    st.db.data[_common.MUTE_KEY] = "1"
    st.db.data[_common.CHECKED_KEY] = f'{{"version": "{INSTALLED}", "at": 1700000000}}'
    st.fleet_target = rel("v5.0.0")
    got = st.built().state()
    assert got == um.UpdatesState(available="v5.0.0", target="v5.0.0", muted=True,
                                  checked=got.checked, blocked=None, skipped=[])
    assert got.checked is not None and got.checked.startswith("2023-11-1")
    assert "next_release" not in st.names()


def test_the_state_says_why_the_target_waits_and_which_releases_are_skipped(st):
    st.migration, st.target_generation = True, 1
    st.fleet_target = rel("v5.0.0", gen=2)
    st.db.data[_common.RELEASES_KEY] = (
        f'{{"installed": "{INSTALLED}", "releases": [{{"tag": "v5.0.0", "meta_bad": "DUMMY"}},'
        f' {{"tag": "v5.1.0"}}]}}')
    got = st.built().state()
    assert got.blocked == um.Blocked(why=um.GENERATION, tag="v5.0.0", generation=1, release_generation=2)
    assert got.skipped == [um.Skipped(tag="v5.0.0", why="meta_bad", detail="DUMMY"),
                           um.Skipped(tag="v5.1.0", why="no_meta")]


def test_a_mark_of_another_version_is_not_a_check_of_this_one(st):
    st.db.data[_common.CHECKED_KEY] = '{"version": "0.0.1", "at": 1700000000}'
    assert st.built().state().checked is None


# ── проверка, заглушка, такт ─────────────────────────────────────────────────

def test_a_check_answers_with_the_target_and_keeps_it(st):
    st.target = rel("v5.0.0")
    got = st.built().check()
    assert got == um.Checked(target=um.Target(tag="v5.0.0", body="notes v5.0.0"), failed=False)
    assert st.db.data[_common.AVAILABLE_KEY] == "v5.0.0", "цель записана выбором под замком"


def test_github_down_is_not_a_refusal_and_keeps_the_former_target(st):
    st.db.data[_common.AVAILABLE_KEY] = "v4.9.5"
    st.github_down = True
    assert st.built().check() == um.Checked(target=None, failed=True)
    assert st.db.data[_common.AVAILABLE_KEY] == "v4.9.5"


@pytest.mark.parametrize("on, stored", [(True, "1"), (False, "0")])
def test_mute_writes_the_former_flag(st, on, stored):
    st.built().mute(on)
    assert st.db.data[_common.MUTE_KEY] == stored


def test_the_tick_marks_the_check_before_going_out_and_announces_once(st):
    st.github_down = True
    m = st.built()
    assert m.tick_check() == um.CheckFacts(found=None, failed=True, announce=None)
    assert _common.CHECKED_KEY in st.db.data, "оборванный поход тоже в счёт"
    st.github_down, st.target = False, rel("v5.0.0")
    first = m.tick_check()
    assert first.announce == um.Target(tag="v5.0.0", body="notes v5.0.0") and first.found == first.announce
    assert st.db.data[_common.NOTIFIED_KEY] == "v5.0.0", "отметка — до отправки"
    assert m.tick_check().announce is None, "о той же версии — второй раз не говорят"


def test_muted_finds_the_target_and_does_not_announce_it(st):
    st.db.data[_common.MUTE_KEY] = "1"
    st.target = rel("v5.0.0")
    got = st.built().tick_check()
    assert got.found is not None and got.announce is None and _common.NOTIFIED_KEY not in st.db.data


def test_a_target_whose_run_rolled_back_is_marked_and_not_announced(st):
    st.target = rel("v5.0.0")
    st.fleet_run = {"tag": "v5.0.0", "state": "rolled_back"}
    assert st.built().tick_check().announce is None
    assert st.db.data[_common.NOTIFIED_KEY] == "v5.0.0"


# ── перезапуск ───────────────────────────────────────────────────────────────

def test_restart_asks_the_host_service_for_the_own_unit(st):
    st.built().restart()
    assert st.calls == [("core.restart", install.SERVICE_UNIT)]


def test_restart_on_the_guest_is_refused_before_the_host_service(st):
    st.guest = True
    assert _why(st.built().restart) == um.GUEST
    assert st.calls == []


def test_a_refusal_of_the_host_service_is_its_own(st):
    st.unit_refusal = RemoteError("failed", {"cmd": "systemctl", "tail": "DUMMY"}, via="core")
    with pytest.raises(ApiError) as ei:
        st.built().restart()
    assert type(ei.value) is ApiError and ei.value.pair() == ("failed", {"cmd": "systemctl", "tail": "DUMMY"})


# ── ступень ──────────────────────────────────────────────────────────────────

def test_a_step_goes_refusals_download_pause_mark_install(st):
    m = st.built()
    m.apply(_ref(), "a1b2c3d4")
    assert [c for c in st.names() if c != "next_release"] == [
        "refuse_if_away", "refuse_if_waiting", "download", "pause_sync", "core.apply"]
    assert st.db.data[_common.PENDING_KEY] == "v5.0.0"
    assert st.calls[-1] == ("core.apply", "a1b2c3d4", SHA)


def test_the_mark_is_set_before_the_install_and_cleared_when_it_is_refused(st):
    seen: list[str] = []
    st.install_refusal = RemoteError("denied", {"why": "sha_mismatch", "signed": False}, via="core")
    m = st.built()
    real = m.kv.set_state
    m.kv.set_state = lambda k, v: (seen.append(f"{k}={v}"), real(k, v))[1]
    with pytest.raises(ApiError) as ei:
        m.apply(_ref())
    assert ei.value.data == {"why": "sha_mismatch", "signed": False}
    assert seen == [f"{_common.PENDING_KEY}=v5.0.0", f"{_common.PENDING_KEY}="]


@pytest.mark.parametrize("away, why", [("away", um.AWAY), ("hosting", um.HOSTING)])
def test_a_pair_away_refuses_with_its_code_and_peer(st, away, why):
    st.away = away
    with pytest.raises(ApiError) as ei:
        st.built().apply(_ref())
    assert ei.value.data == {"why": why, "peer": "B"} and "download" not in st.names()


@pytest.mark.parametrize("wait", ["tail", "journal"])
def test_waiting_for_the_pair_refuses_with_what_is_awaited(st, wait):
    st.waiting = wait
    with pytest.raises(ApiError) as ei:
        st.built().apply(_ref())
    assert ei.value.data == {"why": um.WAITING, "wait": wait, "peer": "B"}


def test_a_release_beyond_the_migration_refuses_before_the_download(st):
    st.migration, st.target_generation = True, 1
    with pytest.raises(ApiError) as ei:
        st.built().apply(_ref(gen=2))
    assert ei.value.data == {"why": um.GENERATION, "tag": "v5.0.0", "generation": 1, "release_generation": 2}
    assert "download" not in st.names() and _common.PENDING_KEY not in st.db.data


def test_a_download_that_failed_leaves_no_mark(st):
    st.download_fails = True
    assert _why(lambda: st.built().apply(_ref())) == um.FETCH_FAILED
    assert _common.PENDING_KEY not in st.db.data


def test_the_guest_does_not_install(st):
    st.guest = True
    assert _why(lambda: st.built().apply(_ref())) == um.GUEST
    assert st.calls == []


def test_a_step_without_a_checked_sha_does_not_reach_the_host_service(st):
    assert _why(lambda: st.built().apply(_ref(sha=None))) == um.FETCH_FAILED
    assert "core.apply" not in st.names() and st.db.data[_common.PENDING_KEY] == ""


def test_the_legacy_step_installs_through_the_package_and_clears_the_mark_on_any_failure(st):
    m = st.built()
    m.apply_update(rel("v5.0.0"), hold="c0ffee11")
    assert st.calls[-1] == ("apply", "c0ffee11", SHA) and st.db.data[_common.PENDING_KEY] == "v5.0.0"
    st.download_fails = True
    st.db.data[_common.PENDING_KEY] = ""
    with pytest.raises(UpdateError):
        m.apply_update(rel("v5.0.0"))
    assert st.db.data[_common.PENDING_KEY] == ""


# ── старт ────────────────────────────────────────────────────────────────────

def test_the_start_adopts_the_digest_then_says_the_own_result_once(st):
    st.db.data[_common.PENDING_KEY] = f"v{INSTALLED}"
    m = st.built()
    got = m.on_start()
    assert got.applied == um.Applied(tag=f"v{INSTALLED}", ok=True, installed=INSTALLED, changes="changes", how="own")
    assert got.fleet == um.FleetOut(send=[], server="", step=None, facts=[], live=False, final=False)
    assert st.names().index("adopt_installed_digest") < st.names().index("applied_note")
    assert m.on_start().applied is None, "итог — один раз"


def test_a_start_that_did_not_reach_the_target_says_so_without_the_changes(st):
    st.db.data[_common.PENDING_KEY] = "v9.9.9"
    got = st.built().on_start().applied
    assert got == um.Applied(tag="v9.9.9", ok=False, installed=INSTALLED, changes="", how="own")
    assert "release_body" not in st.names()


@pytest.mark.parametrize("note, how", [(None, None), (object(), "command")])
def test_the_role_answer_after_the_restart_is_kept(st, note, how):
    """Шаг набора: живое сообщение хода (молчать) или строка по команде сервера."""
    st.db.data[_common.PENDING_KEY] = f"v{INSTALLED}"
    st.note = note
    got = st.built().on_start().applied
    assert (got.how if got else None) == how and "release_body" not in st.names()


def test_the_start_takes_the_fleet_tick_from_its_port(st):
    out = um.FleetOut(send=[], server="revert", step=None, facts=[], live=True, final=False)

    class Fleet:
        def on_start(self):
            return out
    st.fleet = Fleet()
    assert st.built().on_start().fleet is out


# ── уборка снимка, жизнь, окна ───────────────────────────────────────────────

def test_the_sweep_answers_dropped_with_the_version(st):
    st.sweep_answer = PrevData(state="dropped", version="4.8.0", until=0)
    assert st.built().prev_sweep() == um.PrevSwept(dropped=True, version="4.8.0")


@pytest.mark.parametrize("state", ["none", "pending", "kept", "busy"])
def test_the_sweep_is_quiet_unless_dropped(st, state):
    st.sweep_answer = PrevData(state=state, version="4.8.0", until=0)
    assert st.built().prev_sweep() == um.PrevSwept(dropped=False, version="")


@pytest.mark.parametrize("version, fields", [("v4.8.0", {"version": "4.8.0"}), ("", {})])
def test_a_dropped_snapshot_is_said_by_the_operation_itself(st, tmp_path, version, fields):
    """Такт по договору (мимо прежнего такта планировщика) говорит то же: одно событие без звука."""
    from awgbot.proto import events as ev
    from tests import eventkit
    q = eventkit.queue_at(tmp_path / "ev.db")
    mod = SelfUpdate(st.kernel, clock=st.built().clock, ports=st.built().p, events=q)
    st.sweep_answer = PrevData(state="dropped", version=version, until=0)
    assert mod.prev_sweep().dropped is True
    assert [(e.kind, e.fields) for e in eventkit.queued(q)] == [(ev.evt_softwareUpdate_prev_data_dropped, fields)]
    st.sweep_answer = PrevData(state="kept", version="4.8.0", until=1)
    mod.prev_sweep()
    assert len(eventkit.queued(q)) == 1, "снимок не убран — молчание"


def test_a_sweep_refused_by_the_host_service_goes_to_the_log(st, caplog):
    st.sweep_answer = UpdateError("DUMMY")
    with caplog.at_level(logging.WARNING, logger="awgbot.selfupdate"):
        assert st.built().prev_sweep().dropped is False
    assert [r for r in caplog.records if r.name == "awgbot.selfupdate" and "DUMMY" in r.getMessage()]


@pytest.mark.parametrize("answer", [True, False])
def test_alive_is_the_mark_of_the_installer(st, answer):
    st.alive_answer = answer
    assert st.built().alive("DUMMY") is answer
    assert st.calls == [("mark_alive", "DUMMY")]


def test_report_windows_keep_the_last_twenty_without_repeats_and_go_at_once(st):
    m = st.built()
    for i in range(1, 25):
        m.reports_put(-100, i)
    m.reports_put(-100, 24)
    got = m.reports_pop()
    assert [r.message for r in got] == list(range(5, 25)) and got[0] == um.MessageRef(chat=-100, message=5)
    assert m.reports_pop() == []


def test_the_restart_message_is_taken_once(st):
    m = st.built()
    assert m.restart_wait_pop() is None
    m.restart_wait_put(7, 42)
    assert m.restart_wait_pop() == um.MessageRef(chat=7, message=42)
    assert m.restart_wait_pop() is None
    st.db.data[_common.RESTART_WAIT_KEY] = "junk"
    assert m.restart_wait_pop() is None and st.db.data[_common.RESTART_WAIT_KEY] == ""


# ── память выбора ────────────────────────────────────────────────────────────

def test_two_builds_over_one_memory_see_one_choice(st):
    """Признак «выбор решал под замком» пишет один модуль, читает другой — у одного
    экземпляра прежнего слоя память одна, сколько бы раз модуль ни собрался."""
    st.target = rel("v5.0.0")
    first = st.built()
    second = SelfUpdate(st.kernel, clock=first.clock, ports=first.p)
    first.next()
    assert getattr(second.p.live.tl, "decided", None) is True


def test_a_network_failure_belongs_to_the_thread_that_saw_it(st):
    m = st.built()
    st.github_down = True
    m.next()
    seen: list[object] = []
    t = threading.Thread(target=lambda: seen.append(getattr(m.p.live.tl, "failed", "unset")))
    t.start()
    t.join(10)
    assert m.p.live.tl.failed is True and seen == ["unset"]


def test_the_lock_is_one_per_process():
    from awgbot.domain.selfupdate import cache
    assert cache._LOCK is _common.LOCK


def test_install_refusal_codes_are_words_free():
    """Отказ тела установки — код и исходный отказ; слов для человека в нём нет."""
    e = install.Refused("remote", "apply", RemoteError("busy", {"why": "update"}, via="core"))
    assert e.args == ("remote",) and e.what == "apply"

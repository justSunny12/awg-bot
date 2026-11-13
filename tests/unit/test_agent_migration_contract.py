"""Операции договора модуля переезда (`migration.Api`) на настоящих телах и подставных
соседях: каждая отвечает типом договора, который переносит провод, — переводом того,
что тело отвечает прежнему слою; отказы с кодом в договоре — кодами, до тела и в том
же порядке, что у тела; прежние ответы при этом не меняются.

Цена ошибки: ответ не типом договора — команда терминала падает на кодеке там, где
экран прежнего слоя работает; код отказа, проверенный не в том порядке, что у тела, —
администратор чинит не то (поднимает интерфейс, когда мешает резерв); отказ, проверенный
после тела, — интерфейс поднят или двойники рождены, а ответ — отказ; адресат «переехал»
по владельцу вместо держателя — слово уходит не тому, у кого конфиг.
"""
from __future__ import annotations

import dataclasses

import pytest

from awgbot.agent.kernel.transit import ServiceError
from awgbot.agent.migration import _common
from awgbot.agent.migration import _exits
from awgbot.agent.migration import api as migration_api
from awgbot.agent.migration import model as mm
from awgbot.agent.migration.ops import IfaceFailed, Migration, ScriptFailed, ServiceErrorMigration
from awgbot.proto.codec import MethodCodec
from awgbot.proto.errors import ApiError
from awgbot.proto.ops import ops_of
from tests.migrationstand import NEW_IF, Stand

pytestmark = pytest.mark.unit

OPS = ops_of(migration_api.Api, "migration")


@pytest.fixture
def st(tmp_path):
    s = Stand(tmp_path / "m.db")
    yield s
    s.close()


def _wire(op: str, value):
    """Ответ операции туда и обратно через кодек её договора."""
    codec = MethodCodec(OPS[op], owner="migration")
    return codec.decode_result(codec.encode_result(value))


def _same(op: str, value):
    assert _wire(op, value) == value, op
    return value


def _joined(names: list[mm.DeviceName]) -> list[str]:
    """Имена договора так, как их строит прежнему слою тело."""
    return _exits.joined([(n.profile, n.device) for n in names])


def _why(e: pytest.ExceptionInfo[ApiError]) -> str:
    assert e.value.name == "failed", e.value
    return str(e.value.data["why"])


def _running_cohort(st: Stand):
    """Профиль 1 — два живых устройства, профиль 2 — одно; переезд включён, у двойников
    `a` и `c` было рукопожатие."""
    a, b = st.device(1, "a", seen_days=1), st.device(1, "b", seen_days=2)
    c = st.device(2, "c", seen_days=1)
    st.mig._start()
    st.twin_of(a.id).last_handshake = 1_800_000_000
    st.twin_of(c.id).last_handshake = 1_800_000_100
    return a, b, c


class _Reserve:
    """Резерв, который отказывает словами: пользователи у второго сервера или его здесь."""

    def __init__(self, away: bool) -> None:
        self._away = away

    def refuse_if_away(self) -> None:
        raise ServiceError("DUMMY")

    def away(self) -> bool:
        return self._away

    def peer(self) -> str:
        return "DUMMY-peer"

    def refusal(self, error: BaseException) -> BaseException | None:
        return None


# ── исполнитель по договору ──────────────────────────────────────────────────

def test_the_module_serves_the_contract_with_the_same_signatures():
    from awgbot.proto.ops import same_signature
    for name, fn in OPS.items():
        same_signature(f"migration.{name}", fn, getattr(Migration, name))


# ── состояние ────────────────────────────────────────────────────────────────

def test_the_state_follows_the_stage_and_the_block_agrees_with_the_words(st):
    st.w.available = False
    got = _same("state", st.mig.state())
    assert got == mm.MigrationState(stage="off", blocked=None) and st.mig.blocked_reason() == ""
    st.w.available = True
    got = _same("state", st.mig.state())
    assert (got.stage, got.blocked) == ("prepared", "prepared") and st.mig.blocked_reason() != ""
    st.plant(_common.STATE_KEY, _common.STATE_RUNNING)
    got = _same("state", st.mig.state())
    assert (got.stage, got.blocked, got.generation) == ("running", "running", None)
    st.w.target, st.w.applied = 3, 2
    got = _same("state", st.mig.state())
    assert (got.blocked, got.generation) == ("generation", 3)
    st.plant(_common.RESTART_KEY, NEW_IF)
    assert _same("state", st.mig.state()).restart == NEW_IF


def test_the_state_reads_the_running_question_through_the_hooks(st):
    """Подмена «идёт ли переезд» на экземпляре прежнего слоя видна и договору."""
    st.plant(_common.STATE_KEY, _common.STATE_RUNNING)
    st.w.running = False
    assert st.mig.state().stage == "prepared"


# ── прогресс и обзор ─────────────────────────────────────────────────────────

def test_progress_counts_a_profile_only_when_all_its_live_devices_moved(st):
    _running_cohort(st)
    got = _same("progress", st.mig.progress())
    assert got == mm.Progress(profiles_done=1, profiles_total=2, devices_done=2, devices_total=3, complete=False)


def test_an_empty_cohort_is_complete(st):
    assert _same("progress", st.mig.progress()) == mm.Progress(0, 0, 0, 0, complete=True)


def test_pending_names_who_is_left(st):
    _running_cohort(st)
    got = _same("pending", st.mig.pending())
    assert [(p.profile, p.device) for p in got] == st.mig._pending() == [("p1", "b")]


def test_overview_names_what_changes_and_the_profiles(st):
    _running_cohort(st)
    got = _same("overview", st.mig.overview())
    assert got.port == mm.Change(was="51820", now="51821")
    assert got.subnet == mm.Change(was="10.8.1.0/24", now="10.9.1.0/24")
    assert got.generation is None, "поколение не меняется — значит неизвестно"
    assert sorted((r.profile, r.moved, r.live) for r in got.rows) == [(1, 1, 2), (2, 1, 1)]
    st.w.target, st.w.applied = 2, 1
    assert st.mig.overview().generation == mm.Change(was="1", now="2")


def test_overview_without_the_second_interface_knows_nothing(st):
    st.w.available = False
    assert _same("overview", st.mig.overview()) == mm.Overview(port=None, subnet=None, generation=None, rows=[])


def test_profile_devices_tell_moved_and_last_seen(st):
    a, b, _c = _running_cohort(st)
    got = _same("profile_devices", st.mig.profile_devices(1))
    assert sorted((r.device, r.moved, r.seen) for r in got) == sorted(
        [(a.id, True, 1_800_000_000), (b.id, False, b.last_handshake)])


@pytest.mark.parametrize("profile, want", [(1, (1, 2, 4)), (2, (1, 1, 2)), (9, (0, 0, 0))])
def test_profile_progress_counts_one_profile(st, profile, want):
    """Переехало, живых в составе и всего видимых — те же три числа, что у прежнего слоя
    (видимые здесь — обе строки пары: подставной слой фильтра видимости не знает)."""
    _running_cohort(st)
    got = _same("profile_progress", st.mig.profile_progress(profile))
    assert got == mm.ProfileProgress(*want) and (got.moved, got.live, got.visible) == st.mig._profile_progress(profile)


def test_the_previews_are_those_of_the_previous_layer(st):
    st.device(1, "a", seen_days=1)
    st.device(2, "b", seen_days=30)
    got = _same("start_preview", st.mig.start_preview())
    assert (got.profiles, got.devices, got.create) == st.mig._start_preview() == (1, 1, 2)
    st.mig._start()
    got = _same("finish_preview", st.mig.finish_preview())
    pairs, dropped, twinless = st.mig._finish_preview()
    assert got.dropped == [mm.DeviceName(profile="p1", device="a"), mm.DeviceName(profile="p2", device="b")]
    assert (got.pairs, _joined(got.dropped), _joined(got.twinless)) == (pairs, dropped, twinless) and pairs == 2


def test_moved_devices_and_orphans_are_device_ids(st):
    a, _b, c = _running_cohort(st)
    moved = sorted(_same("moved_devices", st.mig.moved_devices()))
    assert moved == sorted([st.twin_of(a.id).id, st.twin_of(c.id).id])
    assert _same("orphans", st.mig.orphans()) == [], "пока переезд идёт, сирот нет"
    st.mig._cancel()
    assert sorted(_same("orphans", st.mig.orphans())) == moved


# ── действия ─────────────────────────────────────────────────────────────────

def test_prepare_answers_the_interface_its_port_and_prefix(st):
    st.w.available = False
    got = _same("prepare", st.mig.prepare(None, ""))
    assert got == mm.Prepared(interface=NEW_IF, port=51821, subnet_prefix="10.9.1")
    assert ("define", NEW_IF, "10.9.1", None) in st.w.calls


def test_start_answers_the_cohort_and_a_repeat_completes_it(st):
    st.device(1, "a", seen_days=1)
    st.device(2, "b", seen_days=30)
    got = _same("start", st.mig.start())
    assert got == mm.Started(started=True, born=2, already=0, devices=1, profiles=1, failed=[])
    again = st.mig.start()
    assert (again.born, again.already) == (0, 2)


def test_start_with_nothing_born_answers_not_started(st):
    st.device(1, "a")
    st.w.refuse_add = True
    got = _same("start", st.mig.start())
    assert got.started is False and got.failed == [mm.DeviceName(profile="p1", device="a")]
    assert st.key(_common.STATE_KEY) is None


def test_who_got_no_twin_is_named_by_profile_and_device_as_the_previous_layer_shows_them(st):
    """Пары договора — те же имена, что строки прежнего слоя; профиля нет — «?», как там."""
    st.device(1, "a")
    st.device(2, "b")
    del st.w.clients[2]
    st.w.refuse_add = True
    got = st.mig.start()
    previous = st.mig._start().failed
    assert got.failed == [mm.DeviceName(profile="p1", device="a"), mm.DeviceName(profile="?", device="b")]
    assert _joined(got.failed) == previous


def test_cancel_answers_how_many_moved(st):
    _running_cohort(st)
    assert _same("cancel", st.mig.cancel()) == 2 and st.key(_common.STATE_KEY) == _common.STATE_OFF


def test_finish_answers_pairs_and_who_was_not_closed(st):
    a = st.device(1, "a")
    st.mig._start()
    st.twin_of(a.id).last_handshake = 1
    assert _same("finish", st.mig.finish()) == mm.Finished(pairs=1, dropped=[], failed=[])
    assert st.key(_common.PROMOTED_KEY) == NEW_IF


def test_finish_that_could_not_close_a_pair_names_it_and_keeps_the_lever(st):
    st.device(1, "a")
    st.mig._start()
    st.w.refuse_remove = True
    got = _same("finish", st.mig.finish())
    assert got.pairs == 0 and st.key(_common.STATE_KEY) == _common.STATE_RUNNING
    assert got.failed == [mm.DeviceName(profile="p1", device="a")] and got.dropped == got.failed
    assert (_joined(got.dropped), _joined(got.failed)) == st.mig._finish()[1:], "прежний слой — те же имена строками"


def test_finish_names_whose_twin_was_not_born_as_not_closed(st):
    """Двойник, не родившийся на завершении, — в «не закрыты»: повтор завершения его доберёт."""
    st.device(1, "a")
    st.plant(_common.STATE_KEY, _common.STATE_RUNNING)
    st.w.refuse_add = True
    got = _same("finish", st.mig.finish())
    assert got == mm.Finished(pairs=0, dropped=[], failed=[mm.DeviceName(profile="p1", device="a")])
    assert st.key(_common.STATE_KEY) == _common.STATE_RUNNING


def test_dedup_twins_restart_done_and_promoted_pop_answer_both_layers(st):
    assert _same("dedup_twins", st.mig.dedup_twins()) == 0
    st.plant(_common.RESTART_KEY, NEW_IF)
    st.plant(_common.PROMOTED_KEY, NEW_IF)
    assert st.mig.restart_done() is None and st.key(_common.RESTART_KEY) == ""
    assert _same("promoted_pop", st.mig.promoted_pop()) == NEW_IF and st.mig.promoted_pop() == ""


# ── соседям и такту ──────────────────────────────────────────────────────────

def test_watch_tells_who_moved_once_then_readiness_once(st):
    a = st.device(1, "a", seen_days=1)
    st.mig._start()
    twin = st.twin_of(a.id)
    st.w.dump = [{"public_key": twin.public_key, "last_handshake": 1_800_000_000}]
    got = _same("watch", st.mig.watch())
    assert got.moved == [mm.Moved(profile=1, device="a")]
    assert got.ready == mm.Progress(1, 1, 1, 1, complete=True) and st.key(_common.READY_ANNOUNCED) == "1"
    assert _same("watch", st.mig.watch()) == mm.WatchFacts(moved=[], ready=None), "второй такт сказал повторно"


def test_the_moved_word_goes_to_the_profile_holding_the_config(st):
    st.plant(_common.STATE_KEY, _common.STATE_RUNNING)
    own = st.mig._birth_twin(st.device(1, "a"))
    lent = st.mig._birth_twin(st.device(1, "b"))
    row = st.w.devices[lent]
    row.friend_status, row.friend_tg_id, row.holder_client_id = "active", 555, 4
    assert _same("greeting", st.mig.greeting(own)) == mm.Moved(profile=1, device="a")
    assert st.mig.greeting(lent) == mm.Moved(profile=4, device="b")
    st.w.clients[1].tg_id = None
    assert _same("greeting", st.mig.greeting(own)) is None, "профилю без Telegram некому сказать"
    assert st.mig.greeting(999) is None, "устройства нет — говорить не о чем"


def test_watch_tells_the_holder_too(st):
    st.plant(_common.STATE_KEY, _common.STATE_RUNNING)
    row = st.w.devices[st.mig._birth_twin(st.device(1, "b"))]
    row.friend_status, row.friend_tg_id, row.holder_client_id = "active", 555, 4
    st.w.dump = [{"public_key": row.public_key, "last_handshake": 1_800_000_000}]
    assert st.mig.watch().moved == [mm.Moved(profile=4, device="b")]


def test_birth_twin_by_device_id_answers_the_twin(st):
    dev = st.device(1, "a")
    twin = _same("birth_twin", st.mig.birth_twin(dev.id))
    assert st.w.devices[twin].twin_of == dev.id and st.mig.birth_twin(dev.id) == twin


# ── отказы кодами ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("op", ["prepare", "start", "cancel", "finish"])
@pytest.mark.parametrize("away, why", [(True, mm.AWAY), (False, mm.HOSTING)])
def test_the_reserve_refuses_with_its_code_before_the_body(st, op, away, why):
    st.device(1, "a")
    mig = Migration(st.kernel, clock=st.clock, ports=dataclasses.replace(st.ports, reserve=_Reserve(away)))
    call = (lambda: mig.prepare(None, "")) if op == "prepare" else getattr(mig, op)
    with pytest.raises(ApiError) as e:
        call()
    assert _why(e) == why and st.w.calls == [], "тело тронуто после отказа резерва"


@pytest.mark.parametrize("setup, blocked", [("prepared", "prepared"), ("running", "running"),
                                            ("generation", "generation")])
def test_prepare_refuses_while_the_migration_cannot_be_made(st, setup, blocked):
    if setup != "prepared":
        st.plant(_common.STATE_KEY, _common.STATE_RUNNING)
    if setup == "generation":
        st.w.target, st.w.applied = 2, 1
    with pytest.raises(ApiError) as e:
        st.mig.prepare(None, "")
    assert _why(e) == mm.BLOCKED and e.value.data["blocked"] == blocked
    assert all(c[0] != "define" for c in st.w.calls)


@pytest.mark.parametrize("port", [0, 65536])
def test_prepare_refuses_a_port_out_of_range(st, port):
    st.w.available = False
    with pytest.raises(ApiError) as e:
        st.mig.prepare(port, "")
    assert _why(e) == mm.PORT and all(c[0] != "define" for c in st.w.calls)


def test_prepare_refuses_when_no_subnet_is_free(st, monkeypatch):
    st.w.available = False
    taken = "".join(f"Address = 10.{8 + i}.1.1/24\n" for i in range(11))
    monkeypatch.setattr(st.host, "conf_texts", lambda conf_dir: taken)
    with pytest.raises(ApiError) as e:
        st.mig.prepare(None, "")
    assert _why(e) == mm.SUBNET and all(c[0] != "define" for c in st.w.calls)
    assert st.mig.prepare(None, "10.20.1").subnet_prefix == "10.20.1", "названная подсеть не ищется"


def test_no_free_interface_name_is_not_reported_as_the_subnet(st, monkeypatch):
    """Имя тело ищет раньше подсети: нет ни имени, ни подсети — отказ об имени."""
    st.w.available = False
    monkeypatch.setattr(st.host, "conf_names", lambda conf_dir: {f"awg{i}" for i in range(10)})
    monkeypatch.setattr(st.host, "conf_texts", lambda conf_dir: "".join(f"10.{8 + i}.1." for i in range(11)))
    with pytest.raises(ApiError) as e:
        st.mig.prepare(None, "")
    assert _why(e) == mm.NO_NAME and e.value.data == {"why": mm.NO_NAME}
    with pytest.raises(ServiceErrorMigration):
        st.mig._prepare()                                # прежний слой — прежним отказом


@pytest.mark.parametrize("refusal, detail", [
    (ScriptFailed("\n".join(f"line{i}" for i in range(8))), "\n".join(f"line{i}" for i in range(3, 8))),
    (IfaceFailed("DUMMY-host-refused"), "DUMMY-host-refused"),
])
def test_an_interface_that_did_not_come_up_is_the_script_code(st, monkeypatch, refusal, detail):
    def refuse(iface, prefix, port):
        raise refusal
    st.w.available = False
    monkeypatch.setattr(st.host, "define", refuse)
    with pytest.raises(ApiError) as e:
        st.mig.prepare(None, "")
    assert _why(e) == mm.SCRIPT and e.value.data["detail"] == detail
    with pytest.raises(ServiceErrorMigration):
        st.mig._prepare()                                # прежний слой — прежним отказом


def test_start_without_the_second_interface_is_not_prepared(st):
    st.device(1, "a")
    st.w.available = False
    with pytest.raises(ApiError) as e:
        st.mig.start()
    assert _why(e) == mm.NOT_PREPARED and all(c[0] != "dns_start" for c in st.w.calls)


def test_a_generation_migration_is_not_cancelled(st):
    _running_cohort(st)
    st.w.target, st.w.applied = 2, 1
    with pytest.raises(ApiError) as e:
        st.mig.cancel()
    assert _why(e) == mm.BLOCKED and e.value.data["blocked"] == "generation"
    assert st.key(_common.STATE_KEY) == _common.STATE_RUNNING
    assert st.mig._cancel() == 2, "прежний слой отменяет как прежде"


def test_finish_while_not_running_is_refused_before_the_body(st):
    st.device(1, "a")
    with pytest.raises(ApiError) as e:
        st.mig.finish()
    assert _why(e) == mm.NOT_RUNNING and all(c[0] not in ("remove", "create") for c in st.w.calls)


def test_birth_twin_of_no_device_is_refused(st):
    with pytest.raises(ApiError) as e:
        st.mig.birth_twin(999)
    assert _why(e) == mm.NO_DEVICE

"""Операции договора модуля копий (`agent/backups/api.py`) на телах модуля: каждая отвечает
типом договора и проходит провод туда и обратно; каждый отказ — `failed{why}` кодом договора;
операции, собранные из тел (раздел, файл копии, подготовка и запуск восстановления, такты
копий), идут шагами прежнего пути и в том же порядке; фраза не выходит ни ответом, ни отказом.

Цена ошибки: ответ не по договору — клиент договора падает на разборе, а прежний слой ничего
не замечает; отказ без кода — край рисует «внутренняя ошибка» вместо причины; файл копии по
имени с путём — чтение любого файла хоста через операцию копий; запуск без подготовки или
повторный — второе восстановление поверх идущего; такт, закрывший месяц до доставки, —
месячная копия пропала молча.
"""
from __future__ import annotations

import json
import os
from datetime import timedelta

import pytest

from awgbot.agent.backups import _events, _restore, _spy, _wait
from awgbot.agent.backups import api as backups_api
from awgbot.agent.backups import model as bm
from awgbot.agent.backups._accept import Verdict
from awgbot.agent.kernel.transit import ServiceError
from awgbot.proto.codec import MethodCodec
from awgbot.proto.errors import ApiError
from awgbot.proto.ops import ops_of
from tests.backupsstand import MAGIC, Account, Gw, Stand

pytestmark = pytest.mark.unit

PHRASE = "DUMMY-phrase-of-the-copies"
OPS = ops_of(backups_api.Api, "backups")


@pytest.fixture()
def st(tmp_path):
    s = Stand(tmp_path)
    yield s
    s.close()


def _rt(op: str, value):
    """Ответ проходит провод туда и обратно без потерь."""
    mc = MethodCodec(OPS[op], owner="backups")
    assert mc.decode_result(mc.encode_result(value)) == value, (op, value)
    return value


def _why(call) -> dict:
    with pytest.raises(ApiError) as e:
        call()
    assert e.value.name == "failed", e.value
    return dict(e.value.data)


def _blob(st: Stand, label: dict) -> bytes:
    return st.bk.p.crypt.encrypt(json.dumps(label).encode(), {"passphrase": PHRASE})


def _fd(st: Stand, raw: bytes) -> int:
    p = st.root / "incoming.bin"
    p.write_bytes(raw)
    return os.open(p, os.O_RDONLY)


# ── раздел копий ─────────────────────────────────────────────────────────────

def test_the_state_is_the_section_in_contract_types(st):
    st.bk.phrase_set(PHRASE)
    st.w.gateways[1] = Gw(1, "awglink1", "DUMMY", "pi")
    st.w.gateways[2] = Gw(2, "awglink2")
    st.w.seen[1], st.w.keep[1], st.w.caps[1] = "2026-11-11T10:00:00+03:00", {"at": "2026-11-11T09:00:00"}, ["keep1"]
    st.bk.month_done("2026-10")
    st.bk.event_mark("host")
    got = _rt("state", st.bk.state())
    assert got.encryption is True and got.channel == "telegram" and got.has_slots is True
    assert got.last_month == "2026-10" and got.event_at == "2026-11-11T12:00:00+03:00" and got.busy is None
    assert [(r.slot, r.state, r.seen, r.keep_at) for r in got.slots] == [
        (1, "offline", "2026-11-11T10:00:00+03:00", "2026-11-11T09:00:00+03:00"), (2, "waiting", None, None)]


@pytest.mark.parametrize("world, busy", [
    ({"joining": (3, "DUMMY")}, bm.Busy(kind="join", slot=3, name="DUMMY")),
    ({"invite": True}, bm.Busy(kind="pair", slot=None, name="")),
    ({"rekeying": {2}}, bm.Busy(kind="rekey", slot=2, name="gw2")),
])
def test_who_holds_the_copy_is_named_by_kind(st, world, busy):
    st.w.gateways[2] = Gw(2, "awglink2")
    for k, v in world.items():
        setattr(st.w, k, v)
    assert _rt("state", st.bk.state()).busy == busy


def test_an_empty_section_answers_too(st):
    got = _rt("state", st.bk.state())
    assert (got.encryption, got.has_slots, got.last_month, got.slots, got.busy, got.event_at) == \
        (False, False, "", [], None, None)


# ── файл копии ───────────────────────────────────────────────────────────────

def test_a_made_copy_opens_by_its_name(st):
    st.bk.phrase_set(PHRASE)
    made = st.bk.make()
    fd = st.bk.open(made.names[0])
    try:
        got = os.read(fd, 1 << 20)
    finally:
        os.close(fd)
    assert got == (st.root / "backups" / made.names[0]).read_bytes() and got.startswith(MAGIC)


@pytest.mark.parametrize("name", [
    "../state.db", "awg-bot-backup-main-1.tgz.enc/../../state.db", "sub/awg-bot-backup-main-1.tgz.enc",
    "/etc/awg-bot-backup-main-1.tgz.enc", ".awg-bot-backup-main-1.tgz.enc", "notes.txt",
    "awg-bot-backup-main-missing.tgz.enc", "restore/pending-aaaaaaaaaaaa.bin",
])
def test_only_a_copy_name_of_the_folder_opens(st, name):
    st.bk.phrase_set(PHRASE)
    st.bk.make()
    (st.root / "backups" / ".awg-bot-backup-main-1.tgz.enc").write_bytes(b"DUMMY")
    assert _why(lambda: st.bk.open(name)) == {"why": bm.NO_FILE}


def test_a_link_named_like_a_copy_does_not_open(st):
    (st.root / "backups").mkdir()
    (st.root / "secret").write_bytes(b"DUMMY-secret")
    os.symlink(st.root / "secret", st.root / "backups" / "awg-bot-backup-main-link.tgz.enc")
    assert _why(lambda: st.bk.open("awg-bot-backup-main-link.tgz.enc")) == {"why": bm.NO_FILE}


# ── фраза и копия кнопкой ────────────────────────────────────────────────────

def test_a_short_phrase_is_refused_by_code_and_not_echoed(st):
    with pytest.raises(ApiError) as e:
        st.bk.phrase_set("DUMMY")
    assert e.value.name == "failed" and dict(e.value.data) == {"why": bm.SHORT}
    assert "DUMMY" not in repr(e.value) + repr(e.value.__cause__) + repr(e.value.__context__)
    assert st.bk.phrase_set(f"  {PHRASE}  ") is None and st.bk.encryption_enabled()


def test_the_guest_instance_neither_sets_the_phrase_nor_makes_a_copy(st):
    st.w.guest = True
    assert _why(lambda: st.bk.phrase_set(PHRASE)) == {"why": bm.GUEST}
    assert _why(lambda: st.bk.make()) == {"why": bm.GUEST}
    assert not st.bk.encryption_enabled()


def test_a_copy_without_the_phrase_is_refused_and_leaves_no_file(st):
    assert _why(lambda: st.bk.make()) == {"why": bm.NO_PHRASE}
    assert not (st.root / "backups").exists() or not list((st.root / "backups").iterdir())


def test_the_made_copy_names_its_files_and_its_caption(st):
    st.bk.phrase_set(PHRASE)
    st.w.gateways[1] = Gw(1, "awglink1", "DUMMY", "pi")
    st.w.seen[1], st.w.keep[1] = "2026-11-10T08:00:00+03:00", {"at": "2026-11-09T08:00:00+03:00"}
    st.w.snapshot = lambda path: (_ for _ in ()).throw(OSError("DUMMY"))
    made = _rt("make", st.bk.make())
    assert made.partial is True and made.made_at == "2026-11-11T12:00:00+03:00"
    assert [n for n in os.listdir(st.root / "backups")] == made.names and "/" not in made.names[0]
    ref = bm.GatewayRef(slot=1, name="pi", label="DUMMY")
    assert made.caption == bm.Caption(gateways=[ref], offline=[bm.Offline(
        gateway=ref, seen="2026-11-10T08:00:00+03:00", keep_at="2026-11-09T08:00:00+03:00")], why=[])


# ── осмотр присланной копии ──────────────────────────────────────────────────

def test_the_inspect_refusals_before_the_label_are_codes(st):
    cases = [(b"\x1f\x8bDUMMY", "awg-bot-backup-main-x.tgz", bm.OPEN), (b"DUMMY", "notes.txt", bm.NOT_BACKUP),
             (MAGIC + b"R" + b"\0" * 32, "x.tgz.enc", bm.RANDOM_KEY), (MAGIC + b"?", "x.tgz.enc", bm.NOT_BACKUP)]
    for raw, name, code in cases:
        assert _why(lambda: st.bk.inspect(_fd(st, raw), name)) == {"why": code}, name
    blob = _blob(st, {"schema": 3})
    assert _why(lambda: st.bk.inspect(_fd(st, blob), "x.tgz.enc")) == {"why": bm.NO_PHRASE}
    st.bk.phrase_set("DUMMY-another-phrase")
    assert _why(lambda: st.bk.inspect(_fd(st, blob), "x.tgz.enc")) == {"why": bm.WRONG_PHRASE}
    assert not (st.root / "backups" / "restore").exists(), "отвергнутая копия отложена"


def test_the_descriptor_of_the_file_is_closed_by_the_operation(st):
    fd = _fd(st, b"DUMMY")
    with pytest.raises(ApiError):
        st.bk.inspect(fd, "notes.txt")
    with pytest.raises(OSError):
        os.fstat(fd)


@pytest.mark.parametrize("verdict, data", [
    (Verdict(bm.GW_COPY), {"why": bm.GW_COPY, "version": ""}),
    (Verdict(bm.TOO_OLD, version="3.4.0", floor="4.2.0"), {"why": bm.TOO_OLD, "version": "3.4.0", "floor": "4.2.0"}),
    (Verdict(bm.TOO_OLD, version="4.1.0"), {"why": bm.TOO_OLD, "version": "4.1.0"}),
    (Verdict(bm.COPY_GENERATION, version="4.9.0"), {"why": bm.COPY_GENERATION, "version": "4.9.0"}),
    (Verdict(bm.OTHER_ADMIN, version="4.9.0"), {"why": bm.OTHER_ADMIN, "version": "4.9.0"}),
    (Verdict(bm.BUILD_COPY, version="4.9.0"), {"why": bm.BUILD_COPY, "version": "4.9.0"}),
    (Verdict(bm.SCHEMA_NEWER, version="5.1.0"), {"why": bm.SCHEMA_NEWER, "version": "5.1.0"}),
    (Verdict(bm.SCHEMA_OLDER, version="4.8.0"), {"why": bm.SCHEMA_OLDER, "version": "4.8.0"}),
    (Verdict(bm.NOT_BACKUP), {"why": bm.NOT_BACKUP, "version": ""}),
])
def test_the_rule_of_acceptance_refuses_with_its_own_code(st, verdict, data):
    st.bk.phrase_set(PHRASE)
    st.w.verdict = verdict
    assert _why(lambda: st.bk.inspect(_fd(st, _blob(st, {"schema": 3})), "x.tgz.enc")) == data
    assert ("verdict", True) in st.w.calls, "осмотр из чата сверял правило не как чат"
    assert not [c for c in st.w.calls if c[0] == "release_plan"], "после отказа правила пошли за выпуском"


@pytest.mark.parametrize("code, extra", [
    (bm.NOT_RELEASE, {}), (bm.GITHUB_DOWN, {}), (bm.NO_RELEASE, {}), (bm.OTHER_DIGEST, {}), (bm.META_BAD, {}),
    (bm.OTHER_GENERATION, {"generation": 1, "here": 2}), (bm.UP_REQUIRES, {"requires": "4.5.0"}),
])
def test_a_release_that_does_not_fit_refuses_with_its_code(st, code, extra):
    st.bk.phrase_set(PHRASE)
    st.w.release_plan = {"kind": "up", "version": "4.9.1", "error": f"DUMMY-{code}", "release": None}
    st.w.release_why = {f"DUMMY-{code}": (code, extra)}
    data = _why(lambda: st.bk.inspect(_fd(st, _blob(st, {"schema": 3, "version": "4.9.1"})), "x.tgz.enc"))
    assert data == {"why": code, "version": "4.9.1", **extra}


def test_a_copy_whose_base_does_not_read_is_db_unreadable(st):
    st.bk.phrase_set(PHRASE)
    assert _why(lambda: st.bk.inspect(_fd(st, _blob(st, {"schema": 3})), "x.tgz.enc")) == {"why": bm.DB_UNREADABLE}


def test_a_failed_step_of_the_schema_is_step_failed_with_the_kernel_code_and_keys(st):
    seen = _spy._Seen(step=(bm.DB_UNREADABLE, ""))
    assert _spy._refusal(st.bk, seen, "DUMMY") == {"why": bm.DB_UNREADABLE}
    keys = tuple(f"zz_DUMMY_{n:02}" for n in range(25))
    got = _spy._refusal(st.bk, _spy._Seen(step=("state_unowned", "DUMMY key"), keys=keys), "DUMMY")
    assert got == {"why": bm.STEP_FAILED, "cause": "state_unowned", "detail": "DUMMY key", "keys": list(keys[:20])}
    assert _spy._refusal(st.bk, _spy._Seen(step=("step_failed", "DUMMY")), "DUMMY") == \
        {"why": bm.STEP_FAILED, "cause": "step_failed", "detail": "DUMMY"}


# ── подготовка и запуск восстановления ───────────────────────────────────────

FP = "aaaaaaaaaaaa"


def test_prepare_refuses_in_the_previous_order(st):
    st.w.running = True
    assert _why(lambda: st.bk.restore_prepare(FP)) == {"why": bm.RUNNING}
    st.w.running = False
    assert _why(lambda: st.bk.restore_prepare(FP)) == {"why": bm.NO_FILE}
    st.bk.stash(FP, b"DUMMY", {"line": "same"}, "")
    st.w.install_busy = True
    assert _why(lambda: st.bk.restore_prepare(FP)) == {"why": bm.INSTALL_BUSY}
    assert not [c for c in st.w.calls if c[0] in ("running", "release_plan", "fetch")]


def test_a_release_refusal_keeps_the_stashed_copy_and_the_button_live(st):
    st.bk.stash(FP, b"DUMMY", {"release": {"kind": "up", "version": "4.9.1", "digest": "sha256:DUMMY"}}, "")
    st.w.release_plan = {"kind": "up", "version": "4.9.1", "error": "DUMMY-down", "release": None}
    st.w.release_why = {"DUMMY-down": (bm.GITHUB_DOWN, {})}
    assert _why(lambda: st.bk.restore_prepare(FP)) == {"why": bm.GITHUB_DOWN, "version": "4.9.1"}
    st.w.release_plan = {"kind": "up", "version": "4.9.1", "error": "", "release": object()}
    st.w.fetch_fails, st.w.release_why = RuntimeError("DUMMY-fetch"), {"DUMMY-fetch": (bm.FETCH_FAILED, {})}
    assert _why(lambda: st.bk.restore_prepare(FP)) == {"why": bm.FETCH_FAILED, "version": "4.9.1"}
    assert st.bk.stashed(FP) is not None and st.w.running is False and st.bk.live.ready is None


def test_prepare_then_start_runs_restore_once_outside(st):
    plan = {"line": "same", "release": {"kind": "same", "tag": "v4.9.0", "version": "4.9.0", "from": "4.9.0"}}
    st.bk.stash(FP, b"DUMMY-copy", plan, "2026-11-01T12:00:00+03:00")
    prepared = _rt("restore_prepare", st.bk.restore_prepare(FP))
    assert prepared.created_at == "2026-11-01T12:00:00+03:00" and prepared.release.kind == "same"
    pending = st.root / "backups" / _restore.RESTORE_PENDING
    assert pending.read_bytes() == b"DUMMY-copy" and st.w.calls[-1] == ("running", False)
    assert _why(lambda: st.bk.restore_start("bbbbbbbbbbbb")) == {"why": bm.NO_FILE}
    assert st.bk.restore_start(FP) is None
    [started] = [c for c in st.w.calls if c[0] == "restore"]
    assert started[1:] == (str(pending), "", "")
    assert st.bk.stashed(FP) is None and st.w.running is True
    assert _why(lambda: st.bk.restore_start(FP)) == {"why": bm.RUNNING}
    st.w.running = False
    assert _why(lambda: st.bk.restore_start(FP)) == {"why": bm.NO_FILE}, "запуск второй раз без подготовки"


def test_start_without_a_prepared_copy_or_with_its_file_gone_is_no_file(st):
    assert _why(lambda: st.bk.restore_start(FP)) == {"why": bm.NO_FILE}
    st.bk.stash(FP, b"DUMMY", {}, "")
    st.bk.restore_prepare(FP)
    (st.root / "backups" / _restore.RESTORE_PENDING).unlink()
    assert _why(lambda: st.bk.restore_start(FP)) == {"why": bm.NO_FILE}
    assert not [c for c in st.w.calls if c[0] == "restore"]


def test_a_launch_that_fails_says_launch_and_lets_the_button_be_pressed_again(st, tmp_path):
    release = tmp_path / "DUMMY-release.tgz"
    release.write_bytes(b"DUMMY")
    st.bk.stash(FP, b"DUMMY", {}, "")
    st.bk.restore_prepare(FP)
    st.bk.live.ready = type(st.bk.live.ready)(fp=FP, path=st.bk.live.ready.path, release=str(release))
    st.w.spawn_fails = OSError("DUMMY no unit")
    data = _why(lambda: st.bk.restore_start(FP))
    assert data["why"] == bm.LAUNCH and "DUMMY no unit" in data["detail"]
    assert st.w.running is False and st.bk.live.ready is None and not release.exists()
    assert st.bk.stashed(FP) is not None, "отложенная копия ушла, а восстановление не запустилось"


def test_drop_forgets_the_stashed_and_the_prepared_copy(st):
    st.bk.restore_drop(FP)                                        # нет такой — ничего
    st.bk.stash(FP, b"DUMMY", {"line": "same"}, "")
    st.bk.restore_prepare(FP)
    st.bk.restore_drop(FP)
    assert st.bk.stashed(FP) is None and st.bk.live.ready is None
    assert not (st.root / "backups" / _restore.RESTORE_PENDING).exists()
    assert not (st.root / "backups" / _restore.RESTORE_PLAN).exists()


def test_the_restore_markers_are_one_answer_once(st):
    assert st.bk.restore_done() is None
    data = st.root / "data"
    (data / _restore.RESTORE_FAILED).write_text('{"failed": "DUMMY", "release": "4.2.0", "from": "4.9.0"}')
    merge = {"line": "same", "empty": False, "created_at": "2026-11-01T12:00:00+03:00",
             "slots": [{"slot": 1, "case": "same", "name": "pi", "label": "", "link_if": "awglink1"}],
             "lost": [{"device": "DUMMY", "client": "DUMMY", "address": "198.51.100.7"}], "blocked": [], "expired": 2}
    (data / _restore.RESTORE_DONE).write_text(json.dumps({"created_at": "2026-11-01T12:00:00+03:00",
                                                          "source": "DUMMY.tgz.enc", "version": "", "merge": merge}))
    got = _rt("restore_done", st.bk.restore_done())
    assert got.failed == bm.RestoreFailed(detail="DUMMY", release="4.2.0", installed="4.9.0")
    assert got.done.source == "DUMMY.tgz.enc" and got.done.merge.expired == 2
    assert got.done.merge.lost == [bm.LostDevice(device="DUMMY", profile="DUMMY", address="198.51.100.7")]
    assert st.bk.restore_done() is None


# ── ожидание шлюзов после восстановления ─────────────────────────────────────

MERGE = bm.RestoreMerge(line="same", empty=True, created_at="", lost=[], slots=[
    bm.SlotPlan(slot=2, case="same", name="b", link_if="awglink2"), bm.SlotPlan(slot=1, case="rekeyed", name="a"),
    bm.SlotPlan(slot=3, case="removed", name="c"), bm.SlotPlan(slot=4, case="same", name="d")])


def test_the_wait_answers_with_contract_facts(st):
    st.w.gateways[4] = Gw(4, "awglink4", "DUMMY", "pi4")
    st.w.sessions.add(4)
    st.w.bots[1] = "DUMMY_bot"
    early = _rt("restore_wait_start", st.bk.restore_wait_start(MERGE))
    assert early == [bm.WaitFact(kind="back", gateway=bm.GatewayRef(slot=4, name="pi4", label="DUMMY"))]
    assert _rt("restore_wait_hello", st.bk.restore_wait_hello(2)) == [bm.WaitFact(
        kind="back", gateway=bm.GatewayRef(slot=2, name="b", label="", live=False), link_if="awglink2")]
    assert st.bk.restore_wait_hello(2) == [] and st.bk.restore_wait_hello(3) == []
    st.at += timedelta(minutes=st.w.wait_min)
    late = _rt("restore_wait_tick", st.bk.restore_wait_tick())
    assert late == [bm.WaitFact(kind="not_back", gateway=bm.GatewayRef(slot=1, name="a", label="", live=False),
                                empty=True, bot="DUMMY_bot")]
    assert st.bk.restore_wait_tick() == []


@pytest.mark.parametrize("why", [bm.AWAY, bm.HOSTING])
def test_the_wait_is_refused_with_the_reserve_code(st, why):
    st.w.away, st.w.refusal = ServiceError("DUMMY"), {"why": why, "peer": "DUMMY"}
    assert _why(lambda: st.bk.restore_wait_start(MERGE)) == {"why": why, "peer": "DUMMY"}
    assert st.key(_wait.WAIT_KEY) is None


def test_the_wait_on_the_guest_instance_is_refused(st):
    st.w.guest = True
    assert _why(lambda: st.bk.restore_wait_start(MERGE)) == {"why": bm.GUEST}


# ── копия по событию ─────────────────────────────────────────────────────────

def _due(st: Stand) -> None:
    st.bk.phrase_set(PHRASE)
    st.w.gateways[1] = Gw(1, "awglink1", "", "pi")
    st.w.gateways[3] = Gw(3, "awglink3", "DUMMY", "pi3")
    st.bk.event_mark("rekey", 1)
    st.bk.event_mark("remove", 3)
    st.bk.event_mark("host")
    del st.w.gateways[3]                                        # снят после события
    st.at += timedelta(seconds=st.w.settle)


def test_an_event_copy_waits_for_delivery_to_the_chat(st):
    assert st.bk.event_tick() == []
    _due(st)
    [fact] = _rt("event_tick", st.bk.event_tick())
    assert fact.kind == "made" and fact.mail_failed is False and fact.copy.names
    assert fact.copy.caption.why == [
        bm.EventWhy(kind="rekey", gateway=bm.GatewayRef(slot=1, name="pi", label="")),
        bm.EventWhy(kind="remove", gateway=bm.GatewayRef(slot=3, name="pi3", label="DUMMY", live=False)),
        bm.EventWhy(kind="host", gateway=None)]
    assert json.loads(st.key(_events.EVENT_KEY) or "{}").get("at"), "отметку сняли без доставки"
    [again] = st.bk.event_tick()
    assert again.copy.names == fact.copy.names and st.w.calls.count(("make",)) == 1, "собрано второй раз"


def test_an_event_copy_by_mail_closes_the_mark(st):
    _due(st)
    st.w.account, st.w.channel = Account(), "email"
    [fact] = st.bk.event_tick()
    assert fact.kind == "mailed" and ("mail_copy", fact.copy.names, True) in st.w.calls
    assert st.key(_events.EVENT_KEY) == "" and st.bk.event_tick() == []


def test_an_event_copy_the_mail_did_not_take_waits_for_the_chat(st):
    _due(st)
    st.w.account, st.w.channel, st.w.mail_fails = Account(), "email", RuntimeError("DUMMY")
    [fact] = st.bk.event_tick()
    assert fact.kind == "made" and fact.mail_failed is True
    assert json.loads(st.key(_events.EVENT_KEY) or "{}").get("at")


# ── месячная копия ───────────────────────────────────────────────────────────

def test_the_month_goes_the_previous_way(st):
    st.w.enabled = False
    assert st.bk.monthly(False) == [] and st.key(_events.MONTH_KEY) is None
    st.w.enabled = True
    assert st.bk.monthly(False) == [] and st.key(_events.MONTH_KEY) == "2026-11", "первый запуск — только месяц"
    assert st.bk.monthly(False) == [], "месяц закрыт"
    st.bk.month_done("2026-10")
    st.w.planned = False
    assert st.bk.monthly(True) == [], "догон до назначенного момента"
    st.w.gateways[2], st.w.rekeying = Gw(2, "awglink2"), {2}
    assert _rt("monthly", st.bk.monthly(False)) == [bm.CopyFact(kind="busy",
                                                               busy=bm.Busy(kind="rekey", slot=2, name="gw2"))]
    st.w.rekeying = set()
    missed = bm.CopyFact(kind="missed", has_slots=True, month="2026-11")
    assert _rt("monthly", st.bk.monthly(False)) == [missed]
    assert st.bk.monthly(False) == [missed], "«сказано» стоит, хотя сказать не успели"
    st.bk.missed_told("2026-11")
    assert st.bk.monthly(False) == [bm.CopyFact(kind="missed", has_slots=True, month="2026-11", told=True)]
    assert st.key(_events.MONTH_KEY) == "2026-10" and st.bk.nokey_noticed() == "2026-11"


def test_a_monthly_copy_closes_the_month_only_when_mailed(st):
    st.bk.phrase_set(PHRASE)
    st.bk.month_done("2026-10")
    [fact] = _rt("monthly", st.bk.monthly(False))
    assert fact.kind == "made" and fact.copy.made_at == "2026-11-11T12:00:00+03:00" and fact.copy.caption.why == []
    assert st.key(_events.MONTH_KEY) == "2026-10", "месяц закрыт до доставки"
    st.bk.event_mark("host")
    st.w.account, st.w.channel = Account(), "email"
    [fact] = st.bk.monthly(False)
    assert fact.kind == "mailed" and ("mail_copy", fact.copy.names, False) in st.w.calls
    assert st.key(_events.MONTH_KEY) == "2026-11" and st.key(_events.EVENT_KEY) == "", "событие не закрыто"

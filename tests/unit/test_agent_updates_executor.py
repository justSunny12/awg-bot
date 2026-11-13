"""Исполнитель договора модуля обновлений (`agent/updates/ops.py::Updates`) поверх его
частей: каждая операция договора уходит своей части тем же вызовом, подписи — ровно
договорные, ответы на настоящих частях — типы договора, проходящие кодек туда и обратно;
старт процесса — одной операцией в прежнем порядке; переход на выпуск копии отвечает
кодами договора над прежним путём, а слова прежнего пути не изменились.

Цена ошибки: операция, ушедшая не той части, — второй исполнитель набора или своей
установки рядом с настоящим; подпись не по договору — сокет агента не поднимается;
ответ не типом договора — команда терминала падает на кодеке; код перехода, не
совпавший с прежним условием, — осмотр копии говорит «нет выпуска» там, где GitHub
просто не ответил.
"""
from __future__ import annotations

import hashlib

import pytest

from awgbot.agent.updates import api as updates_api
from awgbot.agent.updates import model as um
from awgbot.agent.updates.copyrel.ops import CopyRelease
from awgbot.agent.updates.fleet.ops import Fleet
from awgbot.agent.updates.ops import Updates
from awgbot.agent.updates.self import _common
from awgbot.agent.updates.self.ops import SelfUpdate
from awgbot.common import config
from awgbot.domain.fleet import restore as fr
from awgbot.domain.services import agentports_updates_copy
from awgbot.infra import awglock
from awgbot.agent.updates.github import release as ghrel
from awgbot.domain.releases import github as ghub
from awgbot.proto.codec import MethodCodec
from awgbot.proto.errors import ApiError
from awgbot.proto.ops import ops_of, same_signature
from tests.unit import _fleet_common as _fc
from tests.unit._fleet_common import rel
from tests.unit.test_agent_updates_server import AT, _rolled_run
from tests.updatesselfstand import INSTALLED, SHA, Stand
from tests.updatesselfstand import rel as own_rel

fleet = _fc.fleet
pytestmark = pytest.mark.unit

OPS = ops_of(updates_api.Api, "updates")
REF = um.ReleaseRef(tag="v4.2.0", asset_url="https://example.org/DUMMY.tgz", sha256=SHA,
                    sig_url="https://example.org/DUMMY.tgz.sig", generation=1)
PLAN = um.ReleasePlan(kind="up", tag="v4.2.0", version="4.2.0", installed="4.1.0", digest=f"sha256:{SHA}",
                      withdrawn="", release=REF)

# операция → (часть, метод части, аргументы): кто её исполняет
OWNER: dict[str, tuple[str, str, tuple]] = {
    "state": ("own", "state", ()),
    "available": ("own", "available_tag", ()),
    "check": ("own", "check", ()),
    "mute": ("own", "mute", (True,)),
    "restart": ("own", "restart", ()),
    "fleet_plan": ("fleet", "fleet_plan", ("v4.2.0",)),
    "fleet_progress": ("fleet", "fleet_progress", ()),
    "fleet_card": ("fleet", "fleet_card", (2,)),
    "fleet_running": ("fleet", "fleet_running", ()),
    "fleet_release": ("fleet", "fleet_release", ()),
    "fleet_gw_target": ("fleet", "fleet_gw_target", ("v4.2.0",)),
    "fleet_start": ("fleet", "fleet_start", ("v4.2.0",)),
    "fleet_retry": ("fleet", "fleet_retry", ()),
    "fleet_gw_retry": ("fleet", "fleet_gw_retry", (2,)),
    "apply": ("own", "apply", (REF, "DUMMY")),
    "tick_check": ("own", "tick_check", ()),
    "on_start": ("own", "on_start", ()),
    "fleet_tick": ("fleet", "fleet_tick", ()),
    "fleet_hello": ("fleet", "fleet_hello", (2,)),
    "fleet_ack": ("fleet", "fleet_ack", (2, um.Ack(id="DUMMY", state="done"))),
    "fleet_delivered": ("fleet", "fleet_delivered", (2, "upd_commit", um.UpdBody(id="DUMMY"))),
    "prev_sweep": ("own", "prev_sweep", ()),
    "alive": ("own", "alive", ("DUMMY",)),
    "slot_drop": ("fleet", "slot_drop", (2,)),
    "after_restore": ("copy", "after_restore", ("4.2.0",)),
    "release_plan": ("copy", "release_plan", ("4.2.0", f"sha256:{SHA}")),
    "release_fetch": ("copy", "release_fetch", (PLAN,)),
    "reports_put": ("own", "reports_put", (1, 2)),
    "reports_pop": ("own", "reports_pop", ()),
    "restart_wait_put": ("own", "restart_wait_put", (1, 2)),
    "restart_wait_pop": ("own", "restart_wait_pop", ()),
    "fleet_message_put": ("fleet", "fleet_message_put", (1, 2)),
}
PARTS = {"own": SelfUpdate, "fleet": Fleet, "copy": CopyRelease}


def _wire(op: str, value: object) -> object:
    """Ответ проходит кодек операции туда и обратно без потерь."""
    c = MethodCodec(OPS[op], owner="updates")
    assert c.decode_result(c.encode_result(value)) == value, op
    return value


def _why(call) -> tuple[str, dict]:
    with pytest.raises(ApiError) as ei:
        call()
    assert ei.value.name == "failed", ei.value
    data = dict(ei.value.data)
    return str(data.pop("why")), data


# ── раздача по частям ────────────────────────────────────────────────────────

def test_every_operation_of_the_contract_has_its_part():
    assert set(OWNER) == set(OPS), sorted(set(OWNER) ^ set(OPS))
    for op, (part, method, _args) in OWNER.items():
        assert callable(getattr(PARTS[part], method, None)), f"{op}: у части {part} нет {method}"


@pytest.mark.parametrize("op", sorted(OPS))
def test_the_signature_is_the_contract(op):
    same_signature(f"updates.{op}", OPS[op], getattr(Updates, op))


class _Spy:
    def __init__(self, name: str, calls: list) -> None:
        self.name, self.calls = name, calls

    def __getattr__(self, method: str):
        def call(*args):
            self.calls.append((self.name, method, args))
            return (self.name, method)
        return call


@pytest.mark.parametrize("op", sorted(OWNER))
def test_each_operation_goes_to_its_part_with_its_arguments(op):
    calls: list = []
    u = Updates(own=_Spy("own", calls), fleet=_Spy("fleet", calls), copy=_Spy("copy", calls))
    part, method, args = OWNER[op]
    got = getattr(u, op)(*args)
    assert calls == [(part, method, args)], calls
    if OPS[op].__annotations__.get("return") not in (None, "None"):
        assert got == (part, method), "ответ части не дошёл как есть"


def test_the_agent_builds_the_executor_over_its_own_parts(services):
    u = services.agent.updates
    assert isinstance(u, Updates)
    assert u.own is services.agent.updates_self and u.fleet is services.agent.fleet
    assert isinstance(u.copy, CopyRelease)


def test_the_guest_builds_it_too(services, monkeypatch):
    """Прежние методы отвечали гостю по его базе — части собираются и у него, а от
    хоста и набора его закрывают отказы частей."""
    from awgbot.domain.services import agentwire
    monkeypatch.setattr(config, "GUEST", True)
    assert isinstance(agentwire.build(services).updates, Updates)


def test_without_a_part_there_is_no_executor(services, monkeypatch):
    from awgbot.domain.services import agentwire
    monkeypatch.setattr(agentports_updates_copy, "ports", lambda services: None)
    built = agentwire.build(services)
    assert built.updates is None and built.fleet is not None and built.updates_self is not None


def test_the_gateway_gets_no_executor(tmp_path):
    """Шлюз обновляет сервер командой набора: договора обновлений у шлюза нет, своя
    установка — та же часть, что прежде."""
    from awgbot.agent import serve
    from awgbot.domain.gateway import GatewayServices
    from awgbot.infra.db import Database
    d = Database(str(tmp_path / "gw.db"))
    d.init_schema()
    try:
        gw = GatewayServices(d)
        assert not hasattr(gw.agent, "updates") and isinstance(gw.agent.updates_self, SelfUpdate)
        assert {name for name, _api, _impl in serve.modules(gw.agent)} == {"identity", "access", "gw",
                                                                            "notify.eventq", "settings"}
    finally:
        d.close()


# ── своя установка: ответы на настоящей части ────────────────────────────────

def _own(st: Stand, fleet_part=None) -> Updates:
    return Updates(own=st.built(), fleet=fleet_part, copy=None)  # type: ignore[arg-type]


def test_the_own_operations_answer_with_the_contract_types():
    st = Stand(target=own_rel("v5.0.0"))
    u = _own(st)
    assert isinstance(_wire("state", u.state()), um.UpdatesState)
    checked = _wire("check", u.check())
    assert checked.target is not None and checked.target.tag == "v5.0.0" and checked.failed is False
    assert _wire("mute", u.mute(True)) is None and u.state().muted is True
    assert _wire("restart", u.restart()) is None and ("core.restart", "awg-bot.service") in st.calls
    ref = um.ReleaseRef(tag="v5.0.0", asset_url="https://example.org/v5.0.0", sha256=SHA, sig_url=None,
                        generation=0)
    assert _wire("apply", u.apply(ref, "DUMMY")) is None and ("core.apply", "DUMMY", SHA) in st.calls
    assert isinstance(_wire("tick_check", u.tick_check()), um.CheckFacts)
    assert isinstance(_wire("prev_sweep", u.prev_sweep()), um.PrevSwept)
    assert _wire("alive", u.alive("DUMMY")) is True
    u.reports_put(1, 2)
    assert _wire("reports_pop", u.reports_pop()) == [um.MessageRef(chat=1, message=2)]
    u.restart_wait_put(3, 4)
    assert _wire("restart_wait_pop", u.restart_wait_pop()) == um.MessageRef(chat=3, message=4)


def test_the_own_refusals_are_the_codes_of_the_contract():
    ref = um.ReleaseRef(tag="v5.0.0", asset_url="https://example.org/v5.0.0", sha256=SHA, sig_url=None,
                        generation=0)
    assert _why(lambda: _own(Stand(guest=True)).restart())[0] == um.GUEST
    assert _why(lambda: _own(Stand(guest=True)).apply(ref))[0] == um.GUEST
    assert _why(lambda: _own(Stand(away="away")).apply(ref)) == (um.AWAY, {"peer": "B"})
    assert _why(lambda: _own(Stand(waiting="tail")).apply(ref)) == (um.WAITING, {"wait": "tail", "peer": "B"})
    assert _why(lambda: _own(Stand(download_fails=True)).apply(ref))[0] == um.FETCH_FAILED


# ── старт процесса: одна операция, прежний порядок ───────────────────────────

def test_the_start_goes_digest_then_own_result_then_the_set():
    """Старт службы проходит: digest установленного выпуска в базу → итог своего
    обновления (один раз) → такт набора на старте (откат сервера сторожем)."""
    st = Stand()

    class _FleetStart:
        def on_start(self):
            st.calls.append(("fleet.on_start",))
            return um.FleetOut(send=[], server="", step=None, facts=[], live=True, final=False)
    st.fleet = _FleetStart()
    st.db.data[_common.PENDING_KEY] = f"v{INSTALLED}"
    got = _wire("on_start", _own(st).on_start())
    assert [n for n in st.names() if n in ("adopt_installed_digest", "applied_note", "fleet.on_start")] == [
        "adopt_installed_digest", "applied_note", "fleet.on_start"]
    assert got.applied is not None and got.applied.ok and got.fleet.live is True


def test_the_start_on_the_server_carries_the_fact_of_the_set(fleet):
    _rolled_run(fleet)
    got = _wire("on_start", fleet.s.agent.updates.on_start())
    assert [(f.kind, f.mark) for f in got.fleet.facts] == [("server_rolled_back", AT)]


# ── набор: ответы на настоящей части ─────────────────────────────────────────

def test_the_set_operations_answer_with_the_contract_types(fleet):
    fleet.releases(rel("v3.4.0", both=True), rel("v3.5.0", both=True))
    fleet.slot(1)
    u = fleet.s.agent.updates
    assert isinstance(_wire("fleet_plan", u.fleet_plan("v3.5.0")), um.FleetPlan)
    assert _wire("fleet_progress", u.fleet_progress()) is None
    assert isinstance(_wire("fleet_card", u.fleet_card(1)), um.FleetCard) and u.fleet_card(7) is None
    assert _wire("fleet_running", u.fleet_running()) is False
    assert _wire("fleet_release", u.fleet_release()) == "v3.4.0"
    assert _wire("fleet_gw_target", u.fleet_gw_target("v3.5.0")) == "v3.5.0"
    assert _wire("fleet_start", u.fleet_start("v3.5.0")) is None and u.fleet_running() is True
    assert isinstance(_wire("fleet_progress", u.fleet_progress()), um.RunProgress)
    assert _wire("fleet_message_put", u.fleet_message_put(55, 77)) is None and fleet.run()["msg"] == [55, 77]
    out = _wire("fleet_tick", u.fleet_tick())
    assert isinstance(out, um.FleetOut) and out.server == "apply"
    assert isinstance(_wire("fleet_hello", u.fleet_hello(1)), um.FleetOut)
    assert isinstance(_wire("fleet_ack", u.fleet_ack(1, um.Ack(id="DUMMY", state="done"))), um.FleetOut)
    assert _wire("fleet_delivered", u.fleet_delivered(1, "upd_commit", um.UpdBody(id="DUMMY"))) is None
    assert _wire("fleet_retry", u.fleet_retry()) is None
    assert _why(lambda: u.fleet_gw_retry(1))[0] == um.RUNNING
    assert _wire("slot_drop", u.slot_drop(1)) is None and fleet.st(1) == {}


def test_the_set_refusals_are_the_codes_of_the_contract(fleet, monkeypatch):
    u = fleet.s.agent.updates
    assert _why(lambda: u.fleet_start("v3.5.0"))[0] == um.NOTHING
    assert _why(lambda: u.fleet_gw_retry(1))[0] == um.NOTHING
    monkeypatch.setattr(config, "GUEST", True)
    for call in (u.fleet_plan, u.fleet_running, lambda: u.fleet_card(1), lambda: u.fleet_start("v3.5.0"),
                 u.fleet_retry, lambda: u.fleet_gw_retry(1), u.fleet_tick):
        assert _why(call)[0] == um.GUEST
    assert u.fleet_progress() is None, "ход — дело основы: гостю пусто, а не отказ"


# ── переход на выпуск копии: над прежним путём ───────────────────────────────

BLOB = b"DUMMY-release-asset"
HEX = hashlib.sha256(BLOB).hexdigest()


class _Blob(bytes):
    sig: bytes = b""


def _rel(tag: str, *, sha: str = HEX, gen: int = 1, requires: str = "4.0.0", bad: str = "",
         withdrawn: str = "") -> ghrel.Release:
    return ghrel.Release(tag=tag, version=ghrel.parse_version(tag), body="",
                           asset_url=f"https://example.org/{tag}.tgz", sha256=sha,
                           meta=None if bad else {"awg_gen": gen, "roles": {"main": {"requires": requires}}},
                           meta_bad=bad, withdrawn=withdrawn, sig_url=f"https://example.org/{tag}.tgz.sig")


@pytest.fixture()
def github(monkeypatch, tmp_path):
    """Выпуски на GitHub без сети и каталог резервных копий во временном."""
    state = {"releases": [_rel("v4.0.1"), _rel("v4.1.0")], "down": False, "fetch_fails": False, "sig": b"DUMMY-sig"}

    def releases(*a, **kw):
        if state["down"]:
            raise ghrel.UpdateError("DUMMY")
        return list(state["releases"])

    def download(r):
        if state["fetch_fails"]:
            raise ghrel.UpdateError("DUMMY")
        blob = _Blob(BLOB)
        blob.sig = state["sig"]
        return blob
    from awgbot.common import compat
    monkeypatch.setattr(ghub, "list_releases", releases)
    monkeypatch.setattr(ghub, "download_asset", download)
    monkeypatch.setattr(config, "INSTALLED_VERSION", "4.0.2")
    monkeypatch.setattr(config, "BACKUP_DIR", tmp_path / "backups")
    monkeypatch.setattr(compat, "COMPAT_FLOOR", "4.0.0")
    monkeypatch.setattr(awglock, "generation", lambda: 1)
    return state


def _copy(services) -> CopyRelease:
    return services.agent.updates.copy


def test_the_plan_answers_with_the_contract_type(services, github):
    plan = _wire("release_plan", _copy(services).release_plan("4.0.1", f"sha256:{HEX}"))
    assert plan == um.ReleasePlan(kind="down", tag="v4.0.1", version="4.0.1", installed="4.0.2",
                                  digest=f"sha256:{HEX}", withdrawn="",
                                  release=um.ReleaseRef(tag="v4.0.1", asset_url="https://example.org/v4.0.1.tgz",
                                                        sha256=HEX, sig_url="https://example.org/v4.0.1.tgz.sig",
                                                        generation=1))
    same = _wire("release_plan", _copy(services).release_plan("4.0.2", ""))
    assert same.kind == "same" and same.release is None


def test_a_long_withdrawal_reason_fits_the_field(services, github):
    github["releases"] = [_rel("v4.0.1", withdrawn="DUMMY" * 100)]
    plan = _wire("release_plan", _copy(services).release_plan("4.0.1", f"sha256:{HEX}"))
    assert plan.withdrawn == ("DUMMY" * 100)[:300]


@pytest.mark.parametrize("case, why, data", [
    ("not_release", um.NOT_RELEASE, {}),
    ("down", um.GITHUB_DOWN, {}),
    ("no_release", um.NO_RELEASE, {}),
    ("digest", um.OTHER_DIGEST, {}),
    ("meta", um.META_BAD, {}),
    ("generation", um.OTHER_GENERATION, {"generation": 2, "here": 1}),
    ("requires", um.UP_REQUIRES, {"requires": "4.1.0"}),
])
def test_each_refusal_of_the_plan_is_its_code_and_the_prior_words_stay(services, github, case, why, data):
    ver, digest = "4.0.1", f"sha256:{HEX}"
    if case == "not_release":
        digest = ""
    elif case == "down":
        github["down"] = True
    elif case == "no_release":
        github["releases"] = [_rel("v4.1.0")]
    elif case == "digest":
        github["releases"] = [_rel("v4.0.1", sha="e" * 64)]
    elif case == "meta":
        github["releases"] = [_rel("v4.0.1", bad="DUMMY")]
    elif case == "generation":
        github["releases"] = [_rel("v4.0.1", gen=2)]
    else:
        ver = "4.1.1"
        github["releases"] = [_rel("v4.1.1", requires="4.1.0")]
    assert _why(lambda: _copy(services).release_plan(ver, digest)) == (why, data)
    label = {"version": ver, "digest": digest}
    words = fr.plan_release(label)
    assert words["error"] == fr.refusal_words(why, ver, data) and words["release"] is None
    out, got, extra = fr.plan_release_why(label)
    assert (got, extra) == (why, data) and out == {**words, "error": ""}


def test_the_coded_plan_and_the_worded_plan_agree_on_success(services, github):
    label = {"version": "4.0.1", "digest": f"sha256:{HEX}"}
    out, why, _data = fr.plan_release_why(label)
    assert why == "" and out == fr.plan_release(label)


def test_the_fetch_lays_the_archive_and_answers_with_the_signature_text(services, github):
    plan = _copy(services).release_plan("4.0.1", f"sha256:{HEX}")
    got = _wire("release_fetch", _copy(services).release_fetch(plan))
    assert got.sig == "DUMMY-sig" and open(got.path, "rb").read() == BLOB
    assert got.path == str(config.BACKUP_DIR / fr.RELEASE_FILE)
    github["sig"] = b""
    assert _copy(services).release_fetch(plan).sig == "", "подпись прежнего выпуска выдана за подпись этого"


def test_the_fetch_refusals_are_its_codes(services, github):
    plan = _copy(services).release_plan("4.0.1", f"sha256:{HEX}")
    import dataclasses
    assert _why(lambda: _copy(services).release_fetch(dataclasses.replace(plan, release=None))) == (
        um.GITHUB_DOWN, {})
    github["fetch_fails"] = True
    assert _why(lambda: _copy(services).release_fetch(plan)) == (um.FETCH_FAILED, {})


def test_after_restore_is_the_prior_method_of_the_instance(services, monkeypatch):
    services.fleet_run_set({"id": "a1", "tag": "v4.0.1", "state": "rollback_failed", "steps": []})
    assert _wire("after_restore", _copy(services).after_restore("4.0.1")) is None
    assert services.fleet_run() == {}
    seen: list = []
    monkeypatch.setattr(services, "fleet_after_restore", seen.append)
    _copy(services).after_restore("4.0.2")
    assert seen == ["4.0.2"], "подмена на экземпляре не дошла"


def test_the_port_reads_the_signature_where_the_prior_path_lays_it(tmp_path):
    port = agentports_updates_copy.ports(object()).restore
    path = str(tmp_path / "x.tgz")
    assert port.sig(path) == b""
    (tmp_path / f"x.tgz{fr.SIG_SUFFIX}").write_bytes(b"DUMMY")
    assert port.sig(path) == b"DUMMY"

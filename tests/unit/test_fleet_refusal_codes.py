"""Набор обновлений: отказы — кодом в точке отказа.

Ступень сервера не запустилась — причина хода `server_apply_failed` с кодом
отказа применения и его данными (как их дал бы договорный `apply`), прежний
метод `apply_update` экземпляра по-прежнему исполняет ступень (подмена
доходит), слова исходного отказа — в строке журнала шага. Фиксация и откат —
телом установки кодом, прежний вызывающий видит прежние слова. Отказ резерва у
«⬆️ Обновить» и «🔁 Повторить» — кодом того отказчика, что сработал, прежние
методы — прежним исключением со словами. Переход на выпуск копии: запись архива
или подписи не удалась — `fetch_failed`; гостевой экземпляр — `guest` до тела.
Сторож: в модуле обновлений нет обратного перевода слов в код и русских
литералов в местах рождения причины. Текст продукта не цитируется.
"""
from __future__ import annotations

import ast
import logging
from pathlib import Path

import pytest

from awgbot.agent.kernel.transit import ServiceError, ServiceErrorHtml
from awgbot.agent.reserve.move.away import AWAY_REFUSED, HOSTING_REFUSED
from awgbot.agent.updates.fleet._common import ReserveRefused
from awgbot.agent.updates.model import Blocked, ReleasePlan, ReleaseRef
from awgbot.agent.updates.self import _target
from awgbot.agent.updates.self import install as body
from awgbot.agent.updates.self._common import BlockedError
from awgbot.common import config
from awgbot.domain.fleet.words import Words
from awgbot.domain.notices import fleet as notes_
from awgbot.domain.selfupdate.core import blocked_words
from awgbot.domain.services import agentports_updates_copy
from awgbot.agent.updates.github import release as ghrel
from awgbot.domain import updinstall as install
from awgbot.proto.errors import ApiError, RemoteError
from tests.archkit import PKG
from tests.unit import _fleet_common as _fc
from tests.unit._fleet_common import rel

fleet = _fc.fleet
pytestmark = pytest.mark.unit

W = Words()
BLOCK = Blocked(why="migration_generation", tag="v3.5.0", generation=2, release_generation=3)


def _refusal(why: str, what: str = "apply", error: Exception | None = None) -> install.Refusal:
    refused = body.Refused(why, what, error)          # type: ignore[arg-type]
    return install.Refusal(install.words(refused), refused)


def _prior_wait_words(fleet, monkeypatch) -> str:
    """Слова, которыми отказывал отказчик ожидания резерва прежним путём (свой хвост)."""
    monkeypatch.setattr(fleet.s, "reserve_paired", lambda: True, raising=False)
    monkeypatch.setattr(fleet.s, "reserve_tail_blocks", lambda: True, raising=False)
    monkeypatch.setattr(fleet.s, "reserve_peer_name", lambda: "Beta", raising=False)
    with pytest.raises(ServiceError) as e:
        type(fleet.s).reserve_refuse_update_if_waiting(fleet.s)
    return str(e.value)


def _stepped(fleet):
    fleet.releases(rel("v3.4.0", both=True), rel("v3.5.0", both=True))
    fleet.slot(1)
    fleet.start()
    return fleet.tick()


# ── ступень сервера: код отказа применения ──────────────────────────────────

CASES = {
    "blocked": (lambda: BlockedError(BLOCK, "DUMMY"), "migration_generation",
                {"tag": "v3.5.0", "generation": 2, "release_generation": 3}, lambda: blocked_words(BLOCK)),
    "away": (lambda: ReserveRefused({"why": "reserve_away", "peer": "Beta"}, ServiceError("DUMMY")), "reserve_away",
             {"peer": "Beta"}, lambda: AWAY_REFUSED.format(name="Beta")),
    "hosting": (lambda: ReserveRefused({"why": "reserve_hosting", "peer": "Beta"}, ServiceError("DUMMY")),
                "reserve_hosting", {"peer": "Beta"}, lambda: HOSTING_REFUSED.format(name="Beta")),
    "tail": (lambda: ReserveRefused({"why": "reserve_waiting", "wait": "tail", "peer": "Beta"},
                                    ServiceError("DUMMY-TAIL")),
             "reserve_waiting", {"wait": "tail", "peer": "Beta"}, None),
    "archive": (lambda: _refusal("remote", error=RemoteError("denied", {"why": "no_sig"})), "no_sig", {},
                lambda: install.words(body.Refused("remote", "apply", RemoteError("denied", {"why": "no_sig"})))),
    "busy": (lambda: _refusal("remote", error=RemoteError("busy", {"why": "install"})), "busy", {"why": "install"},
             lambda: install.words(body.Refused("remote", "apply", RemoteError("busy", {"why": "install"})))),
    "arg": (lambda: _refusal("arg", error=ValueError("DUMMY")), "invalid", {"detail": "DUMMY"},
            lambda: install.words(body.Refused("arg", "apply", ValueError("DUMMY")))),
    # сеть и сбой вне договора: код один, слова самого отказа — рядом с ним и на экране
    "network": (lambda: ghrel.UpdateError("DUMMY-NET"), "fetch_failed", {"said": "DUMMY-NET"}, lambda: "DUMMY-NET"),
    "other": (lambda: RuntimeError("DUMMY-NET"), "internal", {"said": "DUMMY-NET"}, lambda: "DUMMY-NET"),
    "wordless": (lambda: RuntimeError(""), "internal", {}, lambda: notes_.SERVER_APPLY_INTERNAL),
}


@pytest.mark.parametrize("case", sorted(CASES))
def test_a_step_that_did_not_start_is_the_code_of_its_refusal(fleet, monkeypatch, caplog, case):
    make, code, data, words = CASES[case]
    out = _stepped(fleet)
    raised = make()
    calls: list = []

    def apply(release, hold=""):
        calls.append(release.tag)
        raise raised
    monkeypatch.setattr(fleet.s, "apply_update", apply)
    with caplog.at_level(logging.WARNING, logger="awgbot.fleet"):
        fleet.s.fleet_server_act(out)
    assert calls == ["v3.5.0"], "подмена ступени на экземпляре не дошла"
    want = {"why": "server_apply_failed", "detail": code}
    if data:
        want["data"] = data
    run = fleet.run()
    assert run["reason"] == want and run["state"] == "rolled_back"
    said = words() if words is not None else _prior_wait_words(fleet, monkeypatch)
    assert fleet.s.fleet_run_plan()["run"]["reason"] == " ".join(said.split())[:300]
    assert any(str(raised) in r.getMessage() for r in caplog.records if r.name == "awgbot.fleet"), \
        "в журнале шага нет слов исходного отказа"


def test_the_prior_apply_refuses_a_blocked_step_with_its_words_and_keeps_the_code(fleet, monkeypatch):
    monkeypatch.setattr(fleet.s, "apply_update", type(fleet.s).apply_update.__get__(fleet.s))
    monkeypatch.setattr(_target, "blocked", lambda su, release=None: BLOCK)
    with pytest.raises(BlockedError) as e:
        fleet.s.apply_update(rel("v3.5.0", both=True))
    assert str(e.value) == blocked_words(BLOCK) and e.value.blocked == BLOCK
    fleet.s.fleet_server_act(_stepped(fleet))
    assert fleet.run()["reason"]["detail"] == "migration_generation"


def test_the_module_refuses_a_blocked_step_by_its_code_without_words(fleet, monkeypatch):
    monkeypatch.setattr(_target, "blocked", lambda su, release=None: BLOCK)
    with pytest.raises(BlockedError) as e:
        fleet.s.agent.updates_self.apply_update(rel("v3.5.0", both=True))
    assert str(e.value) == BLOCK.why and e.value.blocked == BLOCK


@pytest.mark.parametrize("act", ["commit", "revert"])
def test_a_refused_commit_or_revert_is_the_body_code_and_the_prior_words(fleet, monkeypatch, act):
    from awgbot.domain.fleet.order import FleetOut
    refused = body.Refused("remote", act, RemoteError("busy", {"why": "install"}))

    def boom(core):
        raise refused
    monkeypatch.setattr(body, act, boom)
    if act == "revert":
        fleet.s.fleet_run_set({"state": "rolling_back", "steps": [], "undo": 0, "tag": "v3.5.0"})
    with pytest.raises(ghrel.UpdateError) as e:
        fleet.s.fleet_server_act(FleetOut(server=act))
    assert str(e.value) == install.words(refused) and e.value.refused is refused


# ── отказ резерва у «⬆️ Обновить» и «🔁 Повторить» ───────────────────────────

def _reserve(fleet, monkeypatch, *, away: bool = False, waiting: str = "", html: bool = False):
    cls = ServiceErrorHtml if html else ServiceError

    def refuse_away():
        if not waiting:
            raise cls("DUMMY away")

    def refuse_wait():
        if waiting:
            raise cls("DUMMY wait")
    monkeypatch.setattr(fleet.s, "reserve_refuse_if_away", refuse_away, raising=False)
    monkeypatch.setattr(fleet.s, "reserve_refuse_update_if_waiting", refuse_wait, raising=False)
    monkeypatch.setattr(fleet.s, "reserve_away", lambda: away, raising=False)
    monkeypatch.setattr(fleet.s, "reserve_tail_blocks", lambda: waiting == "tail", raising=False)
    monkeypatch.setattr(fleet.s, "reserve_peer_name", lambda: "Beta", raising=False)


@pytest.mark.parametrize("away, waiting, want", [
    (True, "", {"why": "reserve_away", "peer": "Beta"}),
    (False, "", {"why": "reserve_hosting", "peer": "Beta"}),
    (False, "tail", {"why": "reserve_waiting", "wait": "tail", "peer": "Beta"}),
    (False, "journal", {"why": "reserve_waiting", "wait": "journal", "peer": "Beta"}),
])
def test_a_reserve_refusal_of_the_start_is_the_code_of_the_refuser_that_fired(fleet, monkeypatch, away, waiting,
                                                                              want):
    fleet.releases(rel("v3.4.0", both=True), rel("v3.5.0", both=True))
    _reserve(fleet, monkeypatch, away=away, waiting=waiting)
    with pytest.raises(ApiError) as e:
        fleet.s.agent.fleet.fleet_start("v3.5.0")
    assert (e.value.name, e.value.data) == ("failed", want) and fleet.run() == {}
    with pytest.raises(ServiceError) as prior:
        fleet.s.fleet_start("v3.5.0")
    assert str(prior.value) == ("DUMMY wait" if waiting else "DUMMY away")


def test_the_retry_refused_by_the_reserve_is_its_code_and_the_prior_exception(fleet, monkeypatch):
    fleet.releases(rel("v3.4.0", both=True), rel("v3.5.0", both=True))
    fleet.s.fleet_run_set({"id": "a1", "tag": "v3.5.0", "prev": "v3.4.0", "state": "rolled_back", "steps": [],
                           "undo": 0})
    _reserve(fleet, monkeypatch, waiting="tail", html=True)
    with pytest.raises(ApiError) as e:
        fleet.s.agent.fleet.fleet_retry()
    assert e.value.data == {"why": "reserve_waiting", "wait": "tail", "peer": "Beta"}
    fleet.s.fleet_run_set({"id": "a1", "tag": "v3.5.0", "prev": "v3.4.0", "state": "rolled_back", "steps": [],
                           "undo": 0})
    with pytest.raises(ServiceError) as prior:
        fleet.s.fleet_retry()
    assert str(prior.value) == "DUMMY wait" and prior.value.html is True, "признак разметки отказа потерян"


def test_the_reserve_port_has_no_after_the_fact_refusal(fleet):
    assert not hasattr(fleet.s.agent.fleet.p.reserve, "refusal")
    assert not hasattr(fleet.s.agent.fleet.p.reserve, "pair_after")


async def test_the_retry_button_shows_a_reserve_refusal_like_the_start(fleet, monkeypatch, fake_bot):
    """Кнопка зовёт повтор агентом: отказ резерва приходит кодом, всплывашка — словами отказчика."""
    from awgbot.bot import ui
    from awgbot.bot.handlers import fleetacts
    from tests.botagent import Thin
    from tests.conftest import FakeCallback, FakeMessage
    fleet.releases(rel("v3.4.0", both=True), rel("v3.5.0", both=True))
    fleet.s.fleet_run_set({"id": "a1", "tag": "v3.5.0", "prev": "v3.4.0", "state": "rolled_back", "steps": [],
                           "undo": 0})
    _reserve(fleet, monkeypatch, away=True)
    fleet.s.ensure_admin_client()
    msg = FakeMessage(chat_id=config.ADMIN_ID, user_id=config.ADMIN_ID, bot=fake_bot)
    cb = FakeCallback(data="", message=msg, user_id=config.ADMIN_ID, bot=fake_bot)
    await Thin(fleet.s, config.ADMIN_ID, role="admin")(fleetacts.retry, cb)
    assert cb.answers == [(ui.toast_cap(AWAY_REFUSED.format(name="Beta")), True)]


# ── переход на выпуск копии ─────────────────────────────────────────────────

PLAN = ReleasePlan(kind="down", tag="v4.0.1", version="4.0.1", installed="4.0.2", digest="", withdrawn="",
                   release=ReleaseRef(tag="v4.0.1", asset_url="https://example.org/a.tgz", sha256="a" * 64,
                                      sig_url=None, generation=1))


def test_an_unwritten_copy_release_is_fetch_failed(services, monkeypatch, tmp_path):
    from awgbot.domain.fleet import restore as fleet_restore

    def boom(rel, *a, **kw):
        raise PermissionError("DUMMY")
    monkeypatch.setattr(fleet_restore, "fetch_release", boom)
    with pytest.raises(ApiError) as e:
        services.agent.updates.copy.release_fetch(PLAN)
    assert (e.value.name, e.value.data) == ("failed", {"why": "fetch_failed"})


def test_an_unreadable_signature_of_the_copy_release_is_fetch_failed(services, monkeypatch, tmp_path):
    from awgbot.domain.fleet import restore as fleet_restore
    path = str(tmp_path / "x.tgz")
    (tmp_path / f"x.tgz{fleet_restore.SIG_SUFFIX}").mkdir()        # не файл — чтение отказывает
    monkeypatch.setattr(fleet_restore, "fetch_release", lambda rel, *a, **kw: path)
    with pytest.raises(ApiError) as e:
        services.agent.updates.copy.release_fetch(PLAN)
    assert (e.value.name, e.value.data) == ("failed", {"why": "fetch_failed"})
    port = agentports_updates_copy.ports(object()).restore
    assert port.sig(str(tmp_path / "none.tgz")) == b"", "подписи нет — по-прежнему пусто"


def test_the_guest_is_refused_after_a_restore_before_the_body(services, monkeypatch):
    seen: list = []
    monkeypatch.setattr(services, "fleet_after_restore", seen.append)
    monkeypatch.setattr(config, "GUEST", True)
    with pytest.raises(ApiError) as e:
        services.agent.updates.copy.after_restore("4.0.1")
    assert (e.value.name, e.value.data) == ("failed", {"why": "guest"}) and seen == []
    monkeypatch.setattr(config, "GUEST", False)
    services.agent.updates.copy.after_restore("4.0.1")
    assert seen == ["4.0.1"]


# ── сторож: в местах рождения причины — коды ─────────────────────────────────

UPDATES = PKG / "agent" / "updates"
BIRTH = sorted((UPDATES / "fleet").glob("*.py")) + [UPDATES / "self" / n for n in
                                                     ("_step.py", "server.py", "_apply.py", "_target.py")]
_LOG = frozenset({"debug", "info", "warning", "error", "exception", "critical"})


def _cyrillic_outside_docs_and_logs(src: str) -> list[str]:
    """Строковые литералы с кириллицей вне докстрингов и аргументов строк журнала."""
    tree = ast.parse(src)
    spared: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            first = node.body[0] if node.body else None
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                spared.add(id(first.value))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in _LOG:
            for arg in ast.walk(ast.Tuple(elts=list(node.args), ctx=ast.Load())):
                spared.add(id(arg))
    return [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)
            and id(n) not in spared and any("а" <= c.lower() <= "я" or c in "ёЁ" for c in n.value)]


def test_no_reverse_translation_of_words_in_the_updates_module():
    found = [str(p.relative_to(PKG)) for p in UPDATES.rglob("*.py")
             if any(isinstance(n, (ast.Attribute, ast.Name)) and getattr(n, "attr", getattr(n, "id", "")) == "reason_of"
                    for n in ast.walk(ast.parse(p.read_text(encoding="utf-8"))))]
    assert found == [], found


@pytest.mark.parametrize("path", BIRTH, ids=lambda p: str(p.relative_to(UPDATES)))
def test_reasons_are_born_as_codes_not_words(path: Path):
    assert _cyrillic_outside_docs_and_logs(path.read_text(encoding="utf-8")) == []


@pytest.mark.parametrize("src", [
    'def f(run):\n    run["reason"] = "шлюз молчит"\n',
    'def f(s):\n    return s.p.fleet.rollback_begin(run, out, "main", "сервер " + x)\n',
    'X = {"why": "gateway", "detail": "сеть"}\n',
])
def test_the_guard_catches_words_born_in_the_body(src):
    assert _cyrillic_outside_docs_and_logs(src)


def test_the_guard_spares_docstrings_and_journal_lines():
    src = ('"""модуль"""\ndef f(run):\n    """тело"""\n    log.info("набор: ход до %s — откат", run)\n'
           '    log.warning("ступень %s: %s", "тег", e)\n')
    assert _cyrillic_outside_docs_and_logs(src) == []

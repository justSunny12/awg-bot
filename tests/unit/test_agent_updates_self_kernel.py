"""Своя установка агента на ядре: ключи состояния — хранилищем модуля, модуль у
экземпляра один, шаг сервера над собой — в сборке агента рядом с набором.

Здесь — то, что перенос обязан сохранить:

- каждый из одиннадцати ключей своей установки пишется и читается ядром агента,
  прежний слой базы видит то же значение; запись мимо прежнего слоя базы;
- пометка транзакции — та же, что ставил прежний слой базы (счётчики; данные —
  только ключам, которые реестр отдаёт гостю), то же значение не пишется вовсе;
- чтение JSON — пусто, мусор или не тот вид — пустое того же вида, каждый раз новое;
- прежние методы и договор зовут один объект, подмена на экземпляре прежнего слоя
  доходит, второй сборки модуля у экземпляра нет;
- обещание «бот перезапускается» смотрится без снятия;
- набор и шаг сервера зовут друг друга без прежних методов, замок такта — тот же
  объект; у шлюза шага нет, у гостевого экземпляра шаг собирается, как набор.

Цена ошибки: модуль, пишущий мимо ядра, — правка своей установки не в той
транзакции и с чужой пометкой (реплика или счётчики перепутаны); второй экземпляр
модуля — кнопка и такт читают разную память; обещание, снятое проверкой, — новый
процесс не заменит «бот перезапускается» панелью; шаг, зовущий набор через прежний
слой, — гостевые отказы и подмены прежнего слоя решают за собранный агент.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel import state
from awgbot.agent.kernel.db import COUNTERS, DATA
from awgbot.agent.updates.fleet import ops as fleet_ops
from awgbot.agent.updates.model import Reason
from awgbot.agent.updates.self import _common, store
from awgbot.agent.updates.self import marks as body
from awgbot.agent.updates.self.ops import SelfUpdate
from awgbot.agent.updates.self.server import FleetOfStep, ServerStep
from awgbot.common import config
from awgbot.domain.fleet import order
from awgbot.domain.fleet import server as fleet_server
from awgbot.domain.services import agentports_updates_self, agentports_updates_server
from awgbot.agent.updates.github import release as ghrel
from awgbot.domain.releases import github as ghub
from awgbot.domain import updinstall
from awgbot.util.rsvpkg.bot import GUEST_STATE
from tests.unit import _fleet_common as _fc
from tests.unit._fleet_common import rel

fleet = _fc.fleet
pytestmark = pytest.mark.unit

KEYS = (_common.REPORTS_KEY, _common.MUTE_KEY, _common.NOTIFIED_KEY, _common.AVAILABLE_KEY, _common.RELEASES_KEY,
        _common.META_KEY, _common.CHECKED_KEY, _common.PENDING_KEY, _common.RESTART_WAIT_KEY, body.DIGEST_KEY,
        body.DIGEST_PREV_KEY)
SHA = "ab" * 32


def _boom(name: str):
    def call(*a, **kw):
        raise AssertionError(f"{name}: вызов ушёл в прежний слой")
    return call


def _key(services, key: str) -> str | None:
    return state.get(services.db._kernel.conn(), key)


# ── ключи — ядром агента ─────────────────────────────────────────────────────

def test_the_eleven_keys_are_written_and_read_through_the_kernel(services, tmp_path, monkeypatch):
    """Каждая операция своей установки пишет свой ключ в ядро, а не прежним слоем базы;
    прежний слой читает то же значение."""
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "bot.db")
    monkeypatch.setattr(config, "INSTALLED_VERSION", "4.9.0")
    monkeypatch.setattr(services.db, "set_state", _boom("set_state"))
    monkeypatch.setattr(services.db, "get_state_json", _boom("get_state_json"))
    m = services.agent.updates_self
    assert len(set(KEYS)) == 11 and isinstance(m.kv, store.Store)

    m.mute(True)
    assert _key(services, _common.MUTE_KEY) == "1" and m.muted() is True
    m.mute(False)
    assert _key(services, _common.MUTE_KEY) == "0" and m.muted() is False

    m.reports_put(-100, 7)
    assert _key(services, _common.REPORTS_KEY) == "[[-100, 7]]"
    assert [(r.chat, r.message) for r in m.reports_pop()] == [(-100, 7)]
    assert _key(services, _common.REPORTS_KEY) == "[]"

    m.restart_wait_put(7, 42)
    assert _key(services, _common.RESTART_WAIT_KEY) == "7:42"
    got = m.restart_wait_pop()
    assert got is not None and (got.chat, got.message) == (7, 42) and _key(services, _common.RESTART_WAIT_KEY) == ""

    m.check_note()
    assert m.check_recent() is True and m.state().checked is not None
    assert '"version": "4.9.0"' in (_key(services, _common.CHECKED_KEY) or "")

    own = ghrel.Release(tag="v4.9.0", version=(4, 9, 0), body="", asset_url="u", sha256=SHA)
    newer = ghrel.Release(tag="v5.0.0", version=(5, 0, 0), body="", asset_url="u", sha256=SHA)
    m.store([own, newer], {"v5.0.0": {"schema": 1}, "v1.0.0": {"schema": 1}})
    assert [r.tag for r in m.cached_releases() or []] == ["v4.9.0", "v5.0.0"]
    assert m.meta_cache() == {"v5.0.0": {"schema": 1}}
    assert _key(services, body.DIGEST_KEY) == f"4.9.0 {SHA}", "digest своего выпуска — из списка выпусков"

    monkeypatch.setattr(services, "update_next", lambda: newer)
    assert services.update_scan() is newer and _key(services, _common.AVAILABLE_KEY) == "v5.0.0"
    monkeypatch.setattr(services, "update_block_reason", lambda release=None: "")
    assert services.update_to_notify(newer) is newer and _key(services, _common.NOTIFIED_KEY) == "v5.0.0"

    monkeypatch.setattr(services, "update_block_reason", lambda release: "")
    monkeypatch.setattr(ghub, "download_asset", lambda r: b"DUMMY")
    monkeypatch.setattr(updinstall, "apply", lambda blob, hold="", sha256="", sig=b"": None)
    services.apply_update(newer)
    assert _key(services, _common.PENDING_KEY) == "v5.0.0"
    m.clear_pending()
    assert _key(services, _common.PENDING_KEY) == ""

    monkeypatch.setattr(config, "INSTALLED_VERSION", "5.0.0")
    assert m.adopt_installed_digest() is False, "файла от установщика нет"
    assert _key(services, body.DIGEST_PREV_KEY) == f"4.9.0 {SHA}", "digest прежней версии — в отложенный"

    for key in KEYS:
        assert services.db.get_state(key) == _key(services, key) is not None, key


def test_the_mark_of_the_transaction_is_that_of_the_prior_base(services):
    """Ключи своей установки в реплику не едут — счётчики, как ставил прежний слой базы по
    белому списку гостя; правило у хранилища то же самое, что у прежнего слоя."""
    kinds: list[str] = []
    services.db._kernel.on_commit(kinds.append)
    kv = services.agent.updates_self.kv
    for key in KEYS:
        assert key not in GUEST_STATE, key
        assert kv.put(key, "DUMMY") is True
    assert kinds == [COUNTERS] * len(KEYS)
    assert all(store._replicated(form) for form in GUEST_STATE) and not any(map(store._replicated, KEYS))
    exact = next(form for form in GUEST_STATE if "N" not in form and "*" not in form)
    kinds.clear()
    kv.put(exact, "DUMMY")
    assert kinds == [DATA], "ключ, который едет гостю, — данные, как у прежнего слоя"


def test_the_same_value_is_not_written_again(services):
    kv = services.agent.updates_self.kv
    assert kv.put(_common.MUTE_KEY, "1") is True
    before = services.db._kernel.commits
    assert kv.put(_common.MUTE_KEY, "1") is False and kv.set_state(_common.MUTE_KEY, "1") is False
    assert services.db._kernel.commits == before
    assert kv.put(_common.PENDING_KEY, "") is True and kv.get(_common.PENDING_KEY) == "", "пустое — пустая строка"


@pytest.mark.parametrize("raw", [None, "", "junk", "{}", "[1, 2]", '"x"', "true", "null"])
def test_json_reads_give_the_empty_of_their_kind_for_anything_else(services, raw):
    kv = services.agent.updates_self.kv
    if raw is not None:
        kv.put(_common.REPORTS_KEY, raw)
        kv.put(_common.META_KEY, raw)
    lst, dct = kv.get_list(_common.REPORTS_KEY), kv.get_dict(_common.META_KEY)
    assert lst == ([1, 2] if raw == "[1, 2]" else []) and dct == {}
    assert kv.get_list(_common.REPORTS_KEY) is not lst and kv.get_dict(_common.META_KEY) is not dct


def test_report_windows_over_junk_start_a_new_history(services):
    m = services.agent.updates_self
    m.kv.put(_common.REPORTS_KEY, '{"chat": 1}')
    assert m.reports_pop() == [] and m.kv.get(_common.REPORTS_KEY) == "[]"
    m.kv.put(_common.REPORTS_KEY, '[[1, 2], "junk", [3]]')
    assert [(r.chat, r.message) for r in m.reports_pop()] == [(1, 2)]


# ── один экземпляр ───────────────────────────────────────────────────────────

def test_the_prior_methods_and_the_contract_call_one_module(services, monkeypatch):
    m = services.agent.updates_self
    assert isinstance(m, SelfUpdate) and services.agent.updates is not None and services.agent.updates.own is m
    assert not hasattr(agentports_updates_self, "module") and not hasattr(agentports_updates_server, "module")
    monkeypatch.setattr(m, "muted", lambda: True)
    assert services.updates_muted() is True, "прежний метод зовёт модуль сборки агента"
    services.agent.updates_self.mute_on()
    assert "_update_self" not in services.__dict__, "второй сборки у экземпляра нет"


def test_a_patch_on_the_instance_reaches_the_module_of_the_agent(services, monkeypatch):
    target = ghrel.Release(tag="v9.9.9", version=(9, 9, 9), body="", asset_url="u", sha256=SHA)
    monkeypatch.setattr(services, "update_next", lambda: target)
    got = services.agent.updates_self.check()
    assert got.target is not None and got.target.tag == "v9.9.9"


# ── обещание перезапуска: посмотреть без снятия ─────────────────────────────

def test_the_restart_promise_is_looked_at_without_taking_it(services):
    m = services.agent.updates_self
    assert services.peek_restart_wait() is False
    services.set_restart_wait(7, 42)
    assert services.peek_restart_wait() is True and m.restart_wait_peek() is True
    assert m.kv.get(_common.RESTART_WAIT_KEY) == "7:42", "проверка обещание не сняла"
    assert services.pop_restart_wait() == (7, 42) and services.peek_restart_wait() is False


def test_a_promise_that_does_not_parse_still_counts_as_set(services):
    """Прежде кнопка спрашивала сырое значение: любое непустое — перезапуск в пути."""
    services.agent.updates_self.kv.put(_common.RESTART_WAIT_KEY, "junk")
    assert services.peek_restart_wait() is True


# ── шаг сервера — в сборке агента ────────────────────────────────────────────

def test_the_step_is_assembled_next_to_the_set(services):
    agent = services.agent
    assert isinstance(agent.updates_server, ServerStep) and isinstance(agent.updates_server.p.fleet, FleetOfStep)
    assert agent.updates_server.p.fleet.lock() is order._LOCK, "замок такта — тот же объект процесса"
    assert agent.updates_server.p.memory.proc() == fleet_server.PROC


def test_the_set_and_the_step_call_each_other_without_the_prior_methods(fleet, monkeypatch):
    s = fleet.s
    for name in ("_fleet_server_wait", "_fleet_server_mark", "fleet_server_settled", "_fleet_rollback_begin",
                 "fleet_run_set"):
        monkeypatch.setattr(s, name, _boom(name))
    step, part = s.agent.updates_server, s.agent.fleet
    run: dict = {}
    part.p.hooks.server_mark(run, "apply", "v3.5.0")
    assert run["server"]["kind"] == "apply" and run["server"]["proc"] == fleet_server.PROC
    assert part.p.hooks.server_settled() is True and part.p.hooks.server_wait({}, fleet_ops.Out()) is False

    begun: list = []
    real = part.rollback_begin
    monkeypatch.setattr(part, "rollback_begin", lambda *a: (begun.append(a[3]), real(*a))[1])
    part.run_set({"state": "running", "steps": [["main", "v3.5.0"]], "tag": "v3.5.0", "id": "c0ffee11"})
    # ход шаг читает тем же шагом прежнего слоя, что и сам набор (на нём у гостевого экземпляра отказ)
    assert step.p.fleet.run()["id"] == "c0ffee11"
    assert step.settled() is True
    why = Reason(why="server_apply_failed", detail="internal")
    step.failed(why)
    assert begun == [why] and part.run()["state"] == "rolled_back"


def test_a_whole_step_of_the_set_goes_without_the_prior_step_methods(fleet, monkeypatch):
    for name in ("_fleet_server_wait", "_fleet_server_mark", "fleet_server_settled", "_fleet_rollback_begin"):
        monkeypatch.setattr(fleet.s, name, _boom(name))
    fleet.releases(rel("v3.4.0", both=True), rel("v3.5.0", both=True))
    fleet.slot(1)
    fleet.start()
    fleet.s.fleet_server_act(fleet.tick())
    assert fleet.applied == [("v3.5.0", True)] and fleet.run()["server"]["want"] == "v3.5.0"


def test_the_gateway_has_no_server_step(tmp_path):
    from awgbot.domain.gateway import GatewayServices
    from awgbot.infra.db import Database
    d = Database(str(tmp_path / "gw.db"))
    d.init_schema()
    try:
        gw = GatewayServices(d)
        assert not hasattr(gw.agent, "updates_server") and not hasattr(gw.agent, "fleet")
        assert isinstance(gw.agent.updates_self, SelfUpdate) and isinstance(gw.agent.updates_self.kv, store.Store)
    finally:
        d.close()


def test_the_guest_assembles_the_step_like_the_set(services, monkeypatch):
    from awgbot.domain.services import agentwire
    monkeypatch.setattr(config, "GUEST", True)
    built = agentwire.build(services)
    assert built.fleet is not None and isinstance(built.updates_server, ServerStep)

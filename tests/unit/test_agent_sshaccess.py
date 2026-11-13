"""Модуль порта входа агента (`sshaccess`) на подставных sshd, настройке порта и
фильтре: факт порта, владелец конфига, смена порта, такт расхождения и «вход
открыт всем».

Цена ошибки: sshd перезапущен до записи настройки — таблица держит прежний
порт, новый закрыт, сервер заперт; sshd не принял, а настройка осталась — фильтр
ждёт порт, на котором sshd нет; «не узнать» принято за «владельца нет» — порт
меняют в чужом файле, и программа-владелец вернёт его при первой генерации; за
«sshd не запущен» или «расхождения нет» — снятая отметка и повторная тревога;
отметка такта, поставленная без слова, — администратор не узнает, что заперт.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.actlog import ActionLog
from awgbot.agent.kernel.db import COUNTERS
from awgbot.agent.kernel.idem import DbIdem
from awgbot.agent.sshaccess import api as ssh_api
from awgbot.agent.sshaccess import store as ssh_store
from awgbot.agent.sshaccess.model import BUSY, FOREIGN_OWNER, SAME, SSHD, PortFact, SshNote
from awgbot.agent.sshaccess.ops import Allowed
from awgbot.proto.dispatch import Dispatcher, Session
from awgbot.proto.errors import ApiError
from awgbot.proto.frame import Meta, Request
from awgbot.proto.types import Port
from tests.sshstand import GENERATOR, OMV, Stand

pytestmark = pytest.mark.unit

DOWN = "DUMMY-core-refusal"


@pytest.fixture
def st(tmp_path):
    s = Stand(tmp_path / "a.db")
    yield s
    s.close()


def _why(e: pytest.ExceptionInfo[ApiError]) -> tuple[str, object]:
    return e.value.name, e.value.data.get("why")


# ── факт порта и владелец ────────────────────────────────────────────────────

@pytest.mark.parametrize("ports, listening, drift", [
    ([22], 22, False),
    ([2222, 22], 22, False),            # порт из настройки среди слушаемых — расхождения нет
    ([2222], 2222, True),
    ([], None, False),                  # sshd не запущен — не расхождение
])
def test_the_port_fact_prefers_the_configured_port(st, ports, listening, drift):
    st.sshd.ports = ports
    assert st.ssh.port() == PortFact(conf=Port(22), listening=listening, ports=ports, drift=drift, known=True)


def test_unknown_ports_are_not_a_stopped_sshd(st):
    st.sshd.down["listening"] = DOWN
    fact = st.ssh.port()
    assert (fact.known, fact.listening, fact.drift, fact.ports) == (False, None, False, [])


def test_an_unknown_owner_is_unavailable_not_no_owner(st):
    st.sshd.down["owner"] = DOWN
    with pytest.raises(ApiError) as e:
        st.ssh.owner()
    assert e.value.name == "unavailable" and e.value.data["detail"] == DOWN


def test_the_busy_port_names_the_process_and_an_unknown_answer_is_unavailable(st):
    st.sshd.busy = "nginx"
    assert st.ssh.port_busy(Port(8443)) == "nginx"
    st.sshd.down["busy"] = DOWN
    with pytest.raises(ApiError) as e:
        st.ssh.port_busy(Port(8443))
    assert e.value.name == "unavailable" and e.value.data["detail"] == DOWN


# ── смена порта ──────────────────────────────────────────────────────────────

def test_the_setting_goes_first_and_sshd_restarts_on_the_new_port(st):
    assert st.ssh.port_change(Port(2222)) == 22
    changes = [c for c in st.calls if c[0] in ("conf", "sshd")]
    assert changes == [("conf", 2222), ("sshd", 2222, 2222)], "sshd перезапущен до того, как таблица открыла порт"
    assert st.settings.port == 2222


def test_the_setting_returns_when_sshd_refuses_the_port(st):
    st.sshd.put_fail = "DUMMY-sshd-refusal"
    with pytest.raises(ApiError) as e:
        st.ssh.port_change(Port(2222))
    assert _why(e) == ("failed", SSHD) and e.value.data["detail"] == "DUMMY-sshd-refusal"
    assert [c for c in st.calls if c[0] == "conf"] == [("conf", 2222), ("conf", 22)]
    assert st.settings.port == 22, "фильтр ждёт порт, на котором sshd нет"


@pytest.mark.parametrize("owner", [GENERATOR, OMV])
def test_a_foreign_owner_refuses_the_change_with_the_screen_fields(st, owner):
    st.sshd.who = owner
    with pytest.raises(ApiError) as e:
        st.ssh.port_change(Port(2222))
    assert _why(e) == ("failed", FOREIGN_OWNER)
    assert (e.value.data["kind"], e.value.data["where"], e.value.data["listening"]) == (owner.kind, owner.where, 22)
    assert st.settings.port == 22 and not [c for c in st.calls if c[0] in ("conf", "sshd", "busy")]


def test_a_foreign_owner_with_unknown_ports_names_no_listening_port(st):
    st.sshd.who = GENERATOR
    st.sshd.down["listening"] = DOWN
    with pytest.raises(ApiError) as e:
        st.ssh.port_change(Port(2222))
    assert _why(e) == ("failed", FOREIGN_OWNER) and e.value.data["listening"] is None


def test_an_unknown_owner_changes_nothing(st):
    st.sshd.down["owner"] = DOWN
    with pytest.raises(ApiError) as e:
        st.ssh.port_change(Port(2222))
    assert e.value.name == "unavailable" and e.value.data["detail"] == DOWN
    assert st.settings.port == 22 and not [c for c in st.calls if c[0] in ("conf", "sshd", "busy")]


def test_the_same_port_is_refused_before_the_busy_check(st):
    with pytest.raises(ApiError) as e:
        st.ssh.port_change(Port(22))
    assert _why(e) == ("failed", SAME) and not [c for c in st.calls if c[0] in ("conf", "sshd", "busy")]


def test_a_busy_port_is_refused_with_its_process(st):
    st.sshd.busy = "nginx"
    with pytest.raises(ApiError) as e:
        st.ssh.port_change(Port(8443))
    assert _why(e) == ("failed", BUSY) and e.value.data["by"] == "nginx"
    assert st.settings.port == 22 and not [c for c in st.calls if c[0] in ("conf", "sshd")]


def test_the_same_and_busy_refusals_name_the_port(st):
    """Слова «порт N уже выбран» / «порт N уже занят» рисует тот, кто показывает: порт — в данных отказа."""
    with pytest.raises(ApiError) as e:
        st.ssh.port_change(Port(22))
    assert e.value.data["port"] == 22
    st.sshd.busy = "nginx"
    with pytest.raises(ApiError) as e:
        st.ssh.port_change(Port(8443))
    assert (e.value.data["port"], e.value.data["by"]) == (8443, "nginx")


def test_an_unknown_busy_answer_changes_nothing(st):
    st.sshd.down["busy"] = DOWN
    with pytest.raises(ApiError) as e:
        st.ssh.port_change(Port(8443))
    assert e.value.name == "unavailable" and st.settings.port == 22
    assert not [c for c in st.calls if c[0] in ("conf", "sshd")]


# ── такт: расхождение порта ──────────────────────────────────────────────────

def test_the_drift_with_no_owner_warns_once_per_port(st):
    st.filter.on = True
    assert st.ssh.drift_tick() == []
    st.sshd.ports = [2222]
    assert st.ssh.drift_tick() == [SshNote(what="port_locked", conf=Port(22), listening=Port(2222))]
    assert st.settings.port == 22, "владелец конфига — бот: не следуем"
    assert st.ssh.drift_tick() == [], "второй такт молчит"
    st.sshd.ports = [22]
    assert st.ssh.drift_tick() == [] and not st.key(ssh_store.DRIFT_SEEN)
    st.sshd.ports = [2222]
    assert len(st.ssh.drift_tick()) == 1, "новое расхождение — новое предупреждение"


def test_the_drift_is_not_told_while_the_filter_is_off(st):
    st.sshd.ports = [2222]
    assert st.ssh.drift_tick() == []
    assert not st.key(ssh_store.DRIFT_SEEN) and ("owner",) not in st.calls


def test_a_foreign_owner_is_followed_by_the_setting(st):
    st.filter.on = True
    st.sshd.who = OMV
    st.sshd.ports = [2222]
    assert st.ssh.drift_tick() == [SshNote(what="port_followed", conf=Port(22), listening=Port(2222), owner="omv")]
    assert st.settings.port == 2222 and st.key(ssh_store.DRIFT_SEEN) == "2222"


def test_unknown_ports_keep_the_mark(st):
    st.filter.on = True
    st.sshd.ports = [2222]
    assert len(st.ssh.drift_tick()) == 1
    st.sshd.down["listening"] = DOWN
    assert st.ssh.drift_tick() == [] and st.key(ssh_store.DRIFT_SEEN) == "2222", "отметка снята по «не узнать»"
    del st.sshd.down["listening"]
    assert st.ssh.drift_tick() == [], "тот же порт назван второй раз"


def test_an_unknown_owner_postpones_the_decision_without_a_mark(st, caplog):
    st.filter.on = True
    st.sshd.ports = [2222]
    st.sshd.down["owner"] = DOWN
    assert st.ssh.drift_tick() == []
    assert not st.key(ssh_store.DRIFT_SEEN) and st.settings.port == 22
    assert any(DOWN in r.getMessage() for r in caplog.records), "отказ не попал в журнал"
    del st.sshd.down["owner"]
    assert len(st.ssh.drift_tick()) == 1


# ── такт: вход открыт всем ───────────────────────────────────────────────────

SILENT = Allowed(allow=("dyn.example.org",), unresolved=("dyn.example.org",))


def test_silent_names_are_told_once_per_set_and_the_mark_clears(st):
    st.filter.on = True
    st.filter.got = SILENT
    assert st.ssh.open_tick() == [SshNote(what="open_to_all", names=("dyn.example.org",))]
    assert st.ssh.open_tick() == [], "тот же состав имён — второй раз не говорим"
    st.filter.got = Allowed(allow=("dyn.example.org",), allow4=("203.0.113.9/32",))
    assert st.ssh.open_tick() == [] and not st.key(ssh_store.OPEN_SEEN)
    st.filter.got = SILENT
    assert len(st.ssh.open_tick()) == 1, "починилось и снова легло — сказать снова"


def test_a_new_set_of_silent_names_is_told_again(st):
    st.filter.on = True
    st.filter.got = SILENT
    assert len(st.ssh.open_tick()) == 1
    st.filter.got = Allowed(allow=("b.example.org", "a.example.org"), unresolved=("b.example.org", "a.example.org"))
    notes = st.ssh.open_tick()
    assert notes == [SshNote(what="open_to_all", names=("b.example.org", "a.example.org"))]
    assert st.key(ssh_store.OPEN_SEEN) == "a.example.org,b.example.org"


@pytest.mark.parametrize("case", ["off", "empty", "literal", "held"])
def test_nothing_is_told_when_the_entry_is_not_open_by_silent_names(st, case):
    st.filter.on = case != "off"
    st.filter.got = {"off": SILENT, "empty": Allowed(),
                     "literal": Allowed(allow=("dyn.example.org", "198.51.100.4"), allow4=("198.51.100.4/32",),
                                        unresolved=("dyn.example.org",)),
                     "held": Allowed(allow=("dyn.example.org",), allow4=("203.0.113.9/32",))}[case]
    assert st.ssh.open_tick() == [] and not st.key(ssh_store.OPEN_SEEN)


def test_names_are_not_resolved_while_the_filter_is_off(st):
    st.filter.got = SILENT
    assert st.ssh.open_tick() == [] and st.filter.asked == 0


def test_the_tick_is_both_halves(st):
    st.filter.on = True
    st.filter.got = SILENT
    st.sshd.ports = [2222]
    assert [n.what for n in st.ssh.tick()] == ["port_locked", "open_to_all"]
    assert st.ssh.tick() == []


# ── записи такта ─────────────────────────────────────────────────────────────

def test_marks_are_counters_and_a_quiet_tick_commits_nothing(st):
    kinds: list[str] = []
    st.kernel.on_commit(kinds.append)
    st.filter.on = True
    st.filter.got = SILENT
    st.sshd.ports = [2222]
    st.ssh.tick()
    assert kinds == [COUNTERS, COUNTERS], "отметка такта записана как данные установки"
    before = st.kernel.commits
    st.ssh.tick()
    assert st.kernel.commits == before, "такт без изменений стоит коммитов"
    st.sshd.ports = [22]
    st.filter.got = Allowed()
    st.ssh.tick()
    assert (st.key(ssh_store.DRIFT_SEEN), st.key(ssh_store.OPEN_SEEN)) == ("", "")
    before = st.kernel.commits
    st.ssh.tick()
    assert st.kernel.commits == before, "снятая отметка снимается каждый такт"


def test_a_tick_on_an_empty_base_creates_no_keys(st):
    st.ssh.tick()
    assert st.key(ssh_store.DRIFT_SEEN) is None and st.key(ssh_store.OPEN_SEEN) is None


# ── провод ───────────────────────────────────────────────────────────────────

def _dispatcher(st):
    d = Dispatcher(classes=frozenset({"bot"}), primary=frozenset({"bot"}), greeter=None,
                   actor_rules={"bot": ("telegram:",)}, idem=DbIdem(st.kernel), on_act=ActionLog(st.kernel).on_act,
                   read_scope=st.kernel.snapshot)
    d.add("sshaccess", ssh_api.Api, st.ssh)
    return d


def test_answers_and_refusals_go_over_the_wire(st):
    d = _dispatcher(st)
    s = Session("bot")
    st.sshd.who = OMV
    st.sshd.ports = [2222]
    asks = [("sshaccess.port", {}), ("sshaccess.owner", {}), ("sshaccess.port_change", {"port": 2200}),
            ("sshaccess.port_change", {"port": 70000})]
    got = [d.handle(s, Request(m, p, Meta("telegram:100", idem=f"k{n}"), n))[0] for n, (m, p) in enumerate(asks, 1)]
    assert got[0].error is None and got[0].result["listening"] == 2222 and got[0].result["drift"] is True
    assert got[1].error is None and got[1].result["kind"] == "omv"
    assert got[2].error is not None and got[2].error.data["why"] == FOREIGN_OWNER
    assert got[3].error is not None and got[3].error.name == "invalid", "порт вне 1…65535 дошёл до sshd"
    assert st.settings.port == 22


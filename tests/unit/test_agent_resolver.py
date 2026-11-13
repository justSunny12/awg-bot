"""Модуль резолвера пользователей агента (`resolver`) на подставных хосте и
настройках: режим и решение администратора, шаги переезда на новый интерфейс,
дополнение юнита, такт здоровья.

Цена ошибки: двойники, рождённые раньше, чем резолвер слушает их адрес, —
конфиг уезжает человеку с мёртвым DNS; отказ службы хоста, принятый за «не
нужно», — то же молча; решение, стёртое отменой переезда, — следующий переезд
не переводит людей на свой резолвер; тревога с первого молчания — критичное
сообщение будит администратора из-за одной потерянной датаграммы; тревога,
повторённая на каждом такте, — шум, и настоящую пропускают; запись отметок
такта как данных — пакет переезда второму серверу собирается каждые пять минут.
"""
from __future__ import annotations

import logging

import pytest

from awgbot.agent.kernel import state, tables
from awgbot.agent.kernel.db import COUNTERS, DATA, Kernel
from awgbot.agent.resolver import store as rs
from awgbot.agent.resolver.model import ResolverInfo, ResolverNote
from awgbot.agent.resolver.ops import Ports, Refused, Resolver
from awgbot.proto.errors import ApiError

pytestmark = pytest.mark.unit

OWN = "10.8.1.1"
TWIN = "10.9.1.1"
PUBLIC1, PUBLIC2 = "198.51.100.53", "203.0.113.53"


class Host:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.addrs: list[str] = []
        self.alive: dict[str, bool] = {}
        self.unit: bool | None = True
        self.refuse: set[str] = set()                # имена просьб, которым служба хоста отказывает
        self.dropin_out = ""

    def installed(self) -> bool:
        return bool(self.addrs)

    def is_private(self, addr: str) -> bool:
        return addr.startswith("10.")

    def addr_of(self, prefix: str) -> str:
        return f"{prefix}.1" if prefix else ""

    def probe(self, addr: str) -> bool:
        self.calls.append(("probe", addr))
        return self.alive.get(addr, False)

    def unit_active(self) -> bool | None:
        return self.unit

    def _ask(self, name: str, addr: str) -> None:
        self.calls.append((name, addr))
        if name in self.refuse:
            raise Refused(f"DUMMY-refusal-{name}")

    def listen(self, addr: str) -> None:
        self._ask("listen", addr)
        self.addrs.append(addr)

    def unlisten(self, addr: str) -> None:
        self._ask("unlisten", addr)
        self.addrs = [a for a in self.addrs if a != addr]

    def ensure_dropin(self) -> str:
        self._ask("dropin", "")
        return self.dropin_out


class Settings:
    def __init__(self) -> None:
        self.dns1, self.dns2 = OWN, OWN
        self.prefix = "10.8.1"
        self.mig = ""
        self.writes: list[tuple[str, str]] = []

    def dns(self) -> tuple[str, str]:
        return self.dns1, self.dns2

    def dns_put(self, addr: str) -> None:
        self.writes.append(("dns", addr))
        self.dns1 = self.dns2 = addr

    def subnet_prefix(self) -> str:
        return self.prefix

    def migration_dns(self) -> str:
        return self.mig

    def migration_dns_put(self, addr: str) -> None:
        self.writes.append(("migration_dns", addr))
        self.mig = addr


class Stand:
    def __init__(self, path) -> None:
        self.kernel = Kernel(path, busy_timeout_ms=50)
        with self.kernel.tx(immediate=True):
            tables.ensure_state(self.kernel.conn())
        self.host = Host()
        self.settings = Settings()
        self.kinds: list[str] = []
        self.kernel.on_commit(self.kinds.append)
        self.mod = Resolver(self.kernel, ports=Ports(host=self.host, settings=self.settings))

    def key(self, key: str) -> str | None:
        return state.get(self.kernel.conn(), key)

    def public(self) -> None:
        self.settings.dns1, self.settings.dns2 = PUBLIC1, PUBLIC2

    def asked(self, name: str) -> list[str]:
        return [a for n, a in self.host.calls if n == name]


@pytest.fixture
def st(tmp_path):
    s = Stand(tmp_path / "a.db")
    yield s
    s.kernel.close()


# ── состояние и решение ──────────────────────────────────────────────────────

def test_info_says_the_mode_the_target_of_the_current_subnet_the_decision_and_whether_it_is_installed(st):
    st.host.addrs = [OWN]
    assert st.mod.info() == ResolverInfo(dns1=OWN, dns2=OWN, target=OWN, mode="private", decision="", installed=True)
    st.settings.dns2 = PUBLIC1
    st.settings.prefix = "10.20.0"
    st.host.addrs = []
    st.mod.decision_put("dismissed")
    assert st.mod.info() == ResolverInfo(dns1=OWN, dns2=PUBLIC1, target="10.20.0.1", mode="public",
                                         decision="dismissed", installed=False), "один публичный — утечка есть"


@pytest.mark.parametrize("value", ["pending", "dismissed", ""])
def test_the_decision_lies_in_its_key_and_is_written_as_data(st, value):
    st.mod.decision_put("dismissed" if value == "" else "")
    st.kinds.clear()
    st.mod.decision_put(value)
    assert st.key(rs.DECISION) == value and st.mod.info().decision == value
    assert st.kinds == [DATA], "решение — данные пользователей: пакет переезда второму серверу обновляется"


def test_the_same_decision_is_not_written_again(st):
    st.mod.decision_put("pending")
    before = st.kernel.conn().total_changes
    st.mod.decision_put("pending")
    assert st.kernel.conn().total_changes == before, "запись того же — лишнее событие журнала пары"


def test_a_decision_out_of_the_list_is_invalid_and_nothing_is_written(st):
    with pytest.raises(ApiError) as e:
        st.mod.decision_put("maybe")                          # type: ignore[arg-type]
    assert (e.value.name, e.value.data["why"]) == ("invalid", "not_listed")
    assert st.key(rs.DECISION) is None


def test_the_offer_is_due_only_for_a_public_address_without_any_decision(st):
    assert not st.mod.offer_due(), "свой резолвер уже стоит"
    st.public()
    assert st.mod.offer_due()
    for value in ("pending", "dismissed"):
        st.mod.decision_put(value)
        assert not st.mod.offer_due(), value
    with st.kernel.tx():
        state.put(st.kernel.conn(), rs.DECISION, "DUMMY-foreign")
    assert not st.mod.offer_due(), "любое записанное решение гасит предложение"
    assert st.mod.info().decision == "", "значение не из перечня в ответ не идёт"


def test_twins_get_the_own_resolver_when_the_address_is_private_already_or_the_admin_decided_to_move(st):
    assert st.mod.for_migration(), "приватный адрес умрёт со старым интерфейсом — новый обязателен"
    st.public()
    assert not st.mod.for_migration()
    st.mod.decision_put("dismissed")
    assert not st.mod.for_migration()
    st.mod.decision_put("pending")
    assert st.mod.for_migration()


# ── переезд ──────────────────────────────────────────────────────────────────

def test_migration_start_listens_on_the_new_address_before_it_is_written_for_twins(st):
    assert st.mod.on_migration_start("10.9.1") == TWIN
    assert st.asked("listen") == [TWIN] and st.settings.writes == [("migration_dns", TWIN)]
    assert st.host.calls.index(("listen", TWIN)) == 0


def test_migration_start_without_need_touches_neither_the_host_nor_the_settings(st):
    st.public()
    assert st.mod.on_migration_start("10.9.1") is None
    assert st.host.calls == [] and st.settings.writes == []


def test_a_refusal_on_migration_start_is_unavailable_with_its_words_and_no_address_for_twins(st):
    st.host.refuse = {"listen"}
    with pytest.raises(ApiError) as e:
        st.mod.on_migration_start("10.9.1")
    assert e.value.name == "unavailable" and e.value.data == {"via": "core", "detail": "DUMMY-refusal-listen"}
    assert st.settings.writes == [], "адрес двойников записан без резолвера на нём"


def test_promote_switches_both_fields_drops_the_old_address_and_wipes_the_decision(st):
    st.host.addrs = [OWN, TWIN]
    st.settings.mig = TWIN
    st.mod.decision_put("pending")
    assert st.mod.on_promote("10.8.1") == TWIN
    assert st.settings.writes == [("dns", TWIN), ("migration_dns", "")]
    assert st.asked("unlisten") == [OWN] and st.host.addrs == [TWIN]
    assert st.key(rs.DECISION) == "", "решение исполнено"


def test_promote_keeps_the_address_when_the_old_one_is_the_same(st):
    st.settings.mig = OWN
    assert st.mod.on_promote("10.8.1") == OWN
    assert st.asked("unlisten") == []


def test_promote_without_an_address_for_twins_does_nothing(st):
    st.mod.decision_put("pending")
    assert st.mod.on_promote("10.8.1") is None
    assert st.settings.writes == [] and st.host.calls == [] and st.key(rs.DECISION) == "pending"


def test_a_refusal_on_promote_is_a_journal_line_and_the_fields_are_switched_anyway(st, caplog):
    st.settings.mig = TWIN
    st.host.refuse = {"unlisten"}
    with caplog.at_level(logging.WARNING, logger="awgbot.domain.privatedns"):
        assert st.mod.on_promote("10.8.1") == TWIN
    assert st.settings.dns() == (TWIN, TWIN) and st.settings.mig == ""
    assert "DUMMY-refusal-unlisten" in caplog.text and OWN in caplog.text


def test_cancel_drops_the_address_for_twins_and_keeps_the_decision(st, caplog):
    st.host.addrs = [OWN, TWIN]
    st.settings.mig = TWIN
    st.mod.decision_put("pending")
    st.mod.on_cancel()
    assert st.settings.mig == "" and st.asked("unlisten") == [TWIN]
    assert st.key(rs.DECISION) == "pending", "решение ждёт следующего переезда"
    st.host.calls.clear()
    st.mod.on_cancel()
    assert st.host.calls == [], "ключ переезда пуст — снимать нечего"
    st.settings.mig = TWIN
    st.host.refuse = {"unlisten"}
    with caplog.at_level(logging.WARNING, logger="awgbot.domain.privatedns"):
        st.mod.on_cancel()
    assert st.settings.mig == "" and "DUMMY-refusal-unlisten" in caplog.text


# ── дополнение юнита ─────────────────────────────────────────────────────────

def test_the_dropin_is_asked_only_when_the_resolver_is_installed_and_a_refusal_does_not_go_up(st, caplog):
    st.mod.ensure_dropin()
    assert st.asked("dropin") == [], "резолвера нет — не зовём"
    st.host.addrs = [OWN]
    st.host.dropin_out = "DUMMY-first\nDUMMY-last\n"
    with caplog.at_level(logging.INFO, logger="awgbot.domain.privatedns"):
        st.mod.ensure_dropin()
    assert st.asked("dropin") == [""] and "DUMMY-last" in caplog.text and "DUMMY-first" not in caplog.text
    st.host.refuse = {"dropin"}
    st.mod.ensure_dropin()
    assert "DUMMY-refusal-dropin" in caplog.text


# ── такт ─────────────────────────────────────────────────────────────────────

def test_the_alarm_comes_on_the_second_silence_in_a_row_once_and_the_recovery_is_one_word(st):
    st.host.unit = False
    assert st.mod.tick() is None, "первый такт молчания — ждём второго"
    assert st.key(rs.FAILED) == "1"
    assert st.mod.tick() == ResolverNote(what="down", addrs=[OWN], hint="unit_inactive")
    assert st.mod.tick() is None, "повторное молчание — не повторная тревога"
    st.host.alive[OWN] = True
    assert st.mod.tick() == ResolverNote(what="restored", addrs=[OWN], hint="")
    assert st.mod.tick() is None
    assert (st.key(rs.ALERTED), st.key(rs.FAILED)) == ("0", "0")


@pytest.mark.parametrize("unit, hint", [(True, "no_answer"), (None, "no_answer"), (False, "unit_inactive")])
def test_the_hint_says_unit_inactive_only_when_the_unit_is_known_to_be_down(st, unit, hint):
    st.host.unit = unit
    st.mod.tick()
    note = st.mod.tick()
    assert note is not None and note.hint == hint, "«не узнать» — не «юнит лежит»"


def test_one_silent_tick_followed_by_an_answer_is_no_alarm_and_no_recovery(st):
    st.settings.dns2 = "10.8.1.2"
    assert st.mod.tick() is None
    st.host.alive = {OWN: True, "10.8.1.2": True}
    assert st.mod.tick() is None, "ответил на следующем такте — тревоги не было, и «снова» нет"
    st.host.alive = {}
    assert st.mod.tick() is None
    note = st.mod.tick()
    assert note is not None and note.addrs == [OWN, "10.8.1.2"]


def test_a_public_address_is_not_probed_and_resets_the_silence_count(st):
    assert st.mod.tick() is None and st.key(rs.FAILED) == "1"
    st.public()
    st.host.calls.clear()
    assert st.mod.tick() is None and st.host.calls == [], "публичный DNS — не наша зона"
    assert st.key(rs.FAILED) == "0"
    st.settings.dns1 = st.settings.dns2 = OWN
    assert st.mod.tick() is None, "первый отказ после возврата в private — не тревога"
    assert st.mod.tick() is not None


def test_one_address_in_both_fields_is_probed_once(st):
    st.host.alive[OWN] = True
    st.mod.tick()
    assert st.asked("probe") == [OWN]


def test_the_marks_of_the_tick_are_counters_and_an_unchanged_tick_writes_nothing(st):
    st.kinds.clear()
    st.mod.tick()
    st.mod.tick()
    assert st.kinds and set(st.kinds) == {COUNTERS}, st.kinds
    st.host.alive[OWN] = True
    st.mod.tick()
    before = st.kernel.conn().total_changes
    st.mod.tick()
    assert st.kernel.conn().total_changes == before, "такт без перемен пишет в базу"


# ── слова такта и соседи финала — у модуля ────────────────────────────────────
# Такт, вызванный мимо прежней обёртки (провод), молчит — критичная тревога о резолвере не уходит;
# отметка «сказано» без события — тревога не повторится никогда; резолвер администратора не подтянут
# на новый адрес при финале — у его устройств нет DNS до следующего старта.

def _spoken(st: Stand):
    from awgbot.agent.kernel.events import Events
    with st.kernel.tx(immediate=True):
        tables.ensure_services(st.kernel.conn())
    q = Events(st.kernel, strict=True)
    return q, Resolver(st.kernel, ports=Ports(host=st.host, settings=st.settings), events=q)


@pytest.mark.parametrize("unit, variant", [(False, "unit_inactive"), (None, "no_answer")])
def test_the_alarm_and_the_recovery_are_events_of_the_module(st, unit, variant):
    from awgbot.proto import events as ev
    from tests import eventkit
    q, mod = _spoken(st)
    st.host.unit = unit
    mod.tick()
    assert eventkit.queued(q) == [], "первое молчание — без слова"
    mod.tick()
    mod.tick()
    (down,) = eventkit.queued(q)
    assert (down.kind, down.variant, down.fields) == (ev.evt_dns_resolver_down, variant, {"addresses": [OWN]})
    st.host.alive[OWN] = True
    mod.tick()
    assert eventkit.said_names(q)[-1] == ev.evt_dns_resolver_restored
    assert eventkit.queued(q, ev.evt_dns_resolver_restored)[0].fields == {"addresses": [OWN]}


def test_promote_pulls_the_admin_resolver_after_the_fields_and_its_refusal_is_a_journal_line(st, caplog):
    done: list[object] = []

    def follow() -> None:
        done.append(st.settings.dns())
        raise RuntimeError("DUMMY-admin-dns")
    mod = Resolver(st.kernel, ports=Ports(host=st.host, settings=st.settings, admin_follow=follow))
    st.settings.mig = TWIN
    with caplog.at_level(logging.WARNING, logger="awgbot.domain.privatedns"):
        assert mod.on_promote("10.8.1") == TWIN
    assert done == [(TWIN, TWIN)], "резолвер администратора подтянут до записи нового адреса"
    assert "DUMMY-admin-dns" in caplog.text
    done.clear()
    st.settings.mig = ""
    assert mod.on_promote("10.8.1") is None and done == [], "переезд без своего DNS — подтягивать нечего"

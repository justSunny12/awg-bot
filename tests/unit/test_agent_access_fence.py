"""Ограждение у модуля прав: на сервере, лишённом кворума, действие вне перечня политики
отказывает до тела, кто бы его ни звал.

- таблица по всем действиям всех договоров агента, открытым с провода: действие либо
  помечено в политике (`Rule.fenced`) и проходит, либо слышит `denied{fenced}`;
- перечень помеченных закрыт: это действия раздела «🛟 Резерв» и подтверждение показа
  событий терминалу — новая пометка требует строки здесь;
- чтения ограждение не закрывает и порт о нём не спрашивают;
- порт не ответил — действие отказывает `unavailable{fence}`, а не проходит;
- порта нет (сборка без пары серверов) — проверки нет;
- отказ ограждения слышит только тот, кому действие иначе можно: без роли — `role`,
  не тем поставщиком — `via`; о чужой цели под ограждением не узнать;
- на настоящем диспетчере: тело не вызвано, в журнале действий и под ключом повтора
  ничего не осталось (после возврата кворума тот же ключ исполняется), терминал и ключ
  API слышат одно, отказ приходит раньше разбора аргументов.

Цена ошибки: загородка только в боте — терминал, ключ API или новая кнопка снимают пир
на хосте, а строку в базе под ограждением уже не удаляют; непомеченное действие раздела
«🛟 Резерв» — администратор не может вернуть кворум и увести пользователей; порт, чей
сбой открывает действие, — ограждение снимается ошибкой чтения.
"""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Callable

import pytest

from awgbot.agent.access import api as access_api
from awgbot.agent.access.model import FENCE_UNREAD, FENCED, OWNER, ROLE, VIA
from awgbot.agent.access.ops import Access, key_owner
from awgbot.agent.access.policy import POLICY, STAFF, Rule
from awgbot.agent.identity import api as identity_api
from awgbot.agent.identity.ops import Identity
from awgbot.agent.kernel import tables
from awgbot.agent.kernel.actlog import ActionLog
from awgbot.agent.kernel.clock import Clock
from awgbot.proto import hello
from awgbot.proto.dispatch import Dispatcher, Session
from awgbot.proto.errors import ApiError
from awgbot.proto.frame import Meta, Request
from awgbot.proto.ops import act, kind_of, read
from tests.accessstand import FOREIGN_DEVICE, SESSION, AccessStand, Owners
from tests.identstand import Stand, tg
from tests.unit.test_agent_access_policy import contracts, operations

pytestmark = pytest.mark.unit

# Действия, которые исполняются и без кворума. Раздел «🛟 Резерв» — им возвращают кворум и
# уводят пользователей; подтверждение показа событий — о потере кворума терминал узнаёт очередью.
ALLOWED = frozenset({
    "reserve.accept_go", "reserve.c9_drop", "reserve.code_mail", "reserve.code_renew", "reserve.code_show",
    "reserve.code_shown", "reserve.dns_check", "reserve.dns_provider_next", "reserve.dns_token_put",
    "reserve.evict", "reserve.force", "reserve.guest_back", "reserve.invite", "reserve.invite_cancel",
    "reserve.invite_message_put", "reserve.move", "reserve.pair_code", "reserve.peer_admin_opened",
    "reserve.pult_give", "reserve.ready_put", "reserve.rearm", "reserve.return_put", "reserve.return_start",
    "reserve.rf_mine_put", "reserve.unpair",
    "notify.eventq.ack",
})

OPS = operations(contracts())


def _wire(kind: str) -> list[str]:
    """Операции вида `kind`, открытые с провода хоть кому-то (не «для своих»)."""
    return sorted(name for name, fn in OPS.items()
                  if kind_of(fn) == kind and (POLICY[name].roles or POLICY[name].anyone))


ACTS, READS = _wire("act"), _wire("read")


def op(name: str, kind: str = "act") -> Any:
    return SimpleNamespace(name=name, kind=kind)


def caller(stand: AccessStand, rule: Rule) -> str:
    """Актор, которому операция открыта: роль и поставщик — по записи политики."""
    who = stand.people.actors
    if rule.anyone:
        return str(who["stranger"] if not rule.via or "telegram" in rule.via else who["admin_cli"])
    if "admin" in rule.roles:
        return str(who["admin_tg"] if not rule.via or "telegram" in rule.via else who["admin_cli"])
    assert rule.roles == frozenset({"peer_admin"}), rule
    return str(who["peer_admin"])


class Port:
    """Порт «лишён ли сервер кворума»: ответ под рукой теста, обращения считаются."""

    def __init__(self, on: bool = True) -> None:
        self.on = on
        self.broken = False
        self.asked = 0

    def __call__(self) -> bool:
        self.asked += 1
        if self.broken:
            raise RuntimeError("DUMMY")
        return self.on


@pytest.fixture
def stand(tmp_path):
    s = AccessStand(tmp_path / "a.db")
    yield s
    s.close()


def guarded(stand: AccessStand, port: Callable[[], bool] | None) -> Access:
    return Access(identity=stand.ident, owners=stand.owners, snapshot=stand._snapshot, fenced=port)


def refusal(fn: Callable[[], object]) -> tuple[str, object] | None:
    try:
        fn()
    except ApiError as e:
        return e.name, e.data.get("why")
    return None


# ── таблица по политике ─────────────────────────────────────────────────────

def test_the_tables_are_not_empty():
    assert len(ACTS) > 100 and len(READS) > 100, (len(ACTS), len(READS))
    assert "devices.remove" in ACTS and "reserve.move" in ACTS and "reserve.fenced" in READS


@pytest.mark.parametrize("name", ACTS)
def test_an_action_is_either_marked_or_refused_while_fenced(stand, name):
    rule = POLICY[name]
    access = guarded(stand, Port(True))
    got = refusal(lambda: access.authorize(SESSION, caller(stand, rule), op(name)))
    assert got == (None if rule.fenced else ("denied", FENCED)), (name, got)


@pytest.mark.parametrize("name", ACTS)
def test_without_the_fence_every_action_passes_as_before(stand, name):
    access = guarded(stand, Port(False))
    assert refusal(lambda: access.authorize(SESSION, caller(stand, POLICY[name]), op(name))) is None


def test_the_marked_list_is_closed_and_names_only_actions_open_on_the_wire():
    marked = {name for name, rule in POLICY.items() if rule.fenced}
    assert marked == ALLOWED, (sorted(marked - ALLOWED), sorted(ALLOWED - marked))
    assert marked <= set(ACTS), f"пометка на чтении или на операции для своих: {sorted(marked - set(ACTS))}"


def test_every_reserve_action_open_on_the_wire_is_marked():
    """Раздел «🛟 Резерв» открыт лишённому кворума целиком: непомеченное действие раздела —
    кнопка, которой администратор не вернёт кворум."""
    assert {n for n in ACTS if n.startswith("reserve.")} == {n for n in ALLOWED if n.startswith("reserve.")}


def test_reads_are_never_closed_and_do_not_ask_the_port(stand):
    port = Port(True)
    access = guarded(stand, port)
    refused = {name: got for name in READS
               if (got := refusal(lambda: access.authorize(SESSION, caller(stand, POLICY[name]), op(name, "read"))))}
    assert refused == {} and port.asked == 0, (refused, port.asked)


# ── порт ────────────────────────────────────────────────────────────────────

def test_a_port_that_fails_refuses_the_action_as_unavailable(stand, caplog):
    port = Port(False)
    port.broken = True
    access = guarded(stand, port)
    admin = stand.people.actors["admin_tg"]
    assert refusal(lambda: access.authorize(SESSION, admin, op("devices.remove"))) == ("unavailable", FENCE_UNREAD)
    assert "devices.remove" in caplog.text, "сбой порта не попал в журнал"


def test_a_failing_port_is_not_asked_for_marked_actions_and_reads(stand):
    port = Port(False)
    port.broken = True
    access = guarded(stand, port)
    admin = stand.people.actors["admin_tg"]
    assert refusal(lambda: access.authorize(SESSION, admin, op("reserve.move"))) is None
    assert refusal(lambda: access.authorize(SESSION, admin, op("devices.get", "read"))) is None
    assert port.asked == 0


def test_without_a_port_nothing_is_checked(stand):
    """Сборка без пары серверов: ограждения не бывает — и вид операции проверке не нужен."""
    access = guarded(stand, None)
    admin = stand.people.actors["admin_tg"]
    assert refusal(lambda: access.authorize(SESSION, admin, SimpleNamespace(name="devices.remove"))) is None


def test_the_port_is_asked_on_every_action_and_the_lifted_fence_lets_it_through(stand):
    port = Port(True)
    access = guarded(stand, port)
    admin = stand.people.actors["admin_tg"]
    assert refusal(lambda: access.authorize(SESSION, admin, op("devices.remove"))) == ("denied", FENCED)
    port.on = False
    assert refusal(lambda: access.authorize(SESSION, admin, op("devices.remove"))) is None
    assert port.asked == 2


# ── кто слышит отказ ────────────────────────────────────────────────────────

@pytest.mark.parametrize("who", ["admin_tg", "admin_cli", "key_admin", "user", "key_user", "holder"])
def test_every_kind_of_actor_hears_the_fence(stand, who):
    access = guarded(stand, Port(True))
    actor = stand.people.actors[who]
    assert refusal(lambda: access.authorize(SESSION, actor, op("devices.remove"))) == ("denied", FENCED)


def test_who_may_not_call_the_action_does_not_learn_about_the_fence(stand):
    port = Port(True)
    access = guarded(stand, port)
    who = stand.people.actors
    assert refusal(lambda: access.authorize(SESSION, who["stranger"], op("devices.remove"))) == ("denied", ROLE)
    assert refusal(lambda: access.authorize(SESSION, who["admin_tg"], op("firewall.sync"))) == ("denied", VIA)
    assert port.asked == 0, "порт спрошен о том, кому действие и так закрыто"


def test_the_fence_is_heard_before_the_target_is_looked_at(stand):
    """Под ограждением чужая цель неотличима от своей: отказ — раньше разбора аргументов;
    без ограждения чужое устройство — `owner`, как было."""
    port = Port(True)
    access = guarded(stand, port)
    user = stand.people.actors["user"]
    assert refusal(lambda: access.authorize(SESSION, user, op("devices.remove"))) == ("denied", FENCED)
    port.on = False
    access.authorize(SESSION, user, op("devices.remove"))
    assert refusal(lambda: access.authorize_args(SESSION, user, op("devices.remove"),
                                                 {"device": FOREIGN_DEVICE})) == ("denied", OWNER)


# ── настоящий диспетчер ─────────────────────────────────────────────────────

CLASSES = frozenset({"bot", "cli"})
ACTOR_RULES = {"bot": ("telegram:",), "cli": ("cli:root",)}
PARTS = {"bot": frozenset({"bot"}), "cli": frozenset({"cli"})}


class Things:
    """Подставной модуль: действие вне перечня, действие перечня, чтение."""

    def __init__(self) -> None:
        self.done: list[str] = []

    @act
    def tidy(self, device: int) -> bool:
        self.done.append(f"tidy:{device}")
        return True

    @act
    def rescue(self) -> bool:
        self.done.append("rescue")
        return True

    @read
    def peek(self) -> int:
        self.done.append("peek")
        return 7


WITH_THINGS = {**POLICY, "things.tidy": Rule(roles=STAFF), "things.rescue": Rule(roles=STAFF, fenced=True),
               "things.peek": Rule(roles=STAFF)}


class Wire:
    """Идентичность, права с портом ограждения, журнал действий и привет с ключом — на диспетчере."""

    def __init__(self, path) -> None:
        self.ids = Stand(path)
        self.kernel = self.ids.kernel
        with self.kernel.tx(immediate=True):
            tables.ensure_services(self.kernel.conn())
        self.ident = Identity(self.kernel, clock=Clock(now=lambda: self.ids.at),
                              completes={"profile": lambda c: None, "holder": lambda c: None})
        self.port = Port(True)
        self.access = Access(identity=self.ident, owners=Owners(), policy=WITH_THINGS,
                             snapshot=self.kernel.snapshot, fenced=self.port)
        greeter = hello.Greeter("agent", parts=PARTS, key_owner=key_owner(self.ident), keyed=frozenset({"cli"}))
        self.d = Dispatcher(classes=CLASSES, primary=CLASSES, greeter=greeter, actor_rules=ACTOR_RULES,
                            authorize=self.access.authorize, authorize_args=self.access.authorize_args,
                            on_act=ActionLog(self.kernel, target_of=self.access.target_of).on_act,
                            read_scope=self.kernel.snapshot)
        self.d.add("identity", identity_api.Api, self.ident)
        self.d.add("access", access_api.Api, self.access)
        self.things = Things()
        self.d.add("things", self.things)
        self.ids.actor = "cli:root"
        admin = self.ids.ident.admin_put([tg(1, "Анна")]).id
        self.key = self.ids.ident.apikey_issue(admin)
        self.n = 0

    def session(self, client: str, key: str = "") -> Session:
        s = Session(client)
        resp, _ = self.d.handle(s, Request("hello", hello.request_params(client, key=key), Meta(), 0))
        assert resp is not None and resp.error is None, resp
        return s

    def call(self, s: Session, method: str, params: dict, actor: str, idem: str | None = None):
        self.n += 1
        resp, _ = self.d.handle(s, Request(method, dict(params), Meta(actor, idem=idem), self.n))
        assert resp is not None
        return (resp.error.name, resp.error.data.get("why")) if resp.error is not None else resp.result

    def journal(self) -> list[tuple]:
        return [tuple(r) for r in self.kernel.conn().execute("SELECT actor, op, outcome FROM action_log ORDER BY id")]

    def close(self) -> None:
        self.ids.close()


@pytest.fixture
def wire(tmp_path):
    w = Wire(tmp_path / "w.db")
    yield w
    w.close()


def test_the_terminal_is_refused_before_the_body_and_nothing_is_kept(wire):
    cli = wire.session("cli")
    assert wire.call(cli, "things.tidy", {"device": 4}, "cli:root", idem="k-1") == ("denied", FENCED)
    assert wire.things.done == [] and wire.journal() == []
    wire.port.on = False                                 # кворум вернулся — тот же ключ исполняется, а не помнит отказ
    assert wire.call(cli, "things.tidy", {"device": 4}, "cli:root", idem="k-1") is True
    assert wire.things.done == ["tidy:4"] and wire.journal() == [("cli:root", "things.tidy", "ok")]


def test_an_api_key_is_refused_like_the_terminal(wire):
    keyed = wire.session("cli", key=wire.key.key)
    actor = f"apikey:{wire.key.id}"
    assert wire.call(keyed, "things.tidy", {"device": 4}, actor, idem="k-2") == ("denied", FENCED)
    assert wire.things.done == [] and wire.journal() == []


def test_the_chat_is_refused_like_the_terminal(wire):
    assert wire.call(wire.session("bot"), "things.tidy", {"device": 4}, "telegram:1") == ("denied", FENCED)
    assert wire.things.done == []


def test_the_refusal_comes_before_the_arguments_are_parsed(wire):
    cli = wire.session("cli")
    assert wire.call(cli, "things.tidy", {"device": "x", "more": 1}, "cli:root") == ("denied", FENCED)
    wire.port.on = False
    assert wire.call(cli, "things.tidy", {"device": "x"}, "cli:root")[0] == "invalid"


def test_a_marked_action_and_a_read_go_through_the_fence(wire):
    cli = wire.session("cli")
    assert wire.call(cli, "things.rescue", {}, "cli:root") is True
    assert wire.call(cli, "things.peek", {}, "cli:root") == 7
    assert wire.things.done == ["rescue", "peek"] and wire.port.asked == 0


def test_a_failing_port_refuses_on_the_wire_and_the_body_is_not_called(wire):
    wire.port.broken = True
    cli = wire.session("cli")
    assert wire.call(cli, "things.tidy", {"device": 4}, "cli:root", idem="k-3") == ("unavailable", FENCE_UNREAD)
    assert wire.things.done == [] and wire.journal() == []
    wire.port.broken, wire.port.on = False, False
    assert wire.call(cli, "things.tidy", {"device": 4}, "cli:root", idem="k-3") is True

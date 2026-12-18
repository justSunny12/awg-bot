"""Диспетчер провода агента над собранной ролью сервера и шлюза: какой класс клиента какую операцию видит, привет,
акторы, перевод исключений исполнителя, ключ идемпотентности, пачка чтений и журнал действий.

Вызовы идут через `InProc` — тот же диспетчер и та же строка провода, что у сокета, без сокета.
"""
from __future__ import annotations

import threading
from contextlib import contextmanager
from typing import Any, Iterator

import pytest

from awgbot.agent import roles, serve
from awgbot.agent.access.model import Rule
from awgbot.agent.channels.telegram.model import Adapter
from awgbot.agent.gw.join.model import Progress
from awgbot.agent.kernel.actlog import ActionLog
from awgbot.agent.kernel.host import HostRefused, refusal
from awgbot.agent.kernel.idem import DbIdem
from awgbot.proto.dispatch import Dispatcher
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.ops import ops_of
from awgbot.proto.transport.inproc import InProc
from tests5.roles._make import Rig

TOKEN = "DUMMY-" * 4                                            # форма токена бота: от 20 знаков
HUMAN = {"cli": "cli:root", "bot": "telegram:5"}               # законный актор человека каждого класса


def disp(rig: Rig, *, idem: DbIdem | None = None, log: ActionLog | None = None) -> Dispatcher:
    """Диспетчер роли с хранилищем ключей и журналом действий, какие отдал бы вход процесса."""
    return serve.dispatcher(rig.assembled, idem=idem if idem is not None else DbIdem(rig.kernel),
                            log=log if log is not None else ActionLog(rig.kernel, target_of=rig.assembled.guard.target_of))


def greeted(found: Dispatcher, cls: str, part: str | None = None) -> InProc:
    client = InProc(found, client=cls, part=part or cls, via=serve.PART)
    client.hello()
    return client


def refused(fn: Any, *args: Any, **kw: Any) -> RemoteError:
    with pytest.raises(RemoteError) as caught:
        fn(*args, **kw)
    return caught.value


def internal(rule: Rule) -> bool:
    return not rule.roles and not rule.anyone


def served_ops(rig: Rig) -> set[str]:
    return {f"{m}.{op}" for m, ops in rig.assembled.served.items() for op in ops}


def via_only(rig: Rig, via: str) -> list[str]:
    return sorted(op for op in served_ops(rig)
                  if not internal(rig.assembled.rules[op]) and set(rig.assembled.rules[op].via) == {via})


# ── кто что видит ────────────────────────────────────────────────────────────

def test_registered_operations_are_the_served_ones_open_from_the_wire_with_classes_by_their_rule(rig):
    found = disp(rig)
    assert set(found.ops) == {op for op in served_ops(rig) if not internal(rig.assembled.rules[op])}
    for name, op in found.ops.items():
        rule = rig.assembled.rules[name]
        want = serve.CLASSES if not rule.via else frozenset().union(*(serve.VIA_CLASSES[v] for v in rule.via))
        assert op.clients == want, name


def test_a_terminal_operation_is_unknown_to_the_bot_and_a_chat_operation_to_the_terminal(rig):
    found = disp(rig)
    cli, bot = greeted(found, "cli"), greeted(found, "bot")
    terminal, chat = via_only(rig, "cli"), via_only(rig, "telegram")
    assert terminal and chat
    for op in terminal:
        assert refused(bot.call, op, {}, actor=HUMAN["bot"]).name == "unknown_op", op
    for op in chat:
        assert refused(cli.call, op, {}, actor=HUMAN["cli"]).name == "unknown_op", op


# чтение «через любого» и для любого актора, чей ответ от актора не зависит (стенд роли актора исполнителю не даёт)
OPEN_READ = "settings.zone"


def test_a_read_with_an_empty_via_is_open_to_both_classes(rig):
    found = disp(rig)
    assert not rig.assembled.rules[OPEN_READ].via
    answers = [greeted(found, cls).call(OPEN_READ, {}, actor=HUMAN[cls])[0] for cls in ("cli", "bot")]
    assert answers[0] == answers[1]


def test_every_internal_operation_is_closed_to_both_classes(rig):
    found = disp(rig)
    clients = {cls: greeted(found, cls) for cls in ("cli", "bot")}
    closed = sorted(op for op in served_ops(rig) if internal(rig.assembled.rules[op]))
    assert closed, "у роли нет ни одной операции @internal — проверять нечего"
    for op in closed:
        assert op not in found.ops, op
        for cls, client in clients.items():
            assert refused(client.call, op, {}, actor=HUMAN[cls]).name == "unknown_op", (cls, op)


def test_operations_outside_served_are_not_registered_and_unknown_to_both(rig):
    found = disp(rig)
    clients = {cls: greeted(found, cls) for cls in ("cli", "bot")}
    role = rig.assembled.role
    outside = sorted(f"{d.name}.{op}" for d in roles.defs(role)
                     for op in set(ops_of(d.api.Api, d.name)) - set(d.api.SERVED[role]))
    assert outside, "у роли нет операций вне её перечня — проверять нечего"
    for op in outside:
        assert op not in found.ops, op
        for cls, client in clients.items():
            assert refused(client.call, op, {}, actor=HUMAN[cls]).name == "unknown_op", (cls, op)


# ── привет и акторы ──────────────────────────────────────────────────────────

def test_the_hello_names_the_modules_of_the_role_in_layer_order_and_the_role(rig):
    role = rig.assembled.role
    for cls in ("cli", "bot"):
        got = InProc(disp(rig), client=cls, part=cls, via=serve.PART).hello()
        assert got.part == serve.PART
        assert got.caps == (*roles.ORDER[role], role)


@pytest.mark.parametrize("cls, part", [("bot", "cli"), ("cli", "bot")])
def test_a_part_not_of_its_class_is_denied(rig, cls, part):
    client = InProc(disp(rig), client=cls, part=part, via=serve.PART)
    e = refused(client.hello)
    assert (e.name, e.data.get("why")) == ("denied", "part")


@pytest.mark.parametrize("cls, actor", [("bot", "cli:root"), ("cli", "telegram:5"), ("bot", "system:sched"),
                                        ("cli", "adapter:bot")])
def test_an_actor_not_of_its_class_is_denied(rig, cls, actor):
    e = refused(greeted(disp(rig), cls).call, "access.whoami", {}, actor=actor)
    assert (e.name, e.data.get("why")) == ("denied", "actor")


# ── исключения исполнителя ───────────────────────────────────────────────────

def test_a_host_refusal_from_the_executor_is_unavailable_via_core(rig, monkeypatch):
    def down() -> Any:
        raise HostRefused(refusal("health.facts", RemoteError("unavailable", {"why": "connect"}, via="core")))
    monkeypatch.setattr(rig.assembled.of("access").api, "whoami", down)
    e = refused(greeted(disp(rig), "bot").call, "access.whoami", {}, actor=HUMAN["bot"])
    assert (e.name, e.data.get("via")) == ("unavailable", "core")


def test_an_exception_the_hook_does_not_know_is_internal(rig, monkeypatch):
    def broken() -> Any:
        raise ValueError("сбой исполнителя")
    monkeypatch.setattr(rig.assembled.of("access").api, "whoami", broken)
    e = refused(greeted(disp(rig), "bot").call, "access.whoami", {}, actor=HUMAN["bot"])
    assert e.name == "internal"


# ── ключ идемпотентности ─────────────────────────────────────────────────────

# действие терминала с секретом в теле: на сервере — смена токена бота; у шлюза её с провода нет (токен бота шлюза
# меняет сервер AWG) — начало сопряжения
TERM_ACT = {"server": ("channels.telegram", "adapter_put"), "gateway": ("gw.join", "begin")}


def counted_put(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> tuple[str, list[str]]:
    """Исполнитель действия терминала роли считает вызовы и отвечает пустым исходом; ответ — имя операции и вызовы."""
    module, name = TERM_ACT[rig.assembled.role]
    calls: list[str] = []

    def put(token: str) -> Adapter:
        calls.append(token)
        return Adapter(on=False)

    def begin(token: str) -> Progress:
        calls.append(token)
        return Progress("pairing", "", None, None, "0123456789abcdef")
    monkeypatch.setattr(rig.assembled.of(module).api, name, put if name == "adapter_put" else begin)
    return f"{module}.{name}", calls


def test_an_action_repeated_with_the_same_key_runs_once_also_after_a_restart(rig, monkeypatch):
    op, calls = counted_put(rig, monkeypatch)
    cli = greeted(disp(rig), "cli")
    first, _ = cli.call(op, {"token": TOKEN}, actor="cli:root", idem="k-1")
    again, _ = cli.call(op, {"token": TOKEN}, actor="cli:root", idem="k-1")
    assert again == first and len(calls) == 1
    restarted = greeted(disp(rig), "cli")      # перезапуск: новые диспетчер и хранилище ключей над той же базой
    after, _ = restarted.call(op, {"token": TOKEN}, actor="cli:root", idem="k-1")
    assert after == first and len(calls) == 1
    restarted.call(op, {"token": TOKEN}, actor="cli:root", idem="k-2")
    assert len(calls) == 2, "другой ключ — новое исполнение"


# ── пачка чтений ─────────────────────────────────────────────────────────────

def test_a_batch_of_reads_opens_one_read_transaction(rig, monkeypatch):
    real = rig.kernel.snapshot
    entered: list[int] = []

    @contextmanager
    def counted() -> Iterator[None]:
        entered.append(1)
        with real():
            yield
    monkeypatch.setattr(rig.kernel, "snapshot", counted)
    bot = greeted(disp(rig), "bot")
    got = bot.call_batch([(OPEN_READ, {})] * 3, actor=HUMAN["bot"])
    assert len(got) == 3 and not any(isinstance(g, RemoteError) for g in got)
    assert entered == [1]


def test_a_batch_whose_read_transaction_does_not_open_is_busy_read_scope(rig, monkeypatch):
    @contextmanager
    def broken() -> Iterator[None]:
        raise RuntimeError("database is locked")
        yield
    monkeypatch.setattr(rig.kernel, "snapshot", broken)
    bot = greeted(disp(rig), "bot")
    got = bot.call_batch([(OPEN_READ, {})] * 2, actor=HUMAN["bot"])
    assert len(got) == 2
    for g in got:
        assert isinstance(g, RemoteError) and (g.name, g.data.get("why")) == ("busy", "read_scope")


def test_reads_of_one_batch_see_one_moment_of_the_base(rig, monkeypatch):
    """Между двумя чтениями пачки другой поток пишет строку журнала действий: второе чтение её не видит."""
    real = rig.assembled.of("settings").api.zone
    seen: list[int] = []

    def rows() -> int:
        return int(rig.kernel.conn().execute("SELECT COUNT(*) FROM action_log").fetchone()[0])

    def zone() -> Any:
        if not seen:
            seen.append(rows())
            writer = threading.Thread(target=ActionLog(rig.kernel).write, args=("cli:root", "x.y"))
            writer.start()
            writer.join(10)
            assert not writer.is_alive(), "запись другого потока не прошла за срок"
        else:
            seen.append(rows())
        return real()
    monkeypatch.setattr(rig.assembled.of("settings").api, "zone", zone)
    bot = greeted(disp(rig), "bot")
    got = bot.call_batch([(OPEN_READ, {})] * 2, actor=HUMAN["bot"])
    assert not any(isinstance(g, RemoteError) for g in got)
    assert seen == [0, 0]
    assert rows() == 1, "запись другого потока легла"


# ── журнал действий ──────────────────────────────────────────────────────────

def test_an_action_of_a_person_is_logged_with_its_target_and_an_adapter_action_is_not(rig, monkeypatch):
    op, _calls = counted_put(rig, monkeypatch)
    monkeypatch.setattr(rig.assembled.guard, "target_of", lambda op, kwargs: "profile:7")
    alive: list[str] = []

    def mark(reason: str) -> bool:
        alive.append(reason)
        return True
    monkeypatch.setattr(rig.assembled.of("updates").api, "alive", mark)
    found = disp(rig)
    greeted(found, "cli").call(op, {"token": TOKEN}, actor="cli:root", idem="a-1")
    greeted(found, "bot").call("updates.alive", {"reason": "telegram"}, actor="adapter:telegram", idem="a-2")
    assert alive == ["telegram"], "действие адаптера исполнено"
    logged = rig.kernel.conn().execute("SELECT actor, op, target FROM action_log").fetchall()
    assert [tuple(r) for r in logged] == [("cli:root", op, "profile:7")]


def test_the_dispatcher_keeps_keys_in_the_store_it_is_given(rig, monkeypatch):
    """Хранилище ключей и журнал действий — те, что отдал вход процесса: второй диспетчер над тем же хранилищем
    повтор не исполняет, а журнал пишет цель своей функцией."""
    op, calls = counted_put(rig, monkeypatch)
    idem = DbIdem(rig.kernel)
    log = ActionLog(rig.kernel, target_of=lambda op, kwargs: "profile:9")
    first = greeted(disp(rig, idem=idem, log=log), "cli")
    first.call(op, {"token": TOKEN}, actor="cli:root", idem="s-1")
    second = greeted(disp(rig, idem=idem, log=log), "cli")
    second.call(op, {"token": TOKEN}, actor="cli:root", idem="s-1")
    assert len(calls) == 1
    logged = rig.kernel.conn().execute("SELECT target FROM action_log").fetchall()
    assert [r[0] for r in logged] == ["profile:9"]


def test_the_same_key_from_another_actor_or_another_class_runs_again(rig, monkeypatch):
    """Ключ повтора — свой у каждого актора и класса: чужой ключ с тем же словом исполняется заново."""
    calls: list[int] = []

    def measure() -> Any:
        calls.append(1)
        raise ApiError("failed", {"why": "busy"})               # исход «не вышло» хранится под ключом, как любой
    monkeypatch.setattr(rig.assembled.of("health").api, "measure", measure)
    # права здесь не предмет: у стенда нет администратора, а операция ему и открыта
    monkeypatch.setattr(rig.assembled.guard, "authorize", lambda session, actor, op: None)
    found = disp(rig)
    cli, bot = greeted(found, "cli"), greeted(found, "bot")
    assert set(rig.assembled.rules["health.measure"].via) == {"telegram", "cli"}
    for client, actor, want in ((cli, "cli:root", 1), (cli, "cli:root", 1), (bot, "adapter:telegram", 2),
                                (bot, "adapter:telegram", 2), (bot, "telegram:5", 3)):
        assert refused(client.call, "health.measure", {}, actor=actor, idem="same").name == "failed"
        assert len(calls) == want, (actor, want)


def test_a_batch_with_an_internal_or_unserved_operation_refuses_them_without_a_read_transaction(rig, monkeypatch):
    real = rig.kernel.snapshot
    entered: list[int] = []

    @contextmanager
    def counted() -> Iterator[None]:
        entered.append(1)
        with real():
            yield
    monkeypatch.setattr(rig.kernel, "snapshot", counted)
    role = rig.assembled.role
    closed = sorted(op for op in served_ops(rig) if internal(rig.assembled.rules[op]))[0]
    outside = sorted(f"{d.name}.{op}" for d in roles.defs(role)
                     for op in set(ops_of(d.api.Api, d.name)) - set(d.api.SERVED[role]))[0]
    bot = greeted(disp(rig), "bot")
    got = bot.call_batch([(OPEN_READ, {}), (closed, {}), (outside, {})], actor=HUMAN["bot"])
    assert not isinstance(got[0], RemoteError)
    assert [g.name if isinstance(g, RemoteError) else None for g in got[1:]] == ["unknown_op", "unknown_op"]
    assert entered == [], "пачка с неизвестной операцией — не пачка одних чтений"


@pytest.mark.parametrize("rig", ["server"], indirect=True)
@pytest.mark.parametrize("name", ["bot", "bot_put", "join_bot_put", "token_slots"])
def test_removed_slot_bot_operations_are_unknown(rig, name):
    from awgbot.agent.slots.api import Api, SERVED
    op = f"slots.{name}"
    assert name not in ops_of(Api, "slots") and name not in SERVED["server"]
    found = disp(rig)
    assert op not in found.ops
    client = greeted(found, "bot")
    assert refused(client.call, op, {}, actor=HUMAN["bot"]).name == "unknown_op"

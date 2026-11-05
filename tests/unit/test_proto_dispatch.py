"""Диспетчер (proto/dispatch.py): имя операции → метод Api; привет, класс
клиента, актор, права, идемпотентность, пачка, журнал.

Цена ошибки: публичный метод без вида, тихо ставший операцией, — дыра мимо
журнала действий; операция до привета — клиент чужой версии пишет в базу;
актор `telegram:*` от класса `cli` — команда терминала от имени чужого
администратора; повтор нажатия, исполненный дважды, — два устройства вместо
одного; занятый ключ, отданный другому запросу, — чужой ответ; текст
исключения в ответе — пути и секреты исполнителя в чате; пачка чтений вне
одной транзакции — карточка с устройством, которого нет в списке.
"""
import logging
import os
import threading
import time

import pytest

from awgbot.proto import hello
from awgbot.proto.codec import SchemaError
from awgbot.proto.dispatch import Dispatcher, Session, current_call
from awgbot.proto.ops import act, ops_of, read
from awgbot.proto.idem import MemoryIdem, Outcome
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.frame import Meta, Request
from awgbot.proto.transport.inproc import InProc
from awgbot.proto.types import Fd
from tests.protokit import BOT_ACTOR, ItemsApi, make_dispatcher, open_fds, read_all

pytestmark = pytest.mark.unit


def _req(method, params=None, *, actor=BOT_ACTOR, idem=None, id=1, fds=0, rid=None):
    return Request(method, dict(params or {}), Meta(actor, idem, None, rid, fds), id)


def _greeted(d, client="bot", part="bot"):
    s = Session(client)
    resp, _ = d.handle(s, Request("hello", hello.request_params(part), Meta(), 0))
    assert resp.error is None, resp.error
    return s


def _ok(d, s, *a, **kw):
    resp, fds = d.handle(s, _req(*a, **kw))
    assert resp.error is None, f"{a[0]}: {resp.error!r}"
    return resp.result


def _err(d, s, *a, fds=(), **kw):
    resp, _ = d.handle(s, _req(*a, **kw), fds)
    assert resp.error is not None, f"{a[0]}: ждали отказ, пришло {resp.result!r}"
    return resp.error


# ── регистрация ──────────────────────────────────────────────────────────────
class NoKind:
    @read
    def ok(self) -> int:
        return 1

    def helper(self) -> int:                          # публичный, без вида
        return 2


class Empty:
    def _private(self) -> int:
        return 1


class BadSig:
    @read
    def ratio(self, x: float) -> int:
        return 0


class Other:
    @read
    def get(self, id: int) -> int:
        return id


def test_public_method_without_kind_is_a_registration_error():
    """Публичный метод без @read/@act — отказ регистрации: иначе действие ушло бы
    в бой мимо журнала действий и идемпотентности."""
    d = Dispatcher(classes=frozenset({"bot"}), primary=frozenset({"bot"}))
    with pytest.raises(TypeError, match="helper"):
        d.add("m", NoKind())


def test_api_without_ops_is_a_registration_error():
    with pytest.raises(TypeError):
        Dispatcher(classes=frozenset({"bot"}), primary=frozenset({"bot"})).add("m", Empty())


def test_duplicate_op_name_is_a_registration_error():
    d = Dispatcher(classes=frozenset({"bot"}), primary=frozenset({"bot"}))
    d.add("items", Other())
    with pytest.raises(TypeError, match="items.get"):
        d.add("items", Other())


def test_clients_for_missing_op_and_unknown_class_are_refused():
    """Классы из реестра — только существующим операциям и только известным классам:
    опечатка в реестре не должна молча открыть или закрыть операцию."""
    d = Dispatcher(classes=frozenset({"bot"}), primary=frozenset({"bot"}))
    with pytest.raises(TypeError, match="other.nope"):
        d.add("other", Other(), clients={"other.get": frozenset({"bot"}), "other.nope": frozenset({"bot"})})
    d = Dispatcher(classes=frozenset({"bot"}), primary=frozenset({"bot"}))
    with pytest.raises(TypeError, match="cli"):
        d.add("other", Other(), clients={"other.get": frozenset({"cli"})})


def test_signature_outside_the_wire_fails_at_registration():
    """Сигнатура с float — ошибка на старте, а не на первом вызове."""
    with pytest.raises(SchemaError):
        Dispatcher(classes=frozenset({"bot"}), primary=frozenset({"bot"})).add("m", BadSig())


def test_ops_are_named_module_dot_method_with_kind():
    d, _ = make_dispatcher()
    assert d.ops["items.add"].kind == "act" and d.ops["items.get"].kind == "read"
    assert "items._ran" not in d.ops and "items.lock" not in d.ops


# ── привет, операция, класс ──────────────────────────────────────────────────
def test_ops_before_hello_are_denied():
    """Операция до привета — `denied`: клиент другой версии не исполняет ничего."""
    d, api = make_dispatcher()
    e = _err(d, Session("bot"), "items.add", {"name": "a"})
    assert e.name == "denied" and e.data == {"why": "hello"}
    assert api.runs.get("add") is None, "до привета метод исполнился"


def test_failed_hello_does_not_open_the_session():
    """Отказ привета по версии — сессия так и остаётся закрытой для операций."""
    d, _ = make_dispatcher()
    s = Session("bot")
    resp, _ = d.handle(s, Request("hello", hello.request_params("bot", v="0.0.1"), Meta(), 0))
    assert resp.error.name == "version"
    assert _err(d, s, "items.echo", {"n": 1}).name == "denied"


def test_without_greeter_ops_need_no_hello_and_hello_is_unknown():
    d, _ = make_dispatcher(greeter=None)
    s = Session("bot")
    assert _ok(d, s, "items.echo", {"n": 3}) == 3
    resp, _ = d.handle(s, Request("hello", hello.request_params("bot"), Meta(), 0))
    assert resp.error.name == "unknown_op"


def test_unknown_op():
    d, _ = make_dispatcher()
    e = _err(d, _greeted(d), "items.nope")
    assert e.name == "unknown_op" and e.data == {"op": "items.nope"}


def test_class_outside_the_set_gets_unknown_op():
    d, _ = make_dispatcher(greeter=None)
    e = _err(d, Session("stranger"), "items.echo", {"n": 1})
    assert e.name == "unknown_op" and e.data == {"op": "items.echo"}


def test_closed_op_looks_exactly_like_a_missing_one(caplog):
    """Операция, закрытая классу, и несуществующая — один и тот же `unknown_op`:
    клиент чужого класса не узнаёт перечень операций перебором. Исполнителю — запись."""
    d = Dispatcher(classes=frozenset({"bot", "cli"}), primary=frozenset({"bot", "cli"}),
                   actor_rules={"bot": ("telegram:",), "cli": ("cli:root",)})
    d.add("other", Other(), clients={"other.get": frozenset({"cli"})})
    with caplog.at_level(logging.WARNING, logger="awgbot.proto"):
        closed = _err(d, Session("bot"), "other.get", {"id": 1})
    missing = _err(d, Session("bot"), "other.nope", {"id": 1})
    assert (closed.name, closed.data) == ("unknown_op", {"op": "other.get"})
    assert (missing.name, missing.data) == ("unknown_op", {"op": "other.nope"})
    assert any("other.get" in r.getMessage() and "bot" in r.getMessage() for r in caplog.records), \
        "отказ классу не попал в журнал исполнителя"
    assert _ok(d, Session("cli"), "other.get", {"id": 1}, actor="cli:root") == 1


def test_op_without_registry_entry_is_open_only_to_primary_classes():
    """Запрет по умолчанию: операция без записи `clients` открыта только основным
    классам; второстепенному (гость) — только названное явно."""
    d = Dispatcher(classes=frozenset({"bot", "guest"}), primary=frozenset({"bot"}))
    d.add("other", Other())
    assert _ok(d, Session("bot"), "other.get", {"id": 2}, actor=None) == 2
    assert _err(d, Session("guest"), "other.get", {"id": 2}, actor=None).name == "unknown_op"
    d = Dispatcher(classes=frozenset({"bot", "guest"}), primary=frozenset({"bot"}))
    d.add("other", Other(), clients={"other.get": frozenset({"guest"})})
    assert _ok(d, Session("guest"), "other.get", {"id": 3}, actor=None) == 3
    assert _err(d, Session("bot"), "other.get", {"id": 3}, actor=None).name == "unknown_op"


def test_primary_must_be_among_classes():
    with pytest.raises(TypeError):
        Dispatcher(classes=frozenset({"bot"}), primary=frozenset({"bot", "cli"}))
    with pytest.raises(TypeError):
        Dispatcher(classes=frozenset({"bot"}))                    # основные классы обязательны


# ── актор ────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("client,actor,ok", [
    ("bot", "telegram:123", True),
    ("bot", "cli:root", False),
    ("bot", "apikey:abc", False),
    ("bot", "telegram:0", False),                    # не по форме
    ("bot", "telegramm:1", False),
    ("bot", None, False),
    ("cli", "cli:root", True),
    ("cli", "cli:rootx", False),
    ("cli", "telegram:1", False),
    ("guest", "telegram:1", False),                  # класс без правил
    ("guest", "cli:root", False),
    ("bot", "system:reserve", False),
])
def test_actor_rules_per_class(client, actor, ok):
    """Класс `bot` — только `telegram:*`, класс `cli` — ровно `cli:root`; класс без
    правил и актор не по форме — `denied`."""
    d, api = make_dispatcher(greeter=None)
    resp, _ = d.handle(Session(client), _req("items.add", {"name": "a"}, actor=actor))
    if ok:
        assert resp.error is None, resp.error
    else:
        assert resp.error is not None and resp.error.name == "denied", f"{client}/{actor}: {resp}"
        assert api.runs.get("add") is None


GUEST_RULES = {"bot": ("telegram:",), "cli": ("cli:root",), "guest": ("guest:",)}


@pytest.mark.parametrize("client,actor,ok", [
    ("guest", "guest:alpha", True),
    ("guest", "guest:srv-2_b", True),
    ("guest", "telegram:1", False),
    ("guest", "cli:root", False),
    ("guest", "system:x", False),
    ("guest", "guest:Alpha", False),                # не по форме
    ("bot", "guest:alpha", False),
    ("cli", "guest:alpha", False),
    ("bot", "telegram:1", True),
    ("cli", "cli:root", True),
])
def test_guest_class_names_only_guest_actors_and_nobody_else_does(client, actor, ok):
    """Класс `guest` называет только `guest:<сторона>`; бот и терминал гостевым
    агентом не назовутся, гость — администратором Telegram, терминалом или
    системой. Иначе гость пишет в журнал действий от чужого имени."""
    d, api = make_dispatcher(greeter=None, actor_rules=GUEST_RULES)
    resp, _ = d.handle(Session(client), _req("items.add", {"name": "a"}, actor=actor))
    if ok:
        assert resp.error is None, f"{client}/{actor}: {resp.error!r}"
        assert api.runs.get("add") == 1
    else:
        assert resp.error is not None and resp.error.name == "denied", f"{client}/{actor}: {resp}"
        assert resp.error.data == {"why": "actor"}, resp.error.data
        assert api.runs.get("add") is None, "метод исполнен от чужого актора"


def test_guest_rule_is_accepted_at_build_unlike_apikey():
    """Правило `guest:` собирается (в отличие от `apikey`, у которого ещё нет
    проверки ключа): исполнитель с гостевым агентом стартует."""
    make_dispatcher(greeter=None, actor_rules=GUEST_RULES)
    with pytest.raises(TypeError):
        make_dispatcher(greeter=None, actor_rules={**GUEST_RULES, "guest": ("apikey:",)})


def test_op_without_registry_entry_is_hidden_from_guest_with_actor_rules():
    """Запрет по умолчанию действует и при правилах гостя: операция без записи
    `clients` классу `guest` вне основных неотличима от несуществующей."""
    d = Dispatcher(classes=frozenset({"bot", "guest"}), primary=frozenset({"bot"}), actor_rules=GUEST_RULES)
    d.add("other", Other())
    e = _err(d, Session("guest"), "other.get", {"id": 1}, actor="guest:alpha")
    assert e.name == "unknown_op", e
    assert _ok(d, Session("bot"), "other.get", {"id": 1}, actor="telegram:1") == 1


def test_guest_idempotency_outcome_lives_in_its_own_scope():
    """Исход под ключом гостя — в области класса `guest`: повтор гостя не
    исполняет второй раз, а тот же ключ того же актора от другого класса —
    отдельное действие, не чужой ответ."""
    d, api = make_dispatcher(greeter=None, actor_rules=GUEST_RULES)
    g = Session("guest")
    a = _ok(d, g, "items.add", {"name": "a"}, actor="guest:alpha", idem="k")
    b = _ok(d, g, "items.add", {"name": "a"}, actor="guest:alpha", idem="k", id=2)
    assert a == b and api.runs["add"] == 1, "повтор гостя исполнен второй раз"
    _ok(d, g, "items.add", {"name": "a"}, actor="guest:beta", idem="k", id=3)
    assert api.runs["add"] == 2, "ключ одной стороны задел другую"
    # тот же актор от другого класса — правило нарочно разрешает его и боту,
    # чтобы различались только классы
    d, api = make_dispatcher(greeter=None, actor_rules={**GUEST_RULES, "bot": ("guest:",)})
    _ok(d, Session("guest"), "items.add", {"name": "a"}, actor="guest:alpha", idem="k")
    _ok(d, Session("bot"), "items.add", {"name": "a"}, actor="guest:alpha", idem="k", id=2)
    assert api.runs["add"] == 2, "исход гостя отдан другому классу"


@pytest.mark.parametrize("rules", [{"bot": ("system:",)}, {"bot": ("system:reserve",)}, {"bot": ("telegram:", "system:")}])
def test_system_actor_from_the_wire_is_refused_whatever_the_rules(rules):
    """`system:*` — такт внутри процесса; с провода его не назвать, даже если правило
    класса по ошибке его разрешает."""
    d, api = make_dispatcher(greeter=None, actor_rules=rules)
    e = _err(d, Session("bot"), "items.add", {"name": "a"}, actor="system:reserve")
    assert e.name == "denied" and api.runs.get("add") is None


def test_no_actor_rules_means_no_actors_at_all():
    """Исполнитель без акторов (core): названный актор — `denied`, без актора — проходит."""
    d, _ = make_dispatcher(greeter=None, actor_rules=None)
    s = Session("bot")
    assert _err(d, s, "items.echo", {"n": 1}).name == "denied"
    assert _ok(d, s, "items.echo", {"n": 1}, actor=None) == 1


def test_authorize_hook_sees_actor_and_op_and_can_refuse():
    seen = []

    def authorize(session, actor, op):
        seen.append((session.client, actor, op.name, op.kind))
        if op.kind == "act":
            raise ApiError("denied", {"why": "role"})

    d, api = make_dispatcher(greeter=None, authorize=authorize)
    s = Session("bot")
    assert _ok(d, s, "items.echo", {"n": 1}) == 1
    e = _err(d, s, "items.add", {"name": "a"})
    assert e.name == "denied" and e.data == {"why": "role"}
    assert api.runs.get("add") is None, "отказ прав — метод не исполняется"
    assert seen == [("bot", BOT_ACTOR, "items.echo", "read"), ("bot", BOT_ACTOR, "items.add", "act")]


# ── идемпотентность ──────────────────────────────────────────────────────────
def test_repeat_with_same_key_does_not_execute_twice():
    """Двойное нажатие — одно устройство: повтор с тем же ключом отдаёт прежний ответ."""
    d, api = make_dispatcher(greeter=None)
    s = Session("bot")
    a = _ok(d, s, "items.add", {"name": "a"}, idem="c:1:2:3")
    b = _ok(d, s, "items.add", {"name": "a"}, idem="c:1:2:3", id=2)
    assert a == b and api.runs["add"] == 1 and len(api.items) == 1


def test_same_key_with_other_args_is_conflict():
    d, api = make_dispatcher(greeter=None)
    s = Session("bot")
    _ok(d, s, "items.add", {"name": "a"}, idem="k")
    e = _err(d, s, "items.add", {"name": "b"}, idem="k")
    assert e.name == "conflict" and api.runs["add"] == 1


def test_key_is_scoped_by_actor():
    """Ключ одного администратора не задевает другого: у каждого — своё действие."""
    d, api = make_dispatcher(greeter=None)
    s = Session("bot")
    _ok(d, s, "items.add", {"name": "a"}, idem="k", actor="telegram:1")
    _ok(d, s, "items.add", {"name": "a"}, idem="k", actor="telegram:2")
    assert api.runs["add"] == 2


def test_key_on_read_has_no_effect():
    d, _ = make_dispatcher(greeter=None)
    s = Session("bot")
    _ok(d, s, "items.echo", {"n": 1}, idem="k")
    assert _ok(d, s, "items.echo", {"n": 2}, idem="k") == 2, "ключ у чтения дал conflict или прежний ответ"


def test_without_key_every_call_executes():
    d, api = make_dispatcher(greeter=None)
    s = Session("bot")
    _ok(d, s, "items.add", {"name": "a"})
    _ok(d, s, "items.add", {"name": "a"})
    assert api.runs["add"] == 2


@pytest.mark.parametrize("name", ["busy", "unavailable", "timeout", "internal", "stale", "denied", "limit",
                                  "conflict", "invalid"])
def test_refusal_other_than_failed_is_not_kept(name):
    """Любой отказ метода, кроме предметного `failed`, значит «не исполнено»: повтор
    с тем же ключом исполняется заново, иначе однажды занятый ресурс или устаревшее
    состояние отвечали бы тем же отказом сутки."""
    d, api = make_dispatcher(greeter=None)
    s = Session("bot")
    for i in (1, 2):
        e = _err(d, s, "items.refuse", {"name": name, "data": {"n": 1}}, idem="k", id=i)
        assert e.name == name
    assert api.runs["refuse"] == 2, "временный отказ запомнен — повтор не исполнился"


def test_subject_refusal_failed_is_kept():
    """Предметный отказ `failed` — исход исполненного действия: повтор отдаёт его же,
    не исполняя."""
    name = "failed"
    d, api = make_dispatcher(greeter=None)
    s = Session("bot")
    e1 = _err(d, s, "items.refuse", {"name": name, "data": {"n": 1}}, idem="k")
    e2 = _err(d, s, "items.refuse", {"name": name, "data": {"n": 1}}, idem="k", id=2)
    assert (e1.name, e1.data) == (e2.name, e2.data) == (name, {"n": 1})
    assert api.runs["refuse"] == 1


def test_crash_is_not_kept_and_repeat_executes():
    d, api = make_dispatcher(greeter=None)
    s = Session("bot")
    assert _err(d, s, "items.crash", idem="k").name == "internal"
    assert _err(d, s, "items.crash", idem="k").name == "internal"
    assert api.runs["crash"] == 2


def test_parallel_second_request_with_same_key_is_busy():
    """Второе нажатие, пока первое исполняется, — `busy`, а не второе исполнение;
    после конца первого повтор получает его ответ."""
    d, api = make_dispatcher(greeter=None)
    s = Session("bot")
    first = {}
    t = threading.Thread(target=lambda: first.update(r=d.handle(s, _req("items.hold", {"key": "x"}, idem="k"))))
    t.start()
    try:
        assert api.started.wait(5)
        e = _err(d, s, "items.hold", {"key": "x"}, idem="k", id=2)
        assert e.name == "busy" and e.data.get("retry") is True
    finally:
        api.release.set()
        t.join(5)
    assert first["r"][0].result == 1
    assert _ok(d, s, "items.hold", {"key": "x"}, idem="k", id=3) == 1
    assert api.runs["hold"] == 1


def test_fd_result_is_not_kept():
    """Дескриптор второй раз не отдать: исход с дескриптором не хранится, повтор исполняется."""
    class FdAct:
        def __init__(self):
            self.n = 0

        @act
        def make(self) -> Fd:
            self.n += 1
            r, w = os.pipe()
            os.close(w)
            return Fd(r)

    api = FdAct()
    d = Dispatcher(classes=frozenset({"bot"}), primary=frozenset({"bot"}))
    d.add("f", api)
    s = Session("bot")
    for i in (1, 2):
        resp, fds = d.handle(s, Request("f.make", {}, Meta(idem="k"), i))
        assert resp.error is None and resp.fds == 1 and len(fds) == 1
        os.close(fds[0])
    assert api.n == 2


def test_memory_idem_expires_after_ttl():
    store = MemoryIdem(ttl=0.05)
    assert store.begin("bot", "k", "p1") is None
    store.finish("bot", "k", Outcome(result=1))
    assert store.begin("bot", "k", "p1") == Outcome(result=1)
    with pytest.raises(ApiError):
        store.begin("bot", "k", "p2")
    time.sleep(0.1)
    assert store.begin("bot", "k", "p2") is None, "просроченный ключ всё ещё занят"


def test_memory_idem_running_entry_never_expires():
    """Исполняющееся действие не протухает: повтор после срока — `busy`, а не второй запуск."""
    store = MemoryIdem(ttl=0.01)
    store.begin("bot", "k", "p")
    time.sleep(0.05)
    with pytest.raises(ApiError) as ei:
        store.begin("bot", "k", "p")
    assert ei.value.name == "busy"


def _fill(store, scope, n, prefix="k"):
    for i in range(n):
        assert store.begin(scope, f"{prefix}{i}", "p") is None
        store.finish(scope, f"{prefix}{i}", Outcome(result=i))
        time.sleep(0.002)


def test_memory_idem_evicts_oldest_finished_at_the_ceiling():
    """Потолок числа ключей: старые вытесняются, свежие помнятся — память не растёт."""
    store = MemoryIdem(limit=4)
    _fill(store, "bot", 4)
    assert store.begin("bot", "k4", "p") is None
    assert store.begin("bot", "k0", "p") is None, "самый старый не вытеснен"
    assert store.begin("bot", "k3", "p") == Outcome(result=3), "свежий вытеснен"


def test_memory_idem_one_class_does_not_evict_another():
    """Клиент одного класса, нажимающий без конца, не стирает исходы другого."""
    store = MemoryIdem(limit=4)
    _fill(store, "cli", 2, "c")
    _fill(store, "bot", 40)
    assert store.begin("cli", "c0", "p") == Outcome(result=0)
    assert store.begin("cli", "c1", "p") == Outcome(result=1)


def test_memory_idem_running_entries_are_not_evicted_and_full_scope_is_busy():
    """Исполняющиеся записи не вытесняются; область целиком из них — `busy`, а не
    вытеснение чужого действия в работе."""
    store = MemoryIdem(limit=4)
    for i in range(4):
        assert store.begin("bot", f"r{i}", "p") is None            # все в работе
    with pytest.raises(ApiError) as ei:
        store.begin("bot", "new", "p")
    assert ei.value.name == "busy"
    for i in range(4):
        with pytest.raises(ApiError) as ei:
            store.begin("bot", f"r{i}", "p")
        assert ei.value.name == "busy", f"r{i} вытеснен, хотя исполняется"


def test_memory_idem_evicts_expired_before_fresh():
    """Есть просроченные — уходят только они; свежий исход, даже самый старый из
    свежих, остаётся."""
    store = MemoryIdem(limit=8, ttl=0.3)
    _fill(store, "bot", 1, "old")
    time.sleep(0.35)
    _fill(store, "bot", 7, "new")
    assert store.begin("bot", "x", "p") is None
    for i in range(7):
        assert store.begin("bot", f"new{i}", "p") == Outcome(result=i), f"свежий new{i} вытеснен раньше просроченного"


def test_memory_idem_drop_frees_the_key():
    store = MemoryIdem()
    store.begin("bot", "k", "p")
    with pytest.raises(ApiError) as ei:
        store.begin("bot", "k", "p")
    assert ei.value.name == "busy"
    store.drop("bot", "k")
    assert store.begin("bot", "k", "p") is None


def test_same_key_in_two_classes_is_two_actions():
    d, api = make_dispatcher(greeter=None, actor_rules=None)
    _ok(d, Session("bot"), "items.add", {"name": "a"}, idem="k", actor=None)
    _ok(d, Session("cli"), "items.add", {"name": "a"}, idem="k", actor=None)
    assert api.runs["add"] == 2


def test_kept_refusal_is_raised_fresh_each_time():
    """Сохранённый отказ хранится кодом и данными: каждый повтор — новое исключение,
    трасса не копится от повтора к повтору."""
    d, api = make_dispatcher(greeter=None)
    s = Session("bot")
    depths = []
    errors = []
    for i in range(100):
        e = _err(d, s, "items.refuse", {"name": "failed", "data": {"n": 1}}, idem="k", id=i + 1)
        depth, tb = 0, e.__traceback__
        while tb is not None:
            depth, tb = depth + 1, tb.tb_next
        depths.append(depth)
        errors.append(e)
    assert api.runs["refuse"] == 1
    assert max(depths[1:]) == min(depths[1:]), f"трасса растёт от повтора к повтору: {depths[:5]}…{depths[-3:]}"
    assert len({id(e) for e in errors}) == len(errors), "повтор поднял то же исключение"
    assert all((e.name, e.data) == ("failed", {"n": 1}) for e in errors)


def test_result_not_matching_signature_is_internal_and_kept():
    """Действие исполнено, а ответ не описывается сигнатурой — `internal` клиенту,
    и повтор с тем же ключом не исполняет действие второй раз."""
    class Bad:
        def __init__(self):
            self.n = 0

        @act
        def make(self) -> int:
            self.n += 1
            return "not int"                                       # type: ignore[return-value]

    api = Bad()
    d = Dispatcher(classes=frozenset({"bot"}), primary=frozenset({"bot"}))
    d.add("b", api)
    s = Session("bot")
    for i in (1, 2):
        resp, _ = d.handle(s, Request("b.make", {}, Meta(idem="k"), i))
        assert resp.error.name == "internal" and resp.error.data.get("why") == "result_signature"
    assert api.n == 1, "повтор исполнил действие второй раз"


def test_remote_error_not_handled_by_method_becomes_unavailable_and_is_not_kept():
    """Отказ соседа, не разобранный методом, уходит клиенту `unavailable` с пометкой
    звена, а не чужим кодом и данными; под ключом не хранится."""
    class Via:
        def __init__(self):
            self.n = 0

        @act
        def go(self) -> None:
            self.n += 1
            raise RemoteError("denied", {"secret": "core-detail"}, via="core")

        @act
        def handled(self) -> None:
            try:
                raise RemoteError("busy", {}, via="core")
            except RemoteError:
                raise ApiError("failed", {"why": "core занят"}) from None

    api = Via()
    d = Dispatcher(classes=frozenset({"bot"}), primary=frozenset({"bot"}))
    d.add("v", api)
    s = Session("bot")
    for i in (1, 2):
        resp, _ = d.handle(s, Request("v.go", {}, Meta(idem="k"), i))
        assert (resp.error.name, resp.error.data) == ("unavailable", {"via": "core", "code": "denied"})
    assert api.n == 2, "отказ соседа запомнен под ключом"
    resp, _ = d.handle(s, Request("v.handled", {}, Meta(), 3))
    assert (resp.error.name, resp.error.data) == ("failed", {"why": "core занят"})


# ── текущий вызов, сбой, журнал действий ─────────────────────────────────────
def test_current_call_inside_and_outside():
    d, _ = make_dispatcher()
    s = _greeted(d)
    who = _ok(d, s, "items.whoami", idem="i1", rid="b9", id=9)
    assert who == {"client": "bot", "part": "bot", "op": "items.whoami", "actor": BOT_ACTOR, "rid": "b9",
                   "idem": "i1"}
    with pytest.raises(RuntimeError):
        current_call()


def test_rid_is_made_up_when_client_did_not_send_one():
    d, _ = make_dispatcher()
    s = _greeted(d)
    assert _ok(d, s, "items.whoami", id=42)["rid"] == "b42"


def test_crash_is_internal_without_leaking_the_text(caplog):
    """Сбой исполнителя — `internal` с идентификатором запроса; текст исключения
    (пути, секреты) уходит только в журнал исполнителя."""
    d, _ = make_dispatcher(greeter=None)
    with caplog.at_level(logging.ERROR, logger="awgbot.proto"):
        e = _err(d, Session("bot"), "items.crash", rid="b5", id=5)
    assert e.name == "internal" and e.data == {"rid": "b5"}
    assert "hunter2" not in repr(e.data)
    assert any("items.crash" in r.getMessage() and r.exc_info for r in caplog.records), \
        "сбой не попал в журнал с трассой"


def test_internal_refusal_from_method_is_logged(caplog):
    d, _ = make_dispatcher(greeter=None)
    with caplog.at_level(logging.ERROR, logger="awgbot.proto"):
        _err(d, Session("bot"), "items.refuse", {"name": "internal", "data": {"x": 1}})
    assert any("items.refuse" in r.getMessage() for r in caplog.records)


def test_on_act_is_called_for_actions_only_and_once_per_execution():
    seen = []
    d, _ = make_dispatcher(greeter=None, on_act=lambda call, kw, out: seen.append((call.op, dict(kw), out)))
    s = Session("bot")
    _ok(d, s, "items.echo", {"n": 1})
    _ok(d, s, "items.add", {"name": "a"}, idem="k")
    _ok(d, s, "items.add", {"name": "a"}, idem="k")            # повтор — журнал не пишет второй раз
    _err(d, s, "items.refuse", {"name": "failed", "data": {}})
    assert [op for op, _, _ in seen] == ["items.add", "items.refuse"]
    assert seen[0][1] == {"name": "a"} and seen[0][2].error is None
    assert seen[1][2].error == ("failed", {})


def test_on_act_failure_does_not_change_the_outcome(caplog):
    """Журнал действий не записался — клиент всё равно получает настоящий исход, а
    дескриптор-ответ не теряется."""
    class FdAct:
        @act
        def make(self) -> Fd:
            r, w = os.pipe()
            os.write(w, b"ok")
            os.close(w)
            return Fd(r)

    def broken(call, kw, out):
        raise RuntimeError("база журнала недоступна")

    d = Dispatcher(classes=frozenset({"bot"}), primary=frozenset({"bot"}), on_act=broken)
    d.add("f", FdAct())
    d.add("items", ItemsApi())
    s = Session("bot")
    with caplog.at_level(logging.ERROR, logger="awgbot.proto"):
        resp, fds = d.handle(s, Request("f.make", {}, Meta(), 1))
        resp2, _ = d.handle(s, Request("items.add", {"name": "a"}, Meta(), 2))
    assert resp.error is None and len(fds) == 1 and read_all(fds[0]) == b"ok"
    os.close(fds[0])
    assert resp2.error is None and resp2.result["name"] == "a"
    assert any("f.make" in r.getMessage() and r.exc_info for r in caplog.records), "сбой журнала не записан"


def test_notification_to_fd_result_op_closes_the_descriptor():
    """Извещению дескриптор-ответ отдать некому — исполнитель закрывает его сам."""
    made = []

    class FdRead:
        @read
        def make(self) -> Fd:
            r, w = os.pipe()
            os.close(w)
            made.append(r)
            return Fd(r)

    d = Dispatcher(classes=frozenset({"bot"}), primary=frozenset({"bot"}))
    d.add("f", FdRead())
    base = open_fds()
    resp, fds = d.handle(Session("bot"), Request("f.make", {}, Meta(), None))
    assert resp is None and fds == []
    with pytest.raises(OSError):
        os.fstat(made[0])
    assert open_fds() == base


def test_notification_gets_no_response_but_executes():
    d, api = make_dispatcher(greeter=None)
    resp, fds = d.handle(Session("bot"), _req("items.poke", {"note": "n"}, id=None))
    assert resp is None and fds == [] and api.notes == ["n"]
    resp, _ = d.handle(Session("bot"), _req("items.crash", id=None))
    assert resp is None, "сбой извещения породил ответ"


# ── пачка ────────────────────────────────────────────────────────────────────
class Scope:
    def __init__(self):
        self.entered = 0
        self.active = False

    def __call__(self):
        scope = self

        class _Cm:
            def __enter__(self):
                scope.entered += 1
                scope.active = True

            def __exit__(self, *a):
                scope.active = False
        return _Cm()


def test_batch_of_reads_runs_inside_one_read_scope():
    """Пачка чтений — одна читающая транзакция: экран не видит половину изменений."""
    scope = Scope()
    inside = []

    class Probe:
        @read
        def at(self, n: int) -> bool:
            inside.append(scope.active)
            return scope.active

    d = Dispatcher(classes=frozenset({"bot"}), primary=frozenset({"bot"}), read_scope=scope)
    d.add("p", Probe())
    out = d.handle_batch(Session("bot"), [Request("p.at", {"n": i}, Meta(), i) for i in range(1, 4)])
    assert [r.result for r in out] == [True, True, True] and [r.id for r in out] == [1, 2, 3]
    assert scope.entered == 1


def test_batch_with_an_action_runs_without_the_read_scope():
    scope = Scope()
    d, api = make_dispatcher(greeter=None, read_scope=scope)
    out = d.handle_batch(Session("bot"), [_req("items.echo", {"n": 1}, id=1), _req("items.add", {"name": "a"}, id=2)])
    assert [r.error for r in out] == [None, None]
    assert scope.entered == 0


def test_batch_refuses_descriptors_and_executes_nothing():
    d, api = make_dispatcher(greeter=None)
    out = d.handle_batch(Session("bot"), [_req("items.add", {"name": "a"}, id=1),
                                          _req("items.write_fd", {"fd": 0, "text": "x"}, id=2, fds=1)])
    assert [r.error.name for r in out] == ["frame", "frame"]
    assert api.runs.get("add") is None


def test_batch_skips_responses_for_notifications():
    d, _ = make_dispatcher(greeter=None)
    out = d.handle_batch(Session("bot"), [_req("items.echo", {"n": 1}, id=None), _req("items.echo", {"n": 2}, id=7)])
    assert [(r.id, r.result) for r in out] == [(7, 2)]


# ── дескрипторы на стороне исполнителя ───────────────────────────────────────
def _pipe():
    r, w = os.pipe()
    return r, w


def test_descriptor_reaches_the_method():
    d, _ = make_dispatcher(greeter=None)
    r, w = _pipe()
    resp, _ = d.handle(Session("bot"), _req("items.write_fd", {"fd": 0, "text": "hi"}, fds=1), [w])
    assert resp.error is None
    assert read_all(r) == b"hi"
    os.close(r)


@pytest.mark.parametrize("case", ["not_greeted", "unknown", "class", "actor", "invalid", "count", "same_index",
                                  "no_fd_param", "hello"])
def test_descriptor_not_handed_to_method_is_closed_by_dispatcher(case):
    """Отказ до метода — дескриптор закрыт исполнителем: иначе каждый отказ
    оставлял бы у агента открытый файл, пока не кончится предел процесса."""
    d, api = make_dispatcher()
    if case in ("not_greeted", "hello"):
        s = Session("bot")
    elif case == "class":
        d, api = make_dispatcher(clients={"items.write_fd": frozenset({"bot"})})
        s = _greeted(d, client="guest", part="guest")  # операция классу закрыта
    else:
        s = _greeted(d)
    fds = [os.pipe()[1]]
    readers = []
    params, meta_fds, method, actor = {"fd": 0, "text": "x"}, 1, "items.write_fd", BOT_ACTOR
    if case == "unknown":
        method = "items.nope"
    elif case == "actor":
        actor = "cli:root"
    elif case == "invalid":
        params = {"fd": 0, "text": 5}
    elif case == "count":
        r2, w2 = os.pipe()
        readers.append(r2)
        fds.append(w2)
        meta_fds = 2
    elif case == "same_index":
        method, params = "items.pair_fd", {"a": 1, "b": 1}
        r2, w2 = os.pipe()
        readers.append(r2)
        fds.append(w2)
        meta_fds = 2
    elif case == "no_fd_param":
        method, params = "items.echo", {"n": 1}
    if case == "hello":
        req = Request("hello", hello.request_params("bot"), Meta(fds=1), 0)
    else:
        req = _req(method, params, actor=actor, fds=meta_fds)
    resp, _ = d.handle(s, req, list(fds))
    if case != "hello":
        assert resp.error is not None, f"{case}: ждали отказ"
    for fd in fds:
        with pytest.raises(OSError):
            os.fstat(fd)
    for r in readers:
        os.close(r)


def test_repeat_by_key_closes_the_new_descriptor():
    """Идемпотентный повтор метода не исполняет — приложенный к повтору дескриптор
    закрывает диспетчер."""
    class Up:
        @act
        def put(self, fd: Fd) -> int:
            os.close(fd)
            return 1

    d = Dispatcher(classes=frozenset({"bot"}), primary=frozenset({"bot"}))
    d.add("u", Up())
    s = Session("bot")
    for i in (1, 2):
        r, w = os.pipe()
        resp, _ = d.handle(s, Request("u.put", {"fd": 0}, Meta(idem="k", fds=1), i), [w])
        assert resp.error is None and resp.result == 1
        with pytest.raises(OSError):
            os.fstat(w)
        os.close(r)


def test_fd_count_must_match_signature():
    d, _ = make_dispatcher(greeter=None)
    base = open_fds()
    r, w = os.pipe()
    resp, _ = d.handle(Session("bot"), _req("items.echo", {"n": 1}, fds=1), [w])
    assert resp.error.name == "invalid" and resp.error.data["why"] == "fd_signature", resp.error
    os.close(r)
    assert open_fds() == base


def test_declared_fds_must_match_attached():
    d, _ = make_dispatcher(greeter=None)
    resp, _ = d.handle(Session("bot"), _req("items.write_fd", {"fd": 0, "text": "x"}, fds=1), [])
    assert resp.error.name == "frame"


def test_two_fd_params_get_their_own_descriptors():
    d, _ = make_dispatcher(greeter=None)
    ra, wa = os.pipe()
    rb, wb = os.pipe()
    resp, _ = d.handle(Session("bot"), _req("items.pair_fd", {"a": 1, "b": 0}, fds=2), [wb, wa])
    assert resp.error is None
    assert read_all(ra) == b"A" and read_all(rb) == b"B", "дескрипторы перепутаны по номерам"
    os.close(ra)
    os.close(rb)



# ── перечень операций ────────────────────────────────────────────────────────
class LongName:
    @read
    def a_name_that_is_longer_than_the_thirty_two(self) -> int:
        return 1


class WithProperty:
    evaluated = []

    @property
    def costly(self) -> int:
        WithProperty.evaluated.append(1)
        raise RuntimeError("свойство вычислено при регистрации")

    @read
    def get(self) -> int:
        return 1


def test_ops_of_is_the_single_list_for_dispatcher_and_stub():
    d, _ = make_dispatcher()
    assert {f"items.{n}" for n in ops_of(ItemsApi, "items")} == set(d.ops)


def test_op_name_the_frame_would_refuse_is_a_registration_error():
    """Имя, которого кадр не пропустит (сегмент длиннее 32), — отказ на старте,
    а не операция, до которой не дозвониться."""
    with pytest.raises(TypeError):
        ops_of(LongName, "m")
    with pytest.raises(TypeError):
        Dispatcher(classes=frozenset({"bot"}), primary=frozenset({"bot"})).add("m", LongName())
    with pytest.raises(TypeError):
        ops_of(Other, "Bad")


def test_properties_are_not_evaluated_at_registration():
    WithProperty.evaluated.clear()
    d = Dispatcher(classes=frozenset({"bot"}), primary=frozenset({"bot"}))
    d.add("p", WithProperty())
    assert set(d.ops) == {"p.get"} and WithProperty.evaluated == []


# ── идентификатор запроса ────────────────────────────────────────────────────
def test_last_link_letter_is_set_by_the_executor():
    """Букву звена ставит исполнитель по сессии: клиент класса `bot`, назвавшийся
    `c17`, в журнале виден как `b17` — под core его не выдать."""
    d, _ = make_dispatcher()
    s = _greeted(d)
    assert _ok(d, s, "items.whoami", rid="c17", id=17)["rid"] == "b17"
    assert _ok(d, s, "items.whoami", rid="x1>c99", id=17)["rid"] == "x1>b17", "номер своего звена взят у клиента"


def test_client_chain_is_cut_to_six_links_and_nested_call_still_works():
    """От цепочки клиента остаётся не больше шести звеньев: цепочка из восьми не
    ломает вложенный вызов соседа (кадр пропускает не больше восьми)."""
    inner, _ = make_dispatcher()
    nested = InProc(inner, client="bot", part="bot", via="agent")
    nested.hello()

    class Outer:
        @read
        def chain(self) -> str:
            who, _ = nested.call("items.whoami", actor=BOT_ACTOR)
            return who["rid"]

    d, _ = make_dispatcher()
    d.add("o", Outer())
    s = _greeted(d)
    long_rid = ">".join(f"a{i}" for i in range(1, 9))
    assert _ok(d, s, "items.whoami", rid=long_rid)["rid"].count(">") == 5
    got = _ok(d, s, "o.chain", rid=long_rid)
    assert got.count(">") == 5 and got.endswith(">b1>b2"), f"вложенный вызов: {got}"

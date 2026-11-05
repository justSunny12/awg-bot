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
from awgbot.proto.dispatch import Dispatcher, MemoryIdem, Outcome, Session, act, current_call, read
from awgbot.proto.errors import ApiError
from awgbot.proto.frame import Meta, Request
from awgbot.proto.types import Fd
from tests.protokit import BOT_ACTOR, make_dispatcher, open_fds, read_all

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
    d = Dispatcher(classes=frozenset({"bot"}))
    with pytest.raises(TypeError, match="helper"):
        d.add("m", NoKind())


def test_api_without_ops_is_a_registration_error():
    with pytest.raises(TypeError):
        Dispatcher(classes=frozenset({"bot"})).add("m", Empty())


def test_duplicate_op_name_is_a_registration_error():
    d = Dispatcher(classes=frozenset({"bot"}))
    d.add("items", Other())
    with pytest.raises(TypeError, match="items.get"):
        d.add("items", Other())


def test_clients_for_missing_op_and_unknown_class_are_refused():
    """Классы из реестра — только существующим операциям и только известным классам:
    опечатка в реестре не должна молча открыть или закрыть операцию."""
    d = Dispatcher(classes=frozenset({"bot"}))
    with pytest.raises(TypeError, match="other.nope"):
        d.add("other", Other(), clients={"other.get": frozenset({"bot"}), "other.nope": frozenset({"bot"})})
    d = Dispatcher(classes=frozenset({"bot"}))
    with pytest.raises(TypeError, match="cli"):
        d.add("other", Other(), clients={"other.get": frozenset({"cli"})})


def test_signature_outside_the_wire_fails_at_registration():
    """Сигнатура с float — ошибка на старте, а не на первом вызове."""
    with pytest.raises(SchemaError):
        Dispatcher(classes=frozenset({"bot"})).add("m", BadSig())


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


def test_class_outside_the_set_is_denied():
    d, _ = make_dispatcher(greeter=None)
    e = _err(d, Session("stranger"), "items.echo", {"n": 1})
    assert e.name == "denied" and e.data["why"] == "class"


def test_clients_narrow_the_op_to_listed_classes():
    """Сужение `clients` из реестра: операция только для `cli` боту закрыта."""
    d = Dispatcher(classes=frozenset({"bot", "cli"}), actor_rules={"bot": ("telegram:",), "cli": ("cli:root",)})
    d.add("other", Other(), clients={"other.get": frozenset({"cli"})})
    e = _err(d, Session("bot"), "other.get", {"id": 1})
    assert e.name == "denied" and e.data["why"] == "class"
    assert _ok(d, Session("cli"), "other.get", {"id": 1}, actor="cli:root") == 1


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
    d = Dispatcher(classes=frozenset({"bot"}))
    d.add("f", api)
    s = Session("bot")
    for i in (1, 2):
        resp, fds = d.handle(s, Request("f.make", {}, Meta(idem="k"), i))
        assert resp.error is None and resp.fds == 1 and len(fds) == 1
        os.close(fds[0])
    assert api.n == 2


def test_memory_idem_expires_after_ttl():
    store = MemoryIdem(ttl=0.05)
    assert store.begin("k", "p1") is None
    store.finish("k", Outcome(result=1))
    assert store.begin("k", "p1") == Outcome(result=1)
    with pytest.raises(ApiError):
        store.begin("k", "p2")
    time.sleep(0.1)
    assert store.begin("k", "p2") is None, "просроченный ключ всё ещё занят"


def test_memory_idem_evicts_oldest_at_the_ceiling():
    """Потолок числа ключей: старые вытесняются, свежие помнятся — память не растёт."""
    store = MemoryIdem(limit=4)
    for i in range(4):
        assert store.begin(f"k{i}", "p") is None
        store.finish(f"k{i}", Outcome(result=i))
        time.sleep(0.002)
    assert store.begin("k4", "p") is None
    assert store.begin("k0", "p") is None, "самый старый не вытеснен"
    assert store.begin("k3", "p") == Outcome(result=3), "свежий вытеснен"
    assert len(store._items) <= 4


def test_memory_idem_drop_frees_the_key():
    store = MemoryIdem()
    store.begin("k", "p")
    with pytest.raises(ApiError) as ei:
        store.begin("k", "p")
    assert ei.value.name == "busy"
    store.drop("k")
    assert store.begin("k", "p") is None


# ── текущий вызов, сбой, журнал действий ─────────────────────────────────────
def test_current_call_inside_and_outside():
    d, _ = make_dispatcher()
    s = _greeted(d)
    who = _ok(d, s, "items.whoami", idem="i1", rid="b9")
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
        e = _err(d, Session("bot"), "items.crash", rid="b5")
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
    assert seen[1][2].error.name == "failed"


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

    d = Dispatcher(classes=frozenset({"bot"}), read_scope=scope)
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
        s = _greeted(d, client="stranger")             # класса нет в наборе исполнителя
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

    d = Dispatcher(classes=frozenset({"bot"}))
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
    assert resp.error.name == "invalid" and "сигнатур" in resp.error.data["why"], resp.error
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


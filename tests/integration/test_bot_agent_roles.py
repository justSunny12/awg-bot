"""Роль бота по возможностям сборки агента и договор клиента агента на настоящих сборках
(awgbot/agent/serve.py `caps`, awgbot/bot/roles.py `of_caps`, awgbot/bot/routers.py, awgbot/bot/agent).

- сборки сервера, гостевого экземпляра, шлюза и шлюза без бота называют в привете свои возможности;
  те же, что у роли в обвязке тестов (`tests/botagent.ROLE_CAPS`);
- роль по возможностям — та же, что прежнее правило по окружению процесса (`config.ROLE`,
  `config.GUEST`), и диспетчер собирает те же роутеры в том же порядке;
- модули клиента — ровно модули сборки на проводе, у каждого — ровно операции договора; подпись каждой
  заглушки равна методу `Api` в исходнике договора (разбор `api.py`: имена, виды и порядок параметров,
  аннотации, значения по умолчанию, ответ), каждая — корутина;
- диспетчер бота кладёт клиента агента в данные обработчика, область события — первым промежуточным
  слоем снаружи, доступ — последним; без прежнего слоя пока не собирается.

Цена ошибки: гостевой экземпляр с ролью основы показал бы разделы хоста, которого здесь нет; шлюз с
ролью сервера — экраны пользователей; заглушка с подписью, разошедшейся с договором, ломает вызов
агента только в бою.
"""
from __future__ import annotations

import ast
import inspect
from pathlib import Path

import pytest

from awgbot.agent import serve
from awgbot.bot import roles
from awgbot.bot.agent import AgentClient, Scope, modules_of
from awgbot.bot.middleware import AccessMiddleware
from awgbot.bot.routers import make_dispatcher, role_of, routers_for
from awgbot.common import config
from awgbot.proto.ops import ops_of
from tests.botagent import ROLE_CAPS
from tests.unit import test_gw_cfg_apply as _apply

pytestmark = pytest.mark.integration

conf_dir, svc, host = _apply.conf_dir, _apply.svc, _apply.host


@pytest.fixture(params=["client", "guest", "gateway", "gateway_nobot"])
def build(request, monkeypatch):
    """(роль прежним правилом, прежний слой, гостевой ли экземпляр) — сборка как в процессе роли."""
    kind = request.param
    if kind.startswith("gateway"):
        monkeypatch.setattr(config, "ROLE", "gateway")
        monkeypatch.setattr(config, "GUEST", False)
        if kind == "gateway_nobot":
            monkeypatch.setattr(config, "BOT_TOKEN", "")
        s = request.getfixturevalue("svc")
        request.getfixturevalue("host")
        return "gateway", s, False
    monkeypatch.setattr(config, "ROLE", "client")
    monkeypatch.setattr(config, "GUEST", kind == "guest")
    return kind, request.getfixturevalue("services"), kind == "guest"


def test_the_build_names_its_capabilities_in_the_hello(build):
    role, services, guest = build
    want = ROLE_CAPS[role]
    assert serve.caps(services.agent, guest=guest) == want
    assert AgentClient.connect(serve.inproc(services.agent, guest=guest)).caps == frozenset(want)


def test_the_role_by_capabilities_is_the_role_by_the_former_rule(build):
    role, services, guest = build
    agent = AgentClient.connect(serve.inproc(services.agent, guest=guest))
    former = roles.GATEWAY if config.ROLE == "gateway" else (roles.GUEST if config.GUEST else roles.MAIN)
    assert roles.of_caps(agent.caps) is former
    assert role_of(agent.caps) == role
    dp = make_dispatcher(agent.caps, agent, services, reattach=True)
    assert [r.name for r in dp.sub_routers] == [r.name for r in routers_for(role)]


def test_the_client_has_exactly_the_modules_on_the_wire(build):
    _role, services, guest = build
    agent = AgentClient.connect(serve.inproc(services.agent, guest=guest))
    wire = {name for name, _api, _impl in serve.modules(services.agent)}
    table = modules_of(agent.caps)
    assert {module for module, _api in table.values()} == wire
    assert agent.modules == set(table)
    for attr, (module, api) in table.items():
        assert {n for n in vars(type(getattr(agent, attr))) if not n.startswith("_")} == set(ops_of(api, module))


def _decorated(fn: ast.FunctionDef) -> bool:
    for d in fn.decorator_list:
        d = d.func if isinstance(d, ast.Call) else d
        if (isinstance(d, ast.Name) and d.id in ("read", "act")) or (isinstance(d, ast.Attribute) and d.attr in ("read", "act")):
            return True
    return False


def _source_contract(api: type) -> dict[str, ast.FunctionDef]:
    """Методы класса договора по исходнику `api.py`, без импорта: что объявлено, а не что собрано."""
    tree = ast.parse(Path(inspect.getsourcefile(api)).read_text(encoding="utf-8"))
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == api.__name__)
    return {f.name: f for f in cls.body if isinstance(f, ast.FunctionDef) and _decorated(f)}


def _source_params(fn: ast.FunctionDef) -> list[tuple[str, str, str, object]]:
    a = fn.args
    plain = [*a.posonlyargs, *a.args]
    defaults = [None] * (len(plain) - len(a.defaults)) + list(a.defaults)
    out = []
    for i, (arg, default) in enumerate(zip(plain, defaults)):
        kind = "POSITIONAL_ONLY" if i < len(a.posonlyargs) else "POSITIONAL_OR_KEYWORD"
        out.append((arg.arg, kind, ast.unparse(arg.annotation) if arg.annotation else "", default))
    for arg, default in zip(a.kwonlyargs, a.kw_defaults):
        out.append((arg.arg, "KEYWORD_ONLY", ast.unparse(arg.annotation) if arg.annotation else "", default))
    assert a.vararg is None and a.kwarg is None, f"{fn.name}: *args/**kwargs в договоре"
    return out[1:]                                               # без self


def test_every_stub_signature_is_the_contract_method_by_its_source(build):
    _role, services, guest = build
    agent = AgentClient.connect(serve.inproc(services.agent, guest=guest))
    checked = 0
    for attr, (module, api) in modules_of(agent.caps).items():
        stub = getattr(agent, attr)
        declared = _source_contract(api)
        assert set(declared) == set(ops_of(api, module)), f"{module}: операции договора не по исходнику"
        for name, fn in declared.items():
            method = getattr(stub, name)
            assert inspect.iscoroutinefunction(method), f"{module}.{name}"
            sig = inspect.signature(method)
            got = [(p.name, p.kind.name, p.annotation if isinstance(p.annotation, str) else "", p.default)
                   for p in sig.parameters.values()]
            want = _source_params(fn)
            assert [g[:3] for g in got] == [w[:3] for w in want], f"{module}.{name}: {sig}"
            for (pname, _k, _a, value), (_n, _kk, _aa, node) in zip(got, want):
                if node is None:
                    assert value is inspect.Parameter.empty, f"{module}.{name}({pname}): значение по умолчанию"
                else:
                    try:
                        literal = ast.literal_eval(node)
                    except ValueError:
                        continue                                 # значение — имя из модуля: сверяет `same_signature`
                    assert value == literal, f"{module}.{name}({pname}): {value!r} вместо {literal!r}"
            assert sig.return_annotation == ast.unparse(fn.returns), f"{module}.{name}: ответ"
            checked += 1
    assert checked >= 3


def test_the_dispatcher_carries_the_agent_and_opens_the_scope_first(services):
    agent = AgentClient.connect(serve.inproc(services.agent))
    dp = make_dispatcher(agent.caps, agent, services, reattach=True)
    assert dp["agent"] is agent and dp["services"] is services
    for observer in (dp.message, dp.callback_query):
        chain = list(observer.outer_middleware)
        assert isinstance(chain[0], Scope) and isinstance(chain[-1], AccessMiddleware)
    with pytest.raises(TypeError):
        make_dispatcher(agent.caps, agent, None)

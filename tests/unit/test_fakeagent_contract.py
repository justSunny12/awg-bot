"""Подставной агент (tests/fakeagent.py) и его образцы (tests/fakeagent_samples/) — по договорам агента.

- сторож «образец = договор»: у каждого модуля сборок сервера, гостевого экземпляра и шлюза образец
  на каждую операцию договора и ни одного лишнего, каждый проходит кодек ответа операции (тот же
  `MethodCodec`, что у диспетчера) и не меняется на проводе; сторож ловит подложенные расхождения;
- подставной агент исполняет ровно модули и операции сборки — те же имена, вид (чтение или
  действие) и класс времени, что у договора; исполнитель с подписью не по договору не собирается;
- каждая операция каждой сборки отвечает своим образцом через клиента агента бота;
- поведение провода — как у настоящего агента: актор только `telegram:`, повтор действия под тем же
  ключом не исполняется второй раз и в записи действий одной строкой, секрет на один показ при
  повторе не отдаётся; отказ из образца — `ApiError` с кодом, молчание — `AgentDown`; ответ теста не
  по договору — отказ `result_signature`, а не ответ.

Цена ошибки: образец, разошедшийся с моделью, держал бы тесты бота зелёными на ответе, которого
настоящий агент не даст, — экран сломается только в бою; подставной агент, принимающий то, что
настоящий отвергает (чужой актор, повтор под ключом), прятал бы двойное исполнение нажатия.
"""
from __future__ import annotations

import inspect
import os
import typing

import pytest

from awgbot.bot.agent import AgentClient, AgentDown, ApiError, modules_of, scope
from awgbot.proto import dispatch as proto_dispatch
from awgbot.proto.ops import kind_of, ops_of, time_ms
from awgbot.proto.types import Fd
from tests import fakeagent
from tests.botagent import ROLE_CAPS
from tests.fakeagent import FakeAgent, blank, pipe_with, problems, samples_of
from tests.fakeagent_samples import ADMIN_TG

pytestmark = pytest.mark.unit

ACTOR = f"telegram:{ADMIN_TG}"


def _modules() -> dict[str, tuple[str, type]]:
    """Атрибут клиента → (модуль на проводе, договор) по всем трём сборкам."""
    found: dict[str, tuple[str, type]] = {}
    for caps in ROLE_CAPS.values():
        found.update(modules_of(caps))
    return found


MODULES = _modules()
# операция — один раз: у сборки шлюза модуль gw, прочие модули — у сборки сервера (у гостевой — их часть)
OPS = sorted(("gateway" if attr == "gw" else "client", attr, name)
             for attr, (module, api) in MODULES.items() for name in ops_of(api, module))


# ── образец = договор ───────────────────────────────────────────────────────

def test_the_samples_cover_every_module_of_the_three_builds():
    assert set(MODULES) == {"identity", "access", "users", "devices", "blocks", "configs", "peers", "subscription",
                            "mail", "eventq", "traffic", "resolver", "sshaccess", "health", "firewall", "migration", "backups",
                            "updates", "reserve", "routing", "settings", "slots", "gw"}, "у сборок появился модуль: заведи ему образцы"


@pytest.mark.parametrize("attr", sorted(MODULES))
def test_every_operation_has_a_sample_that_passes_its_answer_codec(attr):
    module, api = MODULES[attr]
    assert problems(module, api, samples_of(attr)) == []


def test_the_guard_reports_planted_mismatches():
    module, api = MODULES["devices"]
    good = samples_of("devices")
    assert problems(module, api, good) == []
    planted = dict(good)
    del planted["count"]
    planted["vanished"] = 1
    planted["get"] = good["list"]                                  # страница вместо устройства
    planted["owners"] = ApiError("failed", {"why": "x"})
    planted["rename"] = lambda device, title: None                 # имя аргумента не договора
    found = problems(module, api, planted)
    assert [line.split(":")[0] for line in found] == [
        "devices.count", "devices.vanished", "devices.get", "devices.owners", "devices.rename"], found
    backups, contract = MODULES["backups"]
    assert problems(backups, contract, {**samples_of("backups"), "open": 3}) == [
        "backups.open: ответ — дескриптор: образец — функция, открывающая его"]


def test_a_sample_that_changes_on_the_wire_is_reported():
    """Кортеж там, где договор держит список, кодек вернёт списком — тест сверял бы не то, что пришло."""
    module, api = MODULES["devices"]
    found = problems(module, api, {**samples_of("devices"), "mask_put": ()})
    assert found and found[0].startswith("devices.mask_put:"), found


# ── подставной агент = сборка ────────────────────────────────────────────────

@pytest.mark.parametrize("role", sorted(ROLE_CAPS))
def test_the_fake_serves_exactly_the_operations_of_the_build_with_their_kind_and_time(role):
    fake = FakeAgent(role)
    want = {f"{module}.{name}": fn for module, api in modules_of(ROLE_CAPS[role]).values()
            for name, fn in ops_of(api, module).items()}
    assert set(fake.dispatcher.ops) == set(want)
    for op, fn in want.items():
        served = fake.dispatcher.ops[op]
        assert (served.kind, served.limit_ms) == (kind_of(fn), time_ms(fn)), op
        assert inspect.signature(served.fn) == inspect.signature(fn).replace(
            parameters=list(inspect.signature(fn).parameters.values())[1:]), op


def test_an_executor_off_the_contract_signature_does_not_build(monkeypatch):
    """Исполнитель операции сверяется с договором при сборке — тем же правилом, что у настоящего агента."""
    real = fakeagent._method

    def renamed(fake, op, fn):
        run = real(fake, op, fn)
        if op != "devices.rename":
            return run

        def off(self, device: int, title: str) -> None:             # «title» вместо «name»
            return None
        return off
    monkeypatch.setattr(fakeagent, "_method", renamed)
    with pytest.raises(TypeError, match="devices.rename"):
        FakeAgent("client")


def test_the_welcome_names_the_capabilities_of_the_build():
    for role, caps in ROLE_CAPS.items():
        client = FakeAgent(role).client()
        assert client.caps == frozenset(caps) and client.modules == set(modules_of(caps)), role


# ── каждая операция отвечает образцом ───────────────────────────────────────

def _args(fn) -> tuple[dict, list[int]]:
    hints = typing.get_type_hints(fn, include_extras=True)
    args, fds = {}, []
    for name, p in inspect.signature(fn).parameters.items():
        if name == "self":
            continue
        if p.default is not p.empty:
            args[name] = p.default
        elif hints[name] is Fd:
            fds.append(pipe_with(b"DUMMY"))
            args[name] = fds[-1]
        else:
            args[name] = blank(hints[name])
    return args, fds


@pytest.mark.parametrize("role, attr, name", OPS)
async def test_every_operation_answers_its_sample_through_the_bot_client(role, attr, name):
    fake = FakeAgent(role)
    client = fake.client()
    module, api = MODULES[attr]
    fn = ops_of(api, module)[name]
    args, fds = _args(fn)
    try:
        with scope(ACTOR, "1:2:x"):
            got = await getattr(getattr(client, attr), name)(**args)
    finally:
        for fd in fds:
            os.close(fd)
    sample = samples_of(attr)[name]
    if typing.get_type_hints(fn)["return"] is Fd:
        try:
            assert os.read(got, 16) == b"DUMMY"
        finally:
            os.close(got)
    else:
        assert got == (sample(**args) if callable(sample) else sample)
    assert [(s.op, s.actor) for s in fake.calls] == [(f"{module}.{name}", ACTOR)]
    acted = kind_of(fn) == "act"
    assert [(d.op, d.actor, d.outcome) for d in fake.acts] == ([(f"{module}.{name}", ACTOR, "ok")] if acted else [])


# ── провод — как у настоящего агента ────────────────────────────────────────

async def test_a_repeated_key_does_not_act_twice():
    fake = FakeAgent("client")
    client = fake.client()
    with scope(ACTOR, "9:41:dv:rn"):
        first = await client.devices.rename(11, "Phone")
    with scope(ACTOR, "9:41:dv:rn"):
        again = await client.devices.rename(11, "Phone")
    with scope(ACTOR, "9:42:dv:rn"):
        await client.devices.rename(11, "Phone")
    assert again == first
    assert [d.idem for d in fake.acts] == ["9:41:dv:rn.1", "9:42:dv:rn.1"], "повтор под ключом исполнился"
    assert len(fake.calls) == 2


async def test_a_secret_is_not_shown_again_on_a_repeat():
    fake = FakeAgent("client")
    client = fake.client()
    with scope(ACTOR, "k"):
        issued = await client.identity.admin_code("first")
    with scope(ACTOR, "k"):
        with pytest.raises(ApiError) as e:
            await client.identity.admin_code("first")
    assert issued.code and (e.value.name, e.value.data.get("why")) == ("failed", proto_dispatch.SHOWN_ONCE)
    assert len(fake.acts) == 1


@pytest.mark.parametrize("actor", ["cli:root", None])
async def test_only_a_chat_account_may_act_through_the_bot_class(actor):
    fake = FakeAgent("gateway")
    client = fake.client()
    with scope(actor, "k"):
        with pytest.raises(ApiError) as e:
            await client.gw.repair()
    assert (e.value.name, e.value.data.get("why")) == ("denied", "actor")
    assert fake.calls == [] and fake.acts == []


async def test_a_refusal_from_the_sample_reaches_the_bot_as_an_api_error_and_is_journaled():
    fake = FakeAgent("client")
    fake.refuse("devices.rename", "failed", {"why": "name_taken"})
    client = fake.client()
    with scope(ACTOR, "k"):
        with pytest.raises(ApiError) as e:
            await client.devices.rename(11, "Phone")
    assert not isinstance(e.value, AgentDown)
    assert (e.value.name, e.value.data) == ("failed", {"why": "name_taken"})
    assert [(d.op, d.outcome) for d in fake.acts] == [("devices.rename", "failed")]


async def test_silence_is_agent_down_for_calls_batches_and_the_welcome():
    fake = FakeAgent("client")
    client = fake.client()
    fake.silence()
    with scope(ACTOR, "k"):
        with pytest.raises(AgentDown):
            await client.devices.get(11)
        with pytest.raises(AgentDown):
            await client.batch(client.users.get.call(7))
    with pytest.raises(AgentDown):
        AgentClient.connect(fake)
    assert fake.calls == []


async def test_an_answer_off_the_contract_is_a_refusal_and_not_an_answer():
    fake = FakeAgent("client")
    fake.answer("devices.count", "two")
    client = fake.client()
    with scope(ACTOR, None):
        with pytest.raises(ApiError) as e:
            await client.devices.count(7)
    assert (e.value.name, e.value.data.get("why")) == ("internal", "result_signature")


async def test_a_callable_sample_answers_by_the_arguments():
    fake = FakeAgent("client")
    phone = samples_of("devices")["get"]
    fake.answer("devices.rename", lambda device, name: type(phone)(**{**phone.__dict__, "id": device, "name": name}))
    client = fake.client()
    with scope(ACTOR, "k"):
        renamed = await client.devices.rename(12, "Tablet")
    assert (renamed.id, renamed.name) == (12, "Tablet")
    assert fake.acts[0].args == {"device": 12, "name": "Tablet"}


async def test_a_batch_reads_in_one_round_and_journals_nothing():
    fake = FakeAgent("client")
    client = fake.client()
    with scope(ACTOR, "k"):
        profile, usage = await client.batch(client.users.get.call(7), client.traffic.month.call(7))
    assert (profile, usage) == (samples_of("users")["get"], samples_of("traffic")["month"])
    assert [s.op for s in fake.calls] == ["users.get", "traffic.month"] and fake.acts == []


def test_an_operation_absent_from_the_build_has_no_answer_to_set():
    with pytest.raises(KeyError):
        FakeAgent("guest").answer("firewall.state", None)
    with pytest.raises(KeyError):
        FakeAgent("gateway").refuse("devices.get", "failed")

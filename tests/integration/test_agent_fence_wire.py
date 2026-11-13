"""Ограждение на настоящем агенте сервера: действие вне раздела «🛟 Резерв» при лишённом
кворума лидере до тела не доходит — с терминала, из чата, при сбое чтения ограждения.

- снятие устройства с терминала под ограждением — `denied{fenced}`: строка устройства и пир
  на подставном хосте на месте, в журнале действий пусто; кворум вернулся — тот же ключ
  исполняется (отказ под ключом не хранится);
- то же из чата бота; чтения проходят; действие раздела «🛟 Резерв» доходит до тела и
  отвечает своим словом; подтверждение показа событий терминалу проходит;
- чтение ограждения бросило — `unavailable{fence}`, тело не вызвано;
- каждое действие, открытое боту в сборке сервера: вне перечня политики — `denied{fenced}`
  раньше разбора аргументов, из перечня — до разбора аргументов доходит; без ограждения —
  доходят все;
- сборка сервера без модуля пары: отметка ограждения ничего не закрывает.

Цена ошибки: пир снят на хосте, а строка устройства под ограждением осталась; отказ,
сохранённый под ключом, — действие не исполняется и после возврата кворума; закрытое
действие раздела — администратор не уведёт пользователей с сервера без кворума.
"""
from __future__ import annotations

import pytest

from awgbot.agent import serve
from awgbot.agent.access.model import FENCE_UNREAD, FENCED
from awgbot.agent.access.policy import POLICY
from awgbot.common import config
from awgbot.domain.services import agentwire
from awgbot.proto import events as ev
from awgbot.proto.dispatch import Session
from awgbot.proto.frame import Meta, Request

pytestmark = pytest.mark.integration

ROOT = "cli:root"
OWNER = 5170
JUNK = {"_": 1}                                          # аргумент, которого нет ни у одной операции


def _session(client: str) -> Session:
    s = Session(client)
    s.part, s.greeted = client, True
    return s


def _call(d, client: str, method: str, params: dict | None = None, *, actor: str | None = None,
          idem: str | None = None):
    who = actor or (ROOT if client == "cli" else f"telegram:{config.ADMIN_ID}")
    resp = d.handle(_session(client), Request(method, params or {}, Meta(who, idem=idem), 1))[0]
    return (resp.error.name, resp.error.data.get("why")) if resp.error is not None else resp.result


def _journal(services) -> list[tuple[str, str, str]]:
    with services.agent.kernel.tx() as cur:
        return [tuple(r) for r in cur.execute("SELECT actor, op, outcome FROM action_log ORDER BY id")]


def _fence(services, on: bool = True) -> None:
    services.__dict__["_quo_fenced"] = bool(on)


@pytest.fixture()
def world(services, make_active_client, fake_awg, monkeypatch):
    """Администратор (его знают и чат, и терминал), владелец с устройством; снятие устройства
    открыто и терминалу — как будет, когда действие ему откроют."""
    services.ensure_admin_client()
    owner = make_active_client(name="Вера", tg_id=OWNER)
    phone = services.add_device(owner.id, "Телефон").device_id
    monkeypatch.setattr(serve, "ACTS", serve.ACTS | {"devices.remove"})
    return services, phone, fake_awg


def test_remove_from_the_terminal_is_refused_and_nothing_changes(world):
    services, phone, host = world
    peers = dict(host.peers)
    d = serve.dispatcher(services.agent)
    _fence(services)
    assert _call(d, "cli", "devices.remove", {"device": phone}, idem="k-rm") == ("denied", FENCED)
    assert services.db.get_device(phone) is not None, "устройство снято на сервере без кворума"
    assert host.peers == peers, "пир снят на хосте на сервере без кворума"
    assert _journal(services) == []
    _fence(services, False)                              # кворум вернулся: тот же ключ исполняется
    got = _call(d, "cli", "devices.remove", {"device": phone}, idem="k-rm")
    assert isinstance(got, dict) and got["device"] == phone, got
    assert services.db.get_device(phone) is None and host.peers != peers
    assert _journal(services) == [(ROOT, "devices.remove", "ok")]


def test_remove_from_the_chat_is_refused_too(world):
    services, phone, host = world
    peers = dict(host.peers)
    d = serve.dispatcher(services.agent)
    _fence(services)
    assert _call(d, "bot", "devices.remove", {"device": phone}) == ("denied", FENCED)
    assert _call(d, "bot", "devices.remove", {"device": phone}, actor=f"telegram:{OWNER}") == ("denied", FENCED)
    assert services.db.get_device(phone) is not None and host.peers == peers and _journal(services) == []


def test_reads_pass_the_fence(world):
    services, phone, _host = world
    d = serve.dispatcher(services.agent)
    _fence(services)
    assert _call(d, "bot", "reserve.fenced") is True
    got = _call(d, "bot", "devices.get", {"device": phone})
    assert isinstance(got, dict) and got["id"] == phone, got
    assert isinstance(_call(d, "cli", "users.list"), dict)


def test_a_reserve_action_reaches_its_body(world):
    """Пары нет — аварийного кода нет: отвечает тело действия, а не ограждение."""
    services, _phone, _host = world
    d = serve.dispatcher(services.agent)
    _fence(services)
    assert _call(d, "bot", "reserve.code_show") == ("failed", "no_code")


def test_the_terminal_acknowledges_events_while_fenced(world):
    services, _phone, _host = world
    [seq] = services.agent.events.emit(ev.evt_backup_missed, "", {"month": "2026-10", "has_gateways": False})
    d = serve.dispatcher(services.agent)
    _fence(services)
    assert isinstance(_call(d, "cli", "notify.eventq.pending"), dict)
    assert _call(d, "cli", "notify.eventq.ack", {"seqs": [seq]}, idem="k-ack") == 1


def test_a_fence_that_cannot_be_read_refuses_the_action(world):
    services, phone, host = world
    peers = dict(host.peers)

    def boom():
        raise RuntimeError("DUMMY")
    services.reserve_quorum_fenced = boom
    d = serve.dispatcher(services.agent)
    assert _call(d, "cli", "devices.remove", {"device": phone}, idem="k-x") == ("unavailable", FENCE_UNREAD)
    assert _call(d, "bot", "devices.remove", {"device": phone}) == ("unavailable", FENCE_UNREAD)
    assert services.db.get_device(phone) is not None and host.peers == peers and _journal(services) == []
    assert _call(d, "bot", "reserve.code_show") == ("failed", "no_code"), "действие раздела ждёт чтения ограждения"


def test_every_action_open_to_the_bot_is_refused_or_named_in_the_policy(world):
    """Отказ ограждения приходит раньше разбора аргументов; действие перечня политики до
    разбора доходит (лишний аргумент — `invalid`, тело не вызвано)."""
    services, _phone, _host = world
    d = serve.dispatcher(services.agent)
    acts = sorted(name for name, op in d.ops.items() if op.kind == "act" and "bot" in op.clients)
    assert len(acts) > 80 and "devices.remove" in acts and "reserve.move" in acts, len(acts)
    # действие только администратора второго сервера администратору закрыто ролью — раньше ограждения
    foreign = {"reserve.peer_admin_opened": "denied:role"}

    def ask(name: str) -> str:
        code, why = _call(d, "bot", name, JUNK)
        return code if code == "invalid" else f"{code}:{why}"      # до разбора аргументов дошло — причина не важна

    plain = {name: ask(name) for name in acts}
    assert plain == {name: foreign.get(name, "invalid") for name in acts}
    _fence(services)
    fenced = {name: ask(name) for name in acts}
    want = {name: foreign.get(name, "invalid" if POLICY[name].fenced else f"denied:{FENCED}") for name in acts}
    assert fenced == want, {n: (fenced[n], want[n]) for n in acts if fenced[n] != want[n]}
    assert _journal(services) == []


def test_a_build_without_the_pair_module_has_no_fence(world, monkeypatch):
    services, phone, _host = world
    real = agentwire.Agent
    monkeypatch.setattr(agentwire, "Agent", lambda kernel, **kw: real(kernel, **{**kw, "reserve": None}))
    agent = agentwire.build(services)
    assert agent.reserve is None
    d = serve.dispatcher(agent)
    assert "reserve.fenced" not in d.ops
    _fence(services)
    got = _call(d, "cli", "devices.remove", {"device": phone})
    assert isinstance(got, dict) and got["device"] == phone, got
    assert services.db.get_device(phone) is None

"""Мир команды `awg-bot firewall …` для тестов: настоящий модуль файервола агента
над базой во временном каталоге за диспетчером сокета (тем же путём провода, что у
живого сокета), исполнитель для терминала поверх него; служба хоста и Telegram —
подставные, настройки — в памяти.

Шаги сценариев (`tests/fwcli_scenarios.py`) исполняются здесь же — так же, как их
исполнял снимок эталона с прежней команды.
"""
from __future__ import annotations

import itertools
import json
import time as _time
import types
from pathlib import Path

import pytest

from awgbot.agent.firewall import api as fw_api
from awgbot.infra import nftguard
from awgbot.proto.dispatch import Dispatcher
from awgbot.proto.errors import RemoteError
from awgbot.proto.transport.inproc import InProc
from tests import fwcli_scenarios as sc
from tools import agentcli, firewall as fw, firewall_trial

GOLDEN = Path(__file__).resolve().parent / "fixtures" / "firewall_cli_golden.json"
NO_SOCK = "/nonexistent/agent.sock"
CORE_OPS = ("host_put", "host_try", "host_try_end", "host_state", "host_set")


def golden() -> dict:
    return json.loads(GOLDEN.read_text(encoding="utf-8"))


class Core:
    """Таблица файервола со слов службы хоста: идущая проба и её срок, постановки
    принятой. Принятая при идущей пробе снимает пробу — как у службы хоста."""

    def __init__(self, accepted):
        self.left = 0
        self.tries: list = []
        self.applied: list = []
        self.ends = 0
        self.removed = 0
        self.has_accepted = accepted

    def try_apply(self, spec, seconds):
        self.tries.append((spec, seconds))
        if not self.left:
            self.left = int(seconds)

    def try_end(self):
        self.ends += 1
        had, self.left = bool(self.left), 0
        return had

    def apply(self, spec):
        self.applied.append(spec)
        self.left = 0
        self.has_accepted = True

    def remove(self):
        self.removed += 1
        self.left = 0


class Chat:
    """Bot API со слов `tgsend`: что ушло в чат и что убрано."""

    def __init__(self):
        self.events: list = []
        self.ok = True
        self.next_id = 555

    def post(self, text, buttons=None, chat_id=None):
        if not self.ok:
            self.events.append(["post", text, [list(b) for b in buttons or []], 0])
            return 0
        self.next_id += 1
        self.events.append(["post", text, [list(b) for b in buttons or []], self.next_id])
        return self.next_id

    def send(self, text, buttons=None, chat_id=None):
        self.events.append(["send", text, [list(b) for b in buttons or []]])
        return self.ok

    def retire(self, message_id, chat_id=None):
        self.events.append(["retire", int(message_id)])
        return True


class Wire:
    """Провод до диспетчера: что команда спрашивала; `down` — сколько первых вызовов
    агент не принимает соединение; `lose` — у какой операции потерять первый ответ."""

    def __init__(self, inner):
        self.inner = inner
        self.seen: list[str] = []
        self.down = 0
        self.lose: str | None = None

    @property
    def via(self):
        return "agent"

    def call(self, method, params=None, *, actor=None, idem=None, dl=None, fds=()):
        if self.down:
            self.down -= 1
            raise RemoteError("unavailable", {"op": method, "why": "connect"}, via="agent")
        self.seen.append(method)
        got = self.inner.call(method, params, actor=actor, idem=idem, dl=dl, fds=fds)
        if method == self.lose:
            self.lose = None
            raise RemoteError("unavailable", {"op": method, "why": "io"}, via="agent")
        return got


def build(monkeypatch, tmp_path, start):
    """Настройки — в памяти, база — настоящая во временном каталоге, модуль файервола
    агента — настоящий за диспетчером сокета, служба хоста и Telegram — подставные."""
    from awgbot.agent.firewall.ops import Firewall
    from awgbot.agent.kernel.actor import call_actor
    from awgbot.agent.kernel.clock import Clock
    from awgbot.common import config, settings
    from awgbot.core.fw.model import HostPut, HostState, SetLive
    from awgbot.domain.services import agentports_firewall
    from awgbot.infra import tgsend
    from awgbot.infra.db import Database
    from awgbot.infra.nftguard import collect
    from awgbot.runtime.fwterm import TerminalFirewall
    from awgbot.util import timeutil
    store = {"app.firewall.enabled": start["enabled"], "app.firewall.ssh_allow": list(start["allow"]),
             "app.firewall.open_tcp": list(start.get("tcp", [])), "app.firewall.open_udp": list(start.get("udp", [])),
             "app.network.ssh_port": 22}
    monkeypatch.setattr(settings, "get", lambda k, d=None: store.get(k, d))
    monkeypatch.setattr(settings, "get_int", lambda k, d=0: int(store.get(k, d)))
    monkeypatch.setattr(settings, "get_bool", lambda k, d=False: bool(store.get(k, d)))
    monkeypatch.setattr(settings, "set_value", lambda k, v: store.__setitem__(k, v) or [k])
    monkeypatch.setattr(settings, "init", lambda d: None)
    monkeypatch.setattr(config, "ROLE", "main")
    admin = list(start["admin"])
    live = {"set": set(admin)}
    monkeypatch.setattr(nftguard, "enabled", lambda: bool(store["app.firewall.enabled"]))
    monkeypatch.setattr(nftguard, "tunnel_nets", lambda: list(sc.TUNNEL_NETS))
    monkeypatch.setattr(nftguard, "listen_ports", lambda: list(sc.UDP_PORTS))
    monkeypatch.setattr(collect, "zone_link_ports", lambda: [])
    monkeypatch.setattr(nftguard, "ufw_active", lambda: False)
    monkeypatch.setattr(nftguard, "wan_ifaces", lambda: [])
    monkeypatch.setattr(nftguard, "_resolve", lambda name: ["192.0.2.250"])
    monkeypatch.setattr(fw, "_ensure_nft", lambda: True)
    core = Core(start["accepted"])

    def view(spec):
        return [list(spec.ssh_allow4), bool(spec.filter)]

    def host_put(self, spec):
        had = core.left > 0
        if not spec.filter and core.has_accepted:
            core.remove()
        else:
            core.apply(view(spec))
        return HostPut(changed=True, try_ended=had)

    def host_set(self, name):
        if name != nftguard.SET_TUNNEL_ADMIN:
            pytest.fail(f"набор {name}")
        return SetLive(present=True, elems=tuple(sorted(live["set"])))
    monkeypatch.setattr(agentports_firewall._Core, "host_put", host_put)
    monkeypatch.setattr(agentports_firewall._Core, "host_try", lambda self, spec, s: core.try_apply(view(spec), s))
    monkeypatch.setattr(agentports_firewall._Core, "host_try_end", lambda self: core.try_end())
    monkeypatch.setattr(agentports_firewall._Core, "host_state", lambda self: HostState(
        table=True, accepted=core.has_accepted, in_file=True, nat=True, try_left=core.left))
    monkeypatch.setattr(agentports_firewall._Core, "host_set", host_set)
    monkeypatch.setattr(agentports_firewall._Host, "in_file", lambda self, spec: True)
    monkeypatch.setattr(agentports_firewall._Host, "table", lambda self, spec: "TABLE")
    chat = Chat()
    for name in ("post", "send", "retire"):
        monkeypatch.setattr(tgsend, name, getattr(chat, name))
    db_path = tmp_path / "bot.db"
    db = Database(str(db_path))
    db.init_schema()
    monkeypatch.setattr(config, "DB_PATH", str(db_path))
    monkeypatch.setenv("SUDO_USER", "admin")
    module = Firewall(db._kernel, clock=Clock(now=lambda: timeutil.now()),
                      ports=agentports_firewall.ports_for(db, admin=lambda: list(admin)), actor=call_actor)
    d = Dispatcher(classes=frozenset({"cli"}), primary=frozenset({"cli"}), actor_rules={"cli": ("cli:root",)})
    d.add("firewall", fw_api.Api, TerminalFirewall(module))
    wire = Wire(InProc(d, client="cli", part="cli", via="agent"))
    caller = agentcli.Keyed(wire, NO_SOCK, key="cli-t", sleep=lambda s: None)
    # ожидание агента — без настоящих секунд: часы идут скачками
    ticks = itertools.count(0, 5)
    monkeypatch.setattr(firewall_trial, "time", types.SimpleNamespace(monotonic=lambda: float(next(ticks)),
                                                                      sleep=lambda s: None))
    answers: list = []

    def tty(prompt):
        if not answers:
            pytest.fail(f"спросили в неинтерактиве: {prompt}")
        return answers.pop(0)
    monkeypatch.setattr(fw, "_tty_input", tty)
    return types.SimpleNamespace(store=store, core=core, chat=chat, db=db, db_path=db_path, live=live,
                                 answers=answers, wire=wire, caller=caller)


def maker(monkeypatch, tmp_path):
    """Фабрика миров для фикстуры: (сделать мир, закрыть все)."""
    made: list = []

    def make(**start):
        base = {"enabled": False, "allow": [], "admin": [], "accepted": True}
        where = tmp_path / f"w{len(made)}"
        where.mkdir()
        w = build(monkeypatch, where, {**base, **start})
        made.append(w)
        return w

    def close():
        for w in made:
            w.db.close()
    return make, close


def expire(w, *, past: bool):
    """Проба кончилась без команды: у службы хоста её нет; `past` — и срок записи вышел."""
    from awgbot.domain import fwtrial
    from awgbot.infra.db import Database
    w.core.left = 0
    db = Database(str(w.db_path))
    try:
        rec = fwtrial.current(db)
        rec["until"] = _time.time() + (-60 if past else 120)
        db.set_state(fwtrial.KEY, json.dumps(rec))
    finally:
        db.close()


def age(seconds: int, db_path) -> None:
    """Срок последней кончившейся пробы — столько секунд назад."""
    from awgbot.agent.firewall.store import LAST
    from awgbot.infra.db import Database
    db = Database(str(db_path))
    try:
        rec = json.loads(db.get_state(LAST))
        rec["until"] = _time.time() - int(seconds)
        db.set_state(LAST, json.dumps(rec))
    finally:
        db.close()


def refuse(monkeypatch, op):
    from awgbot.agent.firewall.ops import Refused
    from awgbot.domain.services import agentports_firewall

    def boom(self, *a, **k):
        raise Refused("unavailable", "", "", op)
    monkeypatch.setattr(agentports_firewall._Core, op, boom)


def host_down(monkeypatch):
    """Служба хоста лежит: внешние интерфейсы хоста не узнать (сборка таблицы отказывает
    словами прежнего слоя), каждая операция таблицы — «не отвечает»."""
    def no_wan():
        raise nftguard.GuardError(sc.HOST_DOWN)
    monkeypatch.setattr(nftguard, "wan_ifaces", no_wan)
    for op in CORE_OPS:
        refuse(monkeypatch, op)


def step(w, monkeypatch, st: dict) -> None:
    """Шаг сценария вокруг команды."""
    if "expire" in st:
        expire(w, past=st["expire"])
    elif "chat" in st:
        w.chat.ok = st["chat"]
    elif "refuse" in st:
        refuse(monkeypatch, st["refuse"])
    elif "live" in st:
        w.live["set"] = set(st["live"])
    elif "answers" in st:
        w.answers[:] = list(st["answers"])
    elif "aged" in st:
        age(st["aged"], w.db_path)
    elif "down" in st:
        host_down(monkeypatch)
    else:
        pytest.fail(f"шаг {st}")


def run(w, argv, capsys) -> tuple[int, str]:
    capsys.readouterr()
    w.chat.events.clear()
    rc = fw.main(list(argv), caller=w.caller)
    return rc, capsys.readouterr().out


def snapshot(w, argv, rc, out) -> dict:
    return {"argv": list(argv), "rc": rc, "out": out, "chat": list(w.chat.events),
            "store": {k: w.store[k] for k in sorted(w.store)},
            "core": {"tries": [[a, f, s] for (a, f), s in w.core.tries], "applied": [list(x) for x in w.core.applied],
                     "ends": w.core.ends, "removed": w.core.removed, "left": w.core.left}}

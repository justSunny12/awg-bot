"""Как тесты поднимают модуль `gw.join` — все догадки о том, чего договор не называет, в одном месте.

Что из договора (`gw/join/{api,model}.py`, реестр `st_gw_join`):
- шесть операций (`begin`, `progress`, `phase`, `fresh_uplink`, `doc_applied`, `first_start`); `begin`/`progress` —
  терминалу шлюза, пока администратора нет (`ADMINS`, `TERMINAL`, `unclaimed`); прочее — `@internal`;
- такт `gw.join.finish` (`OnDemand`, `wake=("gw.rekey",)`): фаза `keyed` — полная обвязка `gw.host.install` до
  удачи, фаза `linked`;
- исполняет порт `gw.rekey.JoinSide` (`open(box)` — конфиг новых ключей из ящика под ключом сопряжения; `fixed()` —
  постоянные ключи закреплены: фаза `keyed`);
- часть канала: входящие `join_eph`, `join_wrong`, `join_refused`, `join_ok`, `join_done_ok`; исходящие `join_done`,
  `installed` (один раз и только в первый час после первого запуска); поля `hello` сопряжения (`join`, `eph`,
  `host`); порт канала из токена (`Part.port`);
- нужды: `gw.host.quarantine_put(conf, channel_port)`, `install(channel_port, env)`; `gw.rekey.busy()`;
  `gw.channel.queue_drop()`, `hold(on)` (после `join_refused` — `True`, новая команда — `False`); `identity.admin_put`
  описателем из ящика `join_ok`; `wire.gwchan.jointoken`, `wire.sas`, `wire.gwchan.check.check_join_box`;
- событий на шлюзе нет.

Сборка — по докстроке `gw/join/build.py`:
1. `build(base, *, host, rekey, channel, identity, fresh, hostname) -> Built[Api]`: `host` — `gw.host.api.Api`,
   `channel` — `gw.channel.api.Api`, `rekey` — `gw.rekey.api.Api`, `identity` — `identity.api.Api`, `fresh` — «база от
   установщика» (`() -> bool`; стенд — `Scene.fresh`, по умолчанию свежая), `hostname` — шов имени машины
   (`() -> str`, поле `hello.host`).
2. Исполнения портов — `gw/join/serves.py::Part(join_api)` и `serves.JoinSide(join_api)`.
3. Конфиг линка на ключах токена: `[Interface] PrivateKey` — закрытый ключ шлюзовой стороны токена (base64),
   `Address` — адрес шлюза в /30 токена, `[Peer] PublicKey` — ключ стороны сервера, `Endpoint` — хост и порт линка
   токена (`jointoken.cidr`).
4. Ответы серверу (`join_done`, `installed`) уходят `channel.send` или `channel.queue` — тест принимает оба.
5. «Переход ключей сопряжения закреплён» модуль узнаёт портом `JoinSide.fixed()`, который `gw.rekey` зовёт в
   транзакции снятия перехода (стенд — `fixed`: вызов порта в транзакции владельца `gw.rekey`); живой конфиг линка
   (`gw.host.link_conf()`, сцена — `Scene.live`, по умолчанию постоянные ключи `LINK_CONF`) — окружение обвязки.
6. `install` ответил `retry{still_applying}`, `busy{applying}`, `failed`, или служба хоста временно отказала —
   следующий вызов не раньше `join.model.INSTALL_RETRY_S` от прошлого; такт сам просит планировщик разбудить его
   позже (тест двигает часы и зовёт такт).
7. Другая линия сервера в сессии сопряжения (`need_release`) — модуль видит её в `gw.channel.state().need` (канал
   словá другой линии частям не отдаёт): `progress().why == "version"`, `need` — выпуск из `State.need`. Отказ
   `begin` `failed{why: version}` — выпуск токена ниже своей линии (`proto.release.LINE`).
8. Отметка первого запуска — шаг старта модуля при `fresh()` истинном; повторный старт над той же базой
   (перезапуск) отметку не двигает; подключение командой отмечает «установлен» отправленным (итог сопряжения
   серверу — `join_done`, второго «установлен» нет).
9. Пометки устройства шлюзом нет: открытие обычной сессии (`Part.opened`) `gw.host` не спрашивает.
10. Перезапуск агента — сборка заново над той же базой (`restart`); шаги старта исполняет `Proc.start()`.
11. Есть ли линк на хосте при повторе той же команды, модуль узнаёт живым обходом `gw.host.probe()` (`link.handshake
    == "absent"` — интерфейса нет; сцена — `Scene.link_absent`, отказ обхода — `Scene.probe_error`).
12. Держатели вопросов прежнего сервера — место порта `needs.Past` (`past`); стенд — один держатель, который
    записывает, открыта ли транзакция записи при `forget()` (`Scene.forgets`), и может отказать
    (`Scene.forget_error`).
"""
from __future__ import annotations

import base64
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Mapping

from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.gw.channel.model import Server, State
from awgbot.agent.gw.host import api as gw_host_api
from awgbot.agent.gw.host.model import Applied, Link, Plumbing, Probe, Stale, Uplink
from awgbot.agent.gw.rekey import api as rekey_api
from awgbot.agent.gw.rekey.model import Rekey
from awgbot.agent.identity import api as identity_api
from awgbot.agent.identity.model import Participant
from awgbot.agent.kernel.clock import STORE_TZ
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.wiring import Bind, Built
from awgbot.agent.wire import envelope, sas
from awgbot.agent.wire.gwchan import jointoken, kinds
from awgbot.agent.wire.gwchan.doc import LinkConf
from awgbot.agent.wire.token import Obf
from awgbot.proto.errors import ApiError
from awgbot.proto.release import LINE
from tests5.kit import FakeClock, Stand, stand

NAME = "gw.join"
FINISH = "gw.join.finish"

JID = "0123456789abcdef"
JID2 = "fedcba9876543210"
SLOT = 2
CHANNEL_PORT = 8787
LINK_PORT = 51820
SERVER_HOST = "vpn.example.org"
GW_ADDR = "10.99.0.6"
GW_PRIV = b"\x31" * 32
VPS_PUB = b"\x32" * 32
HOSTNAME = "gw-one"
SERVER_VERSION = LINE                            # выпуск сервера в токене — своей линии (догадка 7)
OBF = Obf(jc=4, jmin=40, jmax=70, s=(15, 25, 35, 45), h=((100, 200), (300, 400), (500, 600), (700, 800)))

ADMIN_SUBJECT = "100000001"
ADMIN_HANDLE = "admin_one"
BOX = {"admin": [{"p": "telegram", "s": ADMIN_SUBJECT, "h": ADMIN_HANDLE}],
       "server_adapters": [{"p": "telegram", "handle": "srv_one_bot", "name": "Srv one"}],
       "slot": SLOT, "name": "gw-two"}
LINK_CONF = ("[Interface]\nPrivateKey = " + base64.b64encode(b"\x41" * 32).decode() + "\nAddress = 10.99.0.6/30\n\n"
             "[Peer]\nPublicKey = " + base64.b64encode(b"\x42" * 32).decode() + "\nAllowedIPs = 10.99.0.5/32\n"
             "Endpoint = vpn.example.org:51820\n")


def unix(at: datetime) -> int:
    return int(at.timestamp())


def moment_of(ts: int) -> str:
    return datetime.fromtimestamp(ts, STORE_TZ).isoformat(timespec="seconds")


def token(clock: FakeClock, *, join_id: str = JID, ttl_s: int = 3600, version: str = SERVER_VERSION) -> str:
    """Токен `AWGJ1.…` (собран договором провода)."""
    tok = jointoken.JoinToken(slot=SLOT, version=version, join_id=join_id, expires=unix(clock.now()) + ttl_s,
                              host=SERVER_HOST, link_port=LINK_PORT, channel_port=CHANNEL_PORT, gw_addr=GW_ADDR,
                              vps_pub=VPS_PUB, gw_priv=GW_PRIV, obf=OBF)
    return jointoken.encode(tok)


def command(clock: FakeClock, **kw: Any) -> str:
    """Команда подключения целиком, как её копируют из бота сервера."""
    return "curl -fsSL https://example.org/i | sudo bash -s -- --join " + token(clock, **kw)


def b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode()


def server_word(kind: str, body: Mapping[str, Any]) -> Mapping[str, Any]:
    return kinds.parse("server", {"t": kind, **body}).body


class ServerSide:
    """Вторая сторона сессии сопряжения: эфемерная пара сервера, общий секрет, код и ключ ящика (`wire/sas`)."""

    def __init__(self, hello: Mapping[Any, Any], *, join_id: str = JID, slot: int = SLOT) -> None:
        assert "eph" in hello, f"в hello нет эфемерного ключа: {dict(hello)}"
        self.gw_eph = envelope.unb64u(str(hello["eph"]))
        self.priv, self.pub = sas.new_pair()
        k = sas.shared(self.priv, self.gw_eph)
        self.code = sas.code(join_id, slot, self.gw_eph, self.pub, k)
        self.kp = sas.pair_key(join_id, k)

    def eph_word(self, clock: FakeClock, **over: Any) -> Mapping[str, Any]:
        body = {"nonce": envelope.nonce_b64(b"\x07" * envelope.NONCE_BYTES), "server": SERVER_VERSION, "line": LINE,
                "eph": envelope.b64u(self.pub), "slot": SLOT, "slot_name": "gw-two",
                "until": moment_of(unix(clock.now()) + 3600), **over}
        return server_word("join_eph", body)

    def ok_word(self, box: Mapping[str, Any] | None = None, key: bytes | None = None) -> Mapping[str, Any]:
        payload: dict[str, Any] = dict(box if box is not None else BOX)
        return server_word("join_ok", {"box": sas.seal(key or self.kp, payload)})

    def link_box(self, text: str = LINK_CONF, key: bytes | None = None) -> str:
        return sas.seal(key or self.kp, {"conf": text})


SERVER = Server(role="active", carries=True, standby=False, slot_name="gw-two", version=SERVER_VERSION, bot="",
                bot_name="", lan_virtual=())


class Scene:
    """Мир модуля: обвязка (`gw.host`), канал, смена ключей (`gw.rekey`), участники (`identity`)."""

    def __init__(self, clock: FakeClock) -> None:
        self.clock = clock
        self.quarantine: list[tuple[str, int | None]] = []
        self.quarantine_outcome: Any = "ok"            # "ok" | "failed" | исключение
        self.installs: list[tuple[int | None, Any]] = []
        self.install_outcomes: list[Any] = []          # "ok" | "retry" | "busy" | "failed"
        self.install_detail = "DUMMY plumbing"         # текст отказа `failed` (хвост вывода прогона)
        self.online = True
        self.joining = False
        self.need: str | None = None
        self.rk_busy = False
        self.rk_state: Rekey | None = None
        self.holds: list[bool] = []
        self.live: str | None = LINK_CONF              # живой конфиг линка (`link_conf`); None — конфига нет
        self.fresh = True                              # база от установщика (`fresh` сборки)
        self.link_absent = False                       # интерфейса линка на хосте нет (живой обход; после перезагрузки)
        self.probe_error: BaseException | None = None  # живой обход отказал
        g = self.gwhost = _fake(gw_host_api.Api, "gw.host.Api")
        g.answer_with("quarantine_put", self._quarantine)
        g.answer_with("install", self._install)
        g.answer_with("link_conf", lambda: None if self.live is None else LinkConf(conf=self.live))
        g.answer_with("probe", self._probe)
        self.channel = _fake(channel_api.Api, "gw.channel.Api")
        c = self.channel
        c.answer_with("state", lambda: State(online=self.online, since=None, joining=self.joining, need=self.need,
                                             need_here=self.need is not None))
        c.answer_with("server", lambda: SERVER)
        c.answer_with("send", lambda kind, body: self.online)
        c.answer_with("queue", lambda kind, body: None)
        c.answer_with("queue_drop", lambda: 0)
        c.answer_with("hold", lambda on: self.holds.append(on))
        self.reconnects = 0
        c.answer_with("reconnect", self._reconnect)
        self.rekey = _fake(rekey_api.Api, "gw.rekey.Api")
        self.rekey.answer_with("busy", lambda: self.rk_busy)
        self.rekey.answer_with("state", lambda: self.rk_state)
        self.identity = _fake(identity_api.Api, "identity.Api")
        self.identity.answer_with("admin_put", lambda bindings: Participant(id=1, name="", roles=["admin"],
                                                                            bindings=[], chat=None))
        self.hostname: Callable[[], str] = lambda: HOSTNAME
        self.kernel: Kernel | None = None
        self.forgets: list[bool] = []                 # `Past.forget()`: была ли открыта транзакция записи
        self.forget_error: BaseException | None = None

    def _reconnect(self) -> None:
        self.reconnects += 1

    def _probe(self) -> Probe:
        """Живой обход обвязки: важно одно — есть ли интерфейс линка в ядре (`absent` — нет)."""
        if self.probe_error is not None:
            raise self.probe_error
        hs = "absent" if self.link_absent else "fresh"
        link = Link(up=not self.link_absent, alive=not self.link_absent, handshake=hs,  # type: ignore[arg-type]
                    rx=0, tx=0, addr=None, peer=None,  # type: ignore[arg-type]
                    month="2026-01", month_rx=0, month_tx=0, at=self.clock.moment(),  # type: ignore[arg-type]
                    handshake_at=None if self.link_absent else self.clock.moment())
        up = Uplink(iface=None, handshake="absent", endpoint="", endpoint_is_ip=False, device="",
                    rule=None, route=None)
        plumb = Plumbing(unit="unknown", enabled=None, mark="unknown", lan_addr=None, router=None,
                         installed=False)
        return Probe(link=link, uplink=up, table=None, plumbing=plumb, checks=(), stale=Stale(), env=None, peer=None)

    def _quarantine(self, conf: LinkConf, channel_port: int | None) -> Applied:
        self.quarantine.append((conf.conf, channel_port))
        o = self.quarantine_outcome
        if isinstance(o, BaseException):
            raise o
        if o == "failed":
            return Applied(state="failed", changed=(), how=None, why="link_refused", detail="DUMMY no link")
        return Applied(state="ok", changed=("link",), how="restarted")

    def _install(self, channel_port: int | None, env: Any) -> Applied:
        self.installs.append((channel_port, env))
        o = self.install_outcomes.pop(0) if self.install_outcomes else "ok"
        if o == "busy":
            raise ApiError("busy", {"why": "applying"})
        if o == "retry":
            return Applied(state="retry", changed=(), how=None, why="still_applying")
        if o == "failed":
            return Applied(state="failed", changed=(), how=None, why="reassert", detail=self.install_detail)
        return Applied(state="ok", changed=("CLIENT_SUBNET",), how="restarted")

    def said(self, kind: str) -> list[Mapping[str, Any]]:
        out: list[Mapping[str, Any]] = []
        for call in self.channel.calls:
            if call.op in ("send", "queue") and call.args["kind"] == kind:
                out.append(kinds.parse("gateway", {"t": kind, **dict(call.args["body"])}).body)
        return out


class _Past:
    """Держатель вопросов прежнего сервера (порт `gw.join.needs.Past`)."""

    def __init__(self, scene: Scene) -> None:
        self.scene = scene

    def forget(self) -> None:
        k = self.scene.kernel
        self.scene.forgets.append(k is not None and k.conn().in_transaction)
        if self.scene.forget_error is not None:
            raise self.scene.forget_error


def _fake(proto: type, name: str) -> Any:
    from tests5.kit import fake
    return fake(proto, name)


class Proc:
    """Процесс агента над базой стенда: модуль, его часть канала и исполнение порта `JoinSide`."""

    def __init__(self, built: Built[Any]) -> None:
        from awgbot.agent.gw.join import serves as join_serves
        self.built = built
        self.api = built.api
        self.part = join_serves.Part(built.api)
        self.side = join_serves.JoinSide(built.api)

    def word(self, kind: str, body: Mapping[str, Any]) -> None:
        words: Any = self.part.words()
        assert kind in words, f"часть gw.join не разбирает слово {kind!r} (разбирает {sorted(words)})"
        words[kind](body)

    def finish(self) -> Any:
        found = [j for j in self.built.jobs if j.name == FINISH]
        assert found, f"такта {FINISH} нет у сборки (есть {[j.name for j in self.built.jobs]})"
        return found[0].run()

    def start(self) -> tuple[str, ...]:
        ran = []
        for s in self.built.starts:
            s.run()
            ran.append(s.name)
        return tuple(ran)


def _deps(scene: Scene) -> dict[str, Any]:
    past: Bind[tuple[_Past, ...]] = Bind("gw.join.past")
    past.put((_Past(scene),))
    return {"host": scene.gwhost, "channel": scene.channel, "rekey": scene.rekey, "identity": scene.identity,
            "past": past, "fresh": lambda: scene.fresh, "hostname": scene.hostname}


def join_stand(tmp_path: str | Path, scene: Scene | None = None, *,
               clock: FakeClock | None = None) -> tuple[Stand, Scene, Proc]:
    from awgbot.agent.gw.join import build as join_build
    clock = clock or (scene.clock if scene is not None else FakeClock())
    scene = scene or Scene(clock)
    Path(tmp_path).mkdir(parents=True, exist_ok=True)
    st = stand(join_build.build, NAME, tmp_path, role="gateway", clock=clock, **_deps(scene))
    scene.kernel = st.kernel
    return st, scene, Proc(st.built)


def restart(st: Stand, scene: Scene) -> Proc:
    from awgbot.agent.gw.join import build as join_build
    made = join_build.build(st.base, **_deps(scene))
    return Proc(made[0] if isinstance(made, tuple) else made)


def paired(st: Stand, scene: Scene, p: Proc) -> ServerSide:
    """Команда, приветствие сопряжения и верный код: ход `pairing` с кодом на экране."""
    p.api.begin(token(st.clock))
    srv = ServerSide(p.part.hello())
    p.word("join_eph", srv.eph_word(st.clock))
    return srv


def accepted(st: Stand, scene: Scene, p: Proc) -> ServerSide:
    """Код подтверждён у сервера: секреты ящиком `join_ok`, конфиг новых ключей открыт портом `JoinSide`."""
    srv = paired(st, scene, p)
    p.word("join_ok", srv.ok_word())
    assert p.side.open(srv.link_box()) is not None, "конфиг новых ключей не открылся ключом сопряжения"
    return srv


def fix(st: Stand, p: Proc) -> None:
    """`gw.rekey` закрепил переход после кода: порт `JoinSide.fixed()` в его транзакции — первым, затем снятие записи
    перехода (порядок фиксации: замок сопряжения раньше замка записи базы); переход снят — `state()` больше ничего не
    показывает."""
    from awgbot.agent.gw.rekey.store import Store as RekeyStore
    rk = RekeyStore(st.kernel, clock=st.base.clock)
    with st.kernel.tx(owner="gw.rekey"):
        p.side.fixed()
        rk.put({"id": "DUMMY", "phase": "switched"})   # модуля `gw.rekey` на стенде нет: запись и её снятие — здесь
        rk.clear()


def fixed(st: Stand, scene: Scene, p: Proc) -> ServerSide:
    """Код подтверждён, переход ключей сопряжения закреплён на постоянных ключах: фаза `keyed`."""
    srv = accepted(st, scene, p)
    scene.rk_state = None
    scene.rk_busy = False
    fix(st, p)
    assert p.api.phase() == "keyed", f"фиксация не дала фазу keyed: {p.api.phase()}"
    return srv


def linked(st: Stand, scene: Scene, p: Proc) -> ServerSide:
    """Ключи закреплены (`keyed`), коммит фиксации разбудил такт — полная обвязка встала."""
    srv = fixed(st, scene, p)
    st.sched.run_woken()
    assert p.api.phase() == "linked", f"сопряжение не дошло до полной обвязки: {p.api.phase()}"
    return srv


__all__ = ["ADMIN_HANDLE", "ADMIN_SUBJECT", "BOX", "CHANNEL_PORT", "FINISH", "GW_ADDR", "GW_PRIV", "HOSTNAME", "JID",
           "JID2", "LINK_CONF", "LINK_PORT", "NAME", "Proc", "SERVER", "SERVER_HOST", "SLOT", "Scene", "ServerSide",
           "VPS_PUB", "accepted", "b64", "command", "fix", "fixed", "join_stand", "linked", "moment_of",
           "paired", "restart", "server_word", "token", "unix"]

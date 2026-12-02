"""Как тесты поднимают модуль `gw.rekey` — все догадки о том, чего договор не называет, в одном месте.

Что из договора (`gw/rekey/{api,model}.py`, каталог событий, реестр `st_gw_rekey`):
- три операции (`state`, `busy`, `step`), порт `JoinSide`: `open(box) -> LinkConf | None`, `fixed()` (исполняет
  `gw.join`);
- такт `gw.rekey.step` (`Every(TICK_S)`); срок переключения `SWITCH_S`; поиск рабочего конфига `SEARCH_S` с шагом
  `SEARCH_STEP_S` (удваивается от и до); «линк мёртв» — признаком `gw.host.link().alive`, двумя замерами подряд;
- часть канала: входящие `link_next`, `link_go`, `link_cancel`; исходящие `link_ack` (причина — `RekeyWhy`) и
  `link_done`; фиксация — в `Part.opened` (первое подписанное слово сервера в новой сессии);
- вопрос раздела `link` — порт `gw.ask.Asker` (`sections`, `pending`, `answer`), события вопроса — `gw.ask.asked`,
  `gw.ask.closed`;
- нужды: `gw.host.link_switch(conf, joining)`, `link_conf()`, `link_peer()`, `issued_raise(at)`;
  `gw.channel.send`, `reconnect`; события `evt_gateway_link_keys_{superseded,withdrawn,failed,switched}`
  (`live = q:link`).

Сборка — по докстроке `gw/rekey/build.py`:
1. `build(base, *, host, ask, channel, join: Bind[JoinSide]) -> Built[Api]`: `host` — `gw.host.api.Api`,
   `channel` — `gw.channel.api.Api`, `ask` — `gw.ask.api.Api`, `join` — место порта `JoinSide` (берётся при вызове).
   Поиск меряет живое рукопожатие `gw.host.link_peer()` и судит по его `alive` (порог — у `gw.host`): сцена отвечает
   рукопожатием 10 с назад (`alive=True`), 900 с назад (`alive=False`), `None` (интерфейса линка нет — «мёртв») или
   отказом общей формы службы хоста (не узнать).
2. Исполнения портов — `gw/rekey/serves.py::Part(rekey_api)` и `serves.Asker(rekey_api)` (как у частей `gw.lan`,
   `gw.own`, `gw.svc`): слово разбирается в обработчике сразу; обработчику отдаётся тело, как его разобрал словарь.
3. Ответы серверу (`link_ack`, `link_done`) уходят `channel.send` или `channel.queue` — тест принимает оба пути;
   после переключения сессия на прежних ключах закрывается `channel.reconnect()`.
4. Конфиг перехода модуль собирает сам: новые ключи (свой закрытый, ключ сервера, PSK) — из присланного, всё прочее
   (`Endpoint`, `AllowedIPs`, keepalive, обфускация) — из стоящего (`link_conf()` в момент переключения); прежний
   конфиг для возврата — стоящий в тот же момент. Ключи сравниваются разбором `wgconf.parse`.
5. «Какие ключи работают» при фиксации решает стоящий конфиг (`link_conf()`), а не запись перехода.
6. Срок висящего вопроса и согласия без `link_go` — `ASKED_KEEP_S`, метка отказа — `DECLINED_KEEP_S` (сутки, как
   в 4.2.0).
7. Шаг старта модуля (в 4.2.0 — запуск частого такта) объявлен; его имя начинается с `gw.rekey.`.
8. Перезапуск агента — сборка заново над той же базой (`restart`): такты и шаги старта новой сборки тест зовёт сам.
9. Отпечаток пары в `Rekey.key_print` — `prints.key_fp` открытых ключей пары (порядок — какой выбрал модуль; тест
   принимает оба).
"""
from __future__ import annotations

import threading

import base64
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any, Callable, Mapping

from awgbot.agent.gw.ask import api as ask_api
from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.gw.channel.model import Server, State
from awgbot.agent.gw.host import api as gw_host_api
from awgbot.agent.gw.host.model import Applied, Link, LinkPeer
from awgbot.agent.gw.rekey import needs as rekey_needs
from awgbot.agent.kernel.wiring import Built
from awgbot.agent.wire import keys as wkeys
from awgbot.agent.wire import sas
from awgbot.agent.wire.gwchan import kinds, prints, reasons, wgconf
from awgbot.agent.wire.gwchan.doc import LinkConf
from awgbot.proto.errors import ApiError
from tests5.kit import FakeClock, Stand, bound, fake, stand

NAME = "gw.rekey"
STEP = "gw.rekey.step"
SUPERSEDED = "evt_gateway_link_keys_superseded"
WITHDRAWN = "evt_gateway_link_keys_withdrawn"
FAILED = "evt_gateway_link_keys_failed"
SWITCHED = "evt_gateway_link_keys_switched"
EVENTS = (SUPERSEDED, WITHDRAWN, FAILED, SWITCHED)

RID = "a1b2c3d4e5f6"
RID2 = "bbbb22223333"
RID3 = "cccc44445555"


def wg(byte: int) -> str:
    """Ключ-заглушка формы WireGuard (base64 от 32 байт), собранный в коде."""
    return base64.b64encode(bytes([byte]) * 32).decode()


def pub(priv: str) -> str:
    return wkeys.pubkey_of(priv)


# стоящие ключи линка и новые, которые пришлёт сервер
K_OLD, SRV_OLD, PSK_OLD = wg(0x11), pub(wg(0x12)), wg(0x13)
K_NEW, SRV_NEW, PSK_NEW = wg(0x21), pub(wg(0x22)), wg(0x23)
K_NEW2, SRV_NEW2, PSK_NEW2 = wg(0x31), pub(wg(0x32)), wg(0x33)

ADDR = "10.99.0.2/30"
ENDPOINT = "203.0.113.10:51820"
ALLOWED = "10.99.0.1/32, 10.8.0.0/24"


def conf(priv: str, srv: str, psk: str, *, addr: str = ADDR, endpoint: str = ENDPOINT, allowed: str = ALLOWED,
         keepalive: str = "25", extra: str = "") -> str:
    """Конфиг шлюзовой стороны линка (белый список вида `link`)."""
    return (f"[Interface]\nPrivateKey = {priv}\nAddress = {addr}\nJc = 4\nJmin = 40\nJmax = 70\n{extra}"
            f"\n[Peer]\nPublicKey = {srv}\nPresharedKey = {psk}\nAllowedIPs = {allowed}\nEndpoint = {endpoint}\n"
            f"PersistentKeepalive = {keepalive}\n")


STANDING = conf(K_OLD, SRV_OLD, PSK_OLD)
# новые ключи; Endpoint, AllowedIPs и keepalive приглашения — другие: переключение берёт их из стоящего
NEW = conf(K_NEW, SRV_NEW, PSK_NEW, endpoint="vpn2.example.org:51821", allowed="10.99.0.1/32",
           keepalive="30")
NEW2 = conf(K_NEW2, SRV_NEW2, PSK_NEW2)
FP_NEW = prints.key_fp(pub(K_NEW), SRV_NEW)
FP_NEW2 = prints.key_fp(pub(K_NEW2), SRV_NEW2)


def fps(priv: str, srv: str) -> set[str]:
    """Отпечатки пары в обоих порядках (догадка 9)."""
    return {prints.key_fp(pub(priv), srv), prints.key_fp(srv, pub(priv))}


@dataclass(frozen=True)
class Keys:
    """Ключи конфига линка: свой закрытый, ключ сервера, PSK; прочее — для сверки «взято из стоящего»."""
    priv: str
    srv: str
    psk: str
    endpoint: str
    allowed: str
    address: str


def keys_of(text: str) -> Keys:
    p = wgconf.parse(text)
    return Keys(priv=p.get("Interface", "PrivateKey"), srv=p.get("Peer", "PublicKey"),
                psk=p.get("Peer", "PresharedKey"), endpoint=p.get("Peer", "Endpoint"),
                allowed=", ".join(wgconf.split_list(p.get("Peer", "AllowedIPs"))),
                address=p.get("Interface", "Address"))


def server_word(kind: str, body: Mapping[str, Any]) -> Mapping[str, Any]:
    """Тело слова сервера, как его разобрал словарь."""
    return kinds.parse("server", {"t": kind, **body}).body                       # type: ignore[arg-type]


def next_word(rid: str = RID, text: str = NEW, *, auto: str | None = None, box: str | None = None,
              fp: str | None = None) -> Mapping[str, Any]:
    body: dict[str, Any] = {"id": rid, "fp": fp if fp is not None else prints.key_fp(*_pair(text))}
    if auto is not None:
        body["auto"] = auto
    if box is not None:
        body["box"] = box
    else:
        body["conf"] = text
    return server_word("link_next", body)


def _pair(text: str) -> tuple[str, str]:
    k = keys_of(text)
    return pub(k.priv), k.srv


def sealed_box(text: str = NEW, key: bytes = b"\x5a" * 32) -> str:
    """Ящик `link_next.box` сессии сопряжения (что внутри — знает исполнитель `JoinSide`, здесь подставной)."""
    return sas.seal(key, {"conf": text})


SERVER = Server(role="active", carries=True, standby=False, slot_name="gw-one", version="5.0.1", bot="",
                bot_name="", lan_virtual=())


class Crash(BaseException):
    """Процесс агента «упал» посреди вызова службы хоста (не `Exception`: тело его не ловит)."""


class Scene:
    """Мир модуля: обвязка шлюза (`gw.host`), канал, вопросы (`gw.ask`), исполнитель порта `JoinSide`."""

    def __init__(self, clock: FakeClock, *, live: str | None = STANDING) -> None:
        self.clock = clock
        self.live = live                           # стоящий конфиг линка; None — конфига нет
        self.alive = True                          # `Link.alive` последнего такта
        self.unknown = False                       # такт монитора не узнал линк (`handshake = unknown`)
        self.absent = False                        # интерфейса линка в ядре нет (`link_peer()` — `None`)
        self.online = True
        self.switches: list[tuple[str, bool]] = []     # (текст конфига, joining) каждого `link_switch`
        self.outcomes: list[Any] = []              # исходы следующих `link_switch`: "ok" | "busy" | "failed" | исключение
                                                   # | готовый `Applied` (как есть, конфиг не ставится)
        self.on_switch: Callable[[str], None] | None = None
        self.issued: list[str] = []
        self.join_conf: str | None = None          # что откроет `JoinSide.open`
        self.gwhost = fake(gw_host_api.Api, "gw.host.Api")
        g = self.gwhost
        g.answer_with("link_conf", lambda: None if self.live is None else LinkConf(conf=self.live))
        g.answer_with("link", self._link)
        g.answer_with("link_peer", self._peer)
        g.answer_with("link_switch", self._switch)
        g.answer_with("issued_raise", lambda at: self.issued.append(at))
        self.channel = fake(channel_api.Api, "gw.channel.Api")
        c = self.channel
        c.answer_with("state", lambda: State(online=self.online, since=None, joining=False, need=None,
                                             need_here=False))
        c.answer_with("server", lambda: SERVER)
        c.answer_with("send", lambda kind, body: self.online)
        c.answer_with("queue", lambda kind, body: None)
        c.answer_with("queue_drop", lambda: 0)
        c.answer_with("reconnect", lambda: None)
        self.ask = fake(ask_api.Api, "gw.ask.Api")
        self.ask.answer_with("asked", lambda section: None)
        self.ask.answer_with("closed", lambda section, how: None)
        self.join = fake(rekey_needs.JoinSide, "gw.rekey.JoinSide")
        self.join.answer_with("open", lambda box: None if self.join_conf is None else LinkConf(conf=self.join_conf))
        self.fixed_error: BaseException | None = None      # отказ записи исполнителя `JoinSide.fixed`
        self.fixed_in_tx: list[bool] = []                  # была ли открыта транзакция базы при вызове
        self.join_lock: threading.Lock | None = None       # замок сопряжения исполнителя `JoinSide.fixed`
        self.at_fixed = threading.Event()                  # фиксация дошла до порта
        self.kernel: Any = None
        self.join.answer_with("fixed", self._fixed)

    def _fixed(self) -> None:
        if self.join_lock is not None:
            self.at_fixed.set()
            with self.join_lock:
                pass
        if self.kernel is not None:
            depth = getattr(getattr(self.kernel, "_txl", None), "depth", 0) or 0
            self.fixed_in_tx.append(bool(depth))
        if self.fixed_error is not None:
            raise self.fixed_error

    # ── обвязка ──────────────────────────────────────────────────────────────
    def _link(self) -> Link:
        if self.unknown:
            return Link(up=False, alive=False, handshake="unknown", age=None, rx=0, tx=0, addr=None, peer=None,
                        month="2026-01", month_rx=0, month_tx=0, at=self.clock.moment())
        return Link(up=True, alive=self.alive, handshake="fresh" if self.alive else "stale",
                    age=10 if self.alive else 900, rx=0, tx=0, addr=ADDR, peer=None, month="2026-01", month_rx=0,
                    month_tx=0, at=self.clock.moment())

    def _peer(self) -> LinkPeer | None:
        """Пир линка у ядра сейчас: рукопожатие 10 с назад (жив) или 900 с назад (мёртв) — суждение `alive` даёт
        `gw.host`; интерфейса нет — `None`; не узнать — отказ общей формы службы хоста."""
        if self.unknown:
            raise ApiError("unavailable", {"via": "core", "op": "iface.show", "code": "unavailable", "why": "connect"})
        if self.absent:
            return None
        ago = 10 if self.alive else 900
        return LinkPeer(pub=SRV_OLD, addr="203.0.113.10", port=51820,
                        handshake=self.clock.clock.moment(self.clock.now() - timedelta(seconds=ago)),
                        alive=self.alive)

    def _switch(self, conf: LinkConf, joining: bool = False) -> Applied:
        self.switches.append((conf.conf, joining))
        if self.on_switch is not None:
            self.on_switch(conf.conf)
        outcome = self.outcomes.pop(0) if self.outcomes else "ok"
        if isinstance(outcome, BaseException):
            raise outcome
        if isinstance(outcome, Applied):
            return outcome
        if outcome == "busy":
            raise ApiError("busy", {"why": "applying"})
        if outcome == "failed":
            return Applied(state="failed", changed=(), how=None, why="link_refused", detail="DUMMY refused")
        self.live = conf.conf
        return Applied(state="ok", changed=("link",), how="restarted")

    # ── журнал ───────────────────────────────────────────────────────────────
    def said(self, kind: str) -> list[Mapping[str, Any]]:
        """Тела слов `kind`, ушедших серверу (`send` или `queue`), — разобранные словарём стороны шлюза."""
        out: list[Mapping[str, Any]] = []
        for call in self.channel.calls:
            if call.op in ("send", "queue") and call.args["kind"] == kind:
                out.append(kinds.parse("gateway", {"t": kind, **dict(call.args["body"])}).body)
        return out

    def acks(self, rid: str | None = None) -> list[tuple[str, str, str]]:
        """Ответы `link_ack`: (номер, состояние, код причины или пусто)."""
        out = []
        for b in self.said("link_ack"):
            why = reasons.parse_reason("rekey", b["why"]).c if "why" in b else ""
            if rid is None or b["id"] == rid:
                out.append((str(b["id"]), str(b["state"]), why))
        return out

    def asked(self) -> list[str]:
        return [str(c["section"]) for c in self.ask.calls_of("asked")]

    def closed(self) -> list[tuple[str, str]]:
        return [(str(c["section"]), str(c["how"])) for c in self.ask.calls_of("closed")]

    def switched_keys(self) -> list[Keys]:
        return [keys_of(text) for text, _ in self.switches]


class Proc:
    """Процесс агента над базой стенда: собранный модуль, его часть канала и владелец вопросов."""

    def __init__(self, built: Built[Any]) -> None:
        from awgbot.agent.gw.rekey import serves as rekey_serves
        self.built = built
        self.api = built.api
        self.part = rekey_serves.Part(built.api)
        self.asker = rekey_serves.Asker(built.api)

    def word(self, kind: str, body: Mapping[str, Any]) -> None:
        words = self.part.words()
        assert kind in words, f"часть gw.rekey не разбирает слово {kind!r} (разбирает {sorted(words)})"
        words[kind](body)

    def tick(self) -> Any:
        found = [j for j in self.built.jobs if j.name == STEP]
        assert found, f"такта {STEP} нет у сборки (есть {[j.name for j in self.built.jobs]})"
        return found[0].run()

    def start(self) -> tuple[str, ...]:
        ran = []
        for s in self.built.starts:
            s.run()
            ran.append(s.name)
        return tuple(ran)

    def question(self) -> Any:
        """Висящий вопрос раздела `link` глазами `gw.ask` (порт `Asker.pending`); нет — `None`."""
        got = [q for q in self.asker.pending() if q.section == "link"]
        return got[0] if got else None

    def answer(self, accept: bool) -> Any:
        q = self.question()
        assert q is not None, "вопроса о ключах линка нет"
        return self.asker.answer("link", q.server_print, accept)


def _deps(scene: Scene) -> dict[str, Any]:
    return {"host": scene.gwhost, "channel": scene.channel, "ask": scene.ask,
            "join": bound(scene.join, "gw.rekey.JoinSide")}


def rekey_stand(tmp_path: str | Path, scene: Scene | None = None, *,
                clock: FakeClock | None = None) -> tuple[Stand, Scene, Proc]:
    """Модуль `gw.rekey` своей сборкой над `Scene`; `Proc` — его часть канала и владелец вопросов."""
    from awgbot.agent.gw.rekey import build as rekey_build
    clock = clock or (scene.clock if scene is not None else FakeClock())
    scene = scene or Scene(clock)
    Path(tmp_path).mkdir(parents=True, exist_ok=True)
    st = stand(rekey_build.build, NAME, tmp_path, role="gateway", clock=clock, **_deps(scene))
    scene.kernel = st.kernel
    return st, scene, Proc(st.built)


def restart(st: Stand, scene: Scene) -> Proc:
    """Перезапуск агента: модуль собран заново над той же базой (память прежнего исполнителя пропала)."""
    from awgbot.agent.gw.rekey import build as rekey_build
    made = rekey_build.build(st.base, **_deps(scene))
    built = made[0] if isinstance(made, tuple) else made
    return Proc(built)


def asked_and_ready(p: Proc, rid: str = RID, text: str = NEW) -> None:
    """Приглашение с вопросом человеку и его «Применить»."""
    p.word("link_next", next_word(rid, text))
    p.answer(True)


def switched(st: Stand, p: Proc, rid: str = RID, text: str = NEW) -> None:
    """Согласие и `link_go`: шлюз на новых ключах, ждёт ответа сервера."""
    asked_and_ready(p, rid, text)
    p.word("link_go", server_word("link_go", {"id": rid}))


def ticks(st: Stand, p: Proc, scene: Scene, seconds: int, step: int = 10) -> list[float]:
    """Такт каждые `step` с в течение `seconds`; ответ — моменты (с от начала), когда линк переставляли."""
    from tests5.kit.clock import T0
    out: list[float] = []
    passed = 0
    while passed < seconds:
        st.clock.shift(seconds=step)
        passed += step
        before = len(scene.switches)
        p.tick()
        if len(scene.switches) > before:
            out.append((st.clock.now() - T0).total_seconds())
    return out


__all__ = ["ADDR", "ALLOWED", "Crash", "ENDPOINT", "EVENTS", "FAILED", "FP_NEW", "FP_NEW2", "K_NEW", "K_NEW2",
           "K_OLD", "Keys", "NAME", "NEW", "NEW2", "PSK_NEW", "PSK_OLD", "Proc", "RID", "RID2", "RID3", "SERVER",
           "SRV_NEW", "SRV_NEW2", "SRV_OLD", "STANDING", "STEP", "SUPERSEDED", "SWITCHED", "Scene", "WITHDRAWN",
           "asked_and_ready", "conf", "fps", "keys_of", "next_word", "pub", "rekey_stand", "restart", "sealed_box",
           "server_word", "switched", "ticks", "wg"]

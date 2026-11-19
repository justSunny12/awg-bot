"""Как тесты поднимают модуль `gw.channel` — все догадки о том, чего договор не называет, в одном месте.

Что из договора (`gw/channel/{api,model}.py`): десять операций; порты `Part` (части со словами, перечень сборки в
порядке слоёв) и `ForeignServer` (поставщик слова чужой формы — один или ни одного); долгая задача
`gw.channel.session` (цикл подключения с паузами `SESSION_PAUSES_S` и сдвигом 30 %); такт `gw.channel.watch`
(`OnDemand`, `wake=("gw.host",)`); нужды — `gw.host.env()` (порт канала), `gw.host.link_conf()` (ключ подписи из
закрытого ключа линка), `gw.host.link()` (свой адрес линка → адрес сервера `wire.gwchan.link.link_hosts`, линк жив),
`updates.alive(reason="channel")`; хранилище `st_gw_channel` (`server`, `queue`, `retry`); событий нет.

Догадки (на стыке правится только этот файл; автор тела описывает шов докстрокой `build.py`):
1. `gw/channel/build.py::build(base, *, host: gw.host.api.Api, updates: updates.api.Api,
   parts: Bind[tuple[Part, ...]], foreign: Bind[ForeignServer], monotonic: Callable[[], float],
   transport: Net) -> Built[Api]`; перечень частей и поставщик берутся при вызове (не при сборке); поставщика нет —
   место `foreign` не поставлено (как `slots.foreign_hello`).
2. Шов сети — `transport.connect(addr, port, timeout_s) -> Conn` (`_pipe.py`: `readline(limit, timeout_s)`,
   `write(data, timeout_s)`, `close()`); соединения нет — `OSError`. Срок чтения строки транспорт считает своими
   часами; тестовый — по `monotonic` сборки.
3. Паузы переподключения и сроки ожидания (`RELAY_WAIT_S`, `LINK_GONE_S`) тело отсчитывает по `monotonic` сборки и
   ждёт не дольше короткого шага настоящего времени (поток, ждущий по настоящим часам, договору запрещён): пауза
   кончается сдвигом подставных часов (`Ch.advance`), а не ожиданием теста.
4. Адрес сервера — `link_hosts(gw.host.link().addr)` (`addr` — «адрес/30» линка), порт — `Part.port()` первой части,
   назвавшей его, иначе `gw.host.env().channel_port`, иначе `wire.gwchan.link.DEFAULT_PORT`.
5. Ключ подписи — `envelope.channel_key` от строки `PrivateKey` конфига `gw.host.link_conf()`.
6. Отправка по порядку: слова, ушедшие через `send`, `queue`, `snapshot_put`, приходят серверу в порядке вызовов;
   поэтому «больше ничего не ушло» тест проверяет словом-меткой (`api.send("installed", {})` — у вида пустое тело).
7. Конфиг линка «пропал» — `gw.host.link_conf()` отвечает `None` (и линк не поднят); такт `gw.channel.watch`
   замечает это на своём запуске; гасит клиента первый запуск такта позже `LINK_GONE_S` от первого «нет».

Подставные соседи — по протоколам договора (`fake`): незаданный вызов — `Unprogrammed`, провал теста. Части
(`Part`) пишут общий журнал `Scene.journal`: `("opened", имя, Server)`, `("word", имя, вид, тело)`,
`("closed", имя)`, `("seen", слово, момент)` у поставщика чужой формы.
"""
from __future__ import annotations

import base64
import threading
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.gw.channel.model import SESSION_PAUSES_S, Server, State
from awgbot.agent.gw.host import api as gw_host_api
from awgbot.agent.gw.host.model import Env, Link
from awgbot.agent.kernel.wiring import Bind
from awgbot.agent.updates import api as updates_api
from awgbot.agent.wire.gwchan import link as wlink
from awgbot.agent.wire.gwchan import snapshot
from awgbot.agent.wire.gwchan.doc import LinkConf
from tests5.kit import FakeClock, Stand, bound, fake, stand

from ._pipe import FACT_S, WAIT_S, Net, Peer, Runner, wait
from ._srv import Srv

NAME = "gw.channel"
TASK = "gw.channel.session"
WATCH = "gw.channel.watch"
MARK = "installed"                                   # слово-метка «всё, что ушло раньше, уже пришло»

# закрытый ключ линка — заглушка, собранная в коде (base64 от 32 байт)
PRIV = base64.b64encode(b"DUMMY-GW-CHANNEL-LINK-PRIV-32B!!").decode()
PEER_PUB = base64.b64encode(b"\x22" * 32).decode()
LINK_ADDR = "10.99.0.2/30"
SERVER_ADDR, GW_ADDR = wlink.link_hosts(LINK_ADDR)
CONF = (f"[Interface]\nPrivateKey = {PRIV}\nAddress = {LINK_ADDR}\n\n[Peer]\nPublicKey = {PEER_PUB}\n"
        f"AllowedIPs = {SERVER_ADDR}/32\nEndpoint = 203.0.113.10:51820\nPersistentKeepalive = 25\n")


class Scene:
    """Мир модуля: обвязка шлюза (`gw.host`), сторож обновления (`updates`), части канала и поставщик чужой
    формы. Состояние меняет тест полями; соседи отвечают из него."""

    def __init__(self, clock: FakeClock) -> None:
        self.clock = clock
        self.journal: list[tuple[Any, ...]] = []
        self.lock = threading.Lock()
        self.port: int | None = None                 # `Env.channel_port`
        self.conf: str | None = CONF                 # `link_conf()`; None — конфига линка нет
        self.alive = True                            # `Link.alive`
        self.addr: str | None = LINK_ADDR            # `Link.addr`
        self.host = fake(gw_host_api.Api, "gw.host.Api")
        self.host.answer_with("env", self._env)
        self.host.answer_with("link_conf", lambda: None if self.conf is None else LinkConf(conf=self.conf))
        self.host.answer_with("link", self._link)
        self.updates = fake(updates_api.Api, "updates.Api")
        self.updates.answer("alive", True)
        self.parts: list[Any] = []
        self.foreign: Any = None

    def _env(self) -> Env:
        return Env(client_subnet="10.8.0.0/24", link_if="awg-link", admin_ips=("10.8.0.2",), lan_mode=False,
                   lan_subnets=(), peer_lan_nets=(), resolver=None, channel_port=self.port)

    def _link(self) -> Link:
        up = self.conf is not None
        return Link(up=up, alive=up and self.alive, handshake="fresh" if up and self.alive else "absent",
                    age=5 if up else None, rx=0, tx=0, addr=self.addr if up else None, peer=None,
                    month="2026-01", month_rx=0, month_tx=0, at=self.clock.moment())

    def log(self, *entry: Any) -> None:
        with self.lock:
            self.journal.append(entry)

    def entries(self, what: str | None = None) -> list[tuple[Any, ...]]:
        with self.lock:
            return [e for e in self.journal if what is None or e[0] == what]

    # ── части ────────────────────────────────────────────────────────────────
    def part(self, name: str, words: Iterable[str] = (), *, urgent: Iterable[str] = (),
             hello: Mapping[str, Any] | None = None, port: int | None = None,
             on_word: Callable[[str, Mapping[str, Any]], None] | None = None,
             on_open: Callable[[Server], None] | None = None) -> Any:
        """Часть по протоколу `Part`: разбирает `words` (каждое — в журнал, затем `on_word`), `urgent` — мимо
        очереди обработки, `hello` — поля приветствия, `port` — порт своей сессии."""
        p = fake(channel_api.Part, f"Part/{name}")
        p.answer("name", name)
        p.answer_with("hello", lambda: dict(hello or {}))
        handlers = {k: self._handler(name, k, on_word) for k in words}
        p.answer_with("words", lambda: dict(handlers))
        p.answer_with("urgent", lambda: frozenset(urgent))

        def opened(server: Server) -> None:
            self.log("opened", name, server)
            if on_open is not None:
                on_open(server)
        p.answer_with("opened", opened)
        p.answer_with("closed", lambda: self.log("closed", name))
        p.answer_with("port", lambda: port)
        self.parts.append(p)
        return p

    def _handler(self, name: str, kind: str,
                 on_word: Callable[[str, Mapping[str, Any]], None] | None) -> Callable[[Any], None]:
        def handle(body: Any) -> None:
            self.log("word", name, kind, dict(body))
            if on_word is not None:
                on_word(kind, body)
        return handle

    def provider(self, raises: BaseException | None = None) -> Any:
        """Поставщик чужой формы по протоколу `ForeignServer`."""
        f = fake(channel_api.ForeignServer, "ForeignServer")

        def seen(word: Any, at: str) -> None:
            self.log("seen", dict(word), at)
            if raises is not None:
                raise raises
        f.answer_with("seen", seen)
        self.foreign = f
        return f

    def words(self, name: str | None = None) -> list[tuple[str, dict[str, Any]]]:
        """Принятые частями слова по порядку: (вид, тело)."""
        return [(e[2], e[3]) for e in self.entries("word") if name is None or e[1] == name]


class Ch:
    """Модуль `gw.channel` на стенде: сборка, транспорт в памяти, долгая задача в потоке теста."""

    def __init__(self, tmp_path: str | Path, scene: Scene | None = None, *, clock: FakeClock | None = None) -> None:
        self.clock = clock or (scene.clock if scene is not None else FakeClock())
        self.scene = scene or Scene(self.clock)
        self.net = Net(self.clock)
        self.runner: Runner | None = None
        self.srv: Srv | None = None
        self.tmp_path = Path(tmp_path)
        self.tmp_path.mkdir(parents=True, exist_ok=True)
        self._st: Stand | None = None

    # ── сборка ───────────────────────────────────────────────────────────────
    def build(self) -> Stand:
        from awgbot.agent.gw.channel import build as channel_build
        parts: Bind[Any] = bound(tuple(self.scene.parts), "gw.channel.parts")
        foreign: Bind[Any] = Bind("gw.channel.foreign")
        if self.scene.foreign is not None:
            foreign.put(self.scene.foreign)
        self._st = stand(channel_build.build, NAME, self.tmp_path, role="gateway", clock=self.clock,
                         host=self.scene.host, updates=self.scene.updates, parts=parts, foreign=foreign,
                         monotonic=self.clock.monotonic, transport=self.net)
        return self._st

    @property
    def st(self) -> Stand:
        return self._st if self._st is not None else self.build()

    @property
    def api(self) -> Any:
        return self.st.api

    def task(self) -> Any:
        found = [t for t in self.st.built.tasks if t.name == TASK]
        assert found, f"долгой задачи {TASK} нет (есть {[t.name for t in self.st.built.tasks]})"
        return found[0]

    # ── жизнь сессии ─────────────────────────────────────────────────────────
    def run(self) -> "Ch":
        """Запустить долгую задачу сессии (как ядро на старте)."""
        if self.runner is None:
            self.runner = Runner(self.task())
        return self

    def accept(self, **srv: Any) -> Srv:
        """Следующее соединение шлюза — подставной сервер над ним (ещё ничего не прочитано)."""
        self.run()
        peer = self.net.accept()
        self.srv = Srv(peer, PRIV, self.clock, **srv)
        return self.srv

    def open(self, srv: dict[str, Any] | None = None, **role: Any) -> Srv:
        """Обычная сессия: соединение, `hello` шлюза, `role` сервера; ждём, пока шлюз разобрал `role`."""
        s = self.accept(**(srv or {}))
        s.hello()
        s.role(**role)
        assert wait(lambda: self.api.state().online), "шлюз не открыл сессию после role"
        return s

    def advance(self, seconds: float) -> None:
        """Сдвинуть подставные часы (и монотонные) и разбудить ждущих транспорта."""
        self.clock.shift(seconds=seconds)
        self.net.tick()

    def redial(self, step: float = SESSION_PAUSES_S[-1] * 1.31, tries: int = 4) -> None:
        """Сессии нет — дождаться следующего набора адреса: часы вперёд на `step`, пока шлюз не наберёт (пауза
        отсчитывается с момента, когда шлюз заметил обрыв, а его поток мог заметить его и после сдвига — поэтому
        шагами, до `tries` раз). Больше паузы не проверяет: это — `test_session` о ступенях."""
        n = self.net.count()
        for _ in range(tries):
            self.advance(step)
            if self.net.wait_dials(n + 1, 1.0):
                return
        raise AssertionError(f"шлюз не переподключился ({self.net.dials})")

    def reopen(self, srv: dict[str, Any] | None = None, **role: Any) -> Srv:
        """Сервер закрыл прежнюю сессию — шлюз заметил — новая обычная сессия."""
        if self.srv is not None:
            self.srv.peer.close()
        assert wait(lambda: not self.api.state().online), "шлюз не заметил обрыва"
        self.redial()
        return self.open(srv, **role)

    def mark(self) -> list[Any]:
        """Слова шлюза, ушедшие до этого момента: метка `MARK` и всё до неё."""
        assert self.api.send(MARK, {}) is True, "метка не ушла: сессии нет"
        assert self.srv is not None
        return self.srv.drain(MARK)

    def close(self) -> None:
        if self.runner is not None:
            self.runner.halt(2.0)
        for link in self.net.links:
            link.peer.close()


def snap(**fields: Any) -> snapshot.Snapshot:
    """Снимок шлюза типом договора: поля `snapshot.FIELDS` (по умолчанию — версия, выход наружу, адрес в сети)."""
    body: dict[str, Any] = {"agent_version": "5.0.0", "awg_generation": 2, "egress_ok": True,
                            "lan_addr": "192.168.50.2", "boot_id": "b0"}
    body.update(fields)
    return snapshot.of(snapshot.sanitize(body))


def offline_state() -> State:
    return State(online=False, since=None, joining=False, need=None, need_here=False)


__all__ = ["CONF", "Ch", "FACT_S", "GW_ADDR", "LINK_ADDR", "MARK", "NAME", "PRIV", "Peer", "SERVER_ADDR", "Scene",
           "Srv", "TASK", "WAIT_S", "WATCH", "offline_state", "snap", "wait"]

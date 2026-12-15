"""Как тесты поднимают модуль `gw.channel` — все догадки о том, чего договор не называет, в одном месте.

Что из договора (`gw/channel/{api,model}.py`): двенадцать операций; порты `Part` (части со словами, перечень сборки в
порядке слоёв); долгая задача
`gw.channel.session` (цикл подключения с паузами `SESSION_PAUSES_S` и сдвигом ±40 %); такт `gw.channel.watch`
(`OnStart`, `wake=("gw.host",)`: стенд исполняет его сам — `st.tick`, планировщик стенда старта не знает); нужды — `gw.host.env()` (порт канала), `gw.host.link_conf()` (ключ подписи из
закрытого ключа линка и свой адрес линка из `Address` → адрес сервера `wire.gwchan.link.link_hosts`), `gw.host.link()`
(свой адрес линка, когда в конфиге его нет; линк жив), `gw.host.conf_seen()` (есть ли конфиг линка — штамп
`contract` и отпечаток `link_print` последнего обхода; порт канала того же обхода — `Scene.walk_port`, по умолчанию
тот же, что в юните), `updates.alive(reason="channel")`; хранилище
`st_gw_channel` (`server`, `queue`, `retry`, `relay`); событие одно — `evt_gateway_copy_relay` (исход передачи
копии), его доводит такт `gw.channel.relay` (`OnStart` и побудка приёмом): стенд запускает такт сам (`Ch.relay_tick`)
в своём потоке — такт ждёт исхода синхронно.

Сборка — по докстроке `gw/channel/build.py`:
1. `build(base, *, host: gw.host.api.Api, updates: updates.api.Api, parts: Bind[tuple[Part, ...]],
   transport, monotonic, wait, jitter) -> Built[Api]`; перечень частей берётся при вызове (не при сборке).
2. Шов сети — `transport.connect(addr, port, timeout_s) -> Conn` (`_pipe.py`: `readline(limit, timeout_s)`,
   `write(data, timeout_s)`, `close()`); соединения нет — `OSError`. Срок чтения строки транспорт считает своими
   часами; тестовый — по `monotonic` сборки.
3. Паузы переподключения и ожидание ответа на переданную копию (`RELAY_WAIT_S`) идут через шов `wait(event,
   timeout_s)`: стенд (`Waiter`) записывает запрошенные сроки и отсчитывает их подставными монотонными часами —
   пауза кончается сдвигом часов (`Ch.advance`), побудка — событием тела; настоящее время — не мера. Сдвиг паузы —
   шов `jitter(lo, hi)` (`Jitter`: записывает границы, отвечает заданным множителем, по умолчанию 1). «Конфига
   линка нет с» — по `monotonic`.
4. Адрес сервера — `link_hosts` от `Address` конфига `gw.host.link_conf()` (в конфиге адреса нет — от
   `gw.host.link().addr`, «адрес/30» линка), порт — `Part.port()` первой части, назвавшей его, иначе
   `gw.host.env().channel_port`, иначе `wire.gwchan.link.DEFAULT_PORT`.
5. Ключ подписи — `envelope.channel_key` от строки `PrivateKey` конфига `gw.host.link_conf()`.
6. Отправка по порядку: слова, ушедшие через `send`, `queue`, `snapshot_put`, приходят серверу в порядке вызовов;
   поэтому «больше ничего не ушло» тест проверяет словом-меткой (`api.send("installed", {})` — у вида пустое тело).
7. Конфиг линка «пропал» — `gw.host.link_conf()` отвечает `None`, обход — пустыми штампом и отпечатком (и линк не
   поднят); такт `gw.channel.watch`
   замечает это на своём запуске; гасит клиента первый запуск такта позже `LINK_GONE_S` от первого «нет»; конфиг
   вернулся — такт поднимает клиента снова.

Подставные соседи — по протоколам договора (`fake`): незаданный вызов — `Unprogrammed`, провал теста. Части
(`Part`) пишут общий журнал `Scene.journal`: `("opened", имя, Server)`, `("word", имя, вид, тело)`,
`("closed", имя)`.
"""
from __future__ import annotations

import base64
import threading
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from awgbot.agent.gw.channel import needs as channel_needs
from awgbot.agent.gw.channel.model import SESSION_PAUSES_S, Server, State
from awgbot.agent.gw.host import api as gw_host_api
from awgbot.agent.gw.host.model import ConfSeen, Env, Link, LinkPeer, Plumbing
from awgbot.agent.kernel.wiring import Bind
from awgbot.agent.updates import api as updates_api
from awgbot.agent.wire.gwchan import link as wlink
from awgbot.agent.wire.gwchan import prints, snapshot
from awgbot.agent.wire.gwchan.doc import LinkConf
from tests5.kit import FakeClock, Stand, bound, fake, stand

from ._pipe import FACT_S, STEP_S, WAIT_S, Net, Peer, Runner, wait
from ._srv import Srv

NAME = "gw.channel"
TASK = "gw.channel.session"
WATCH = "gw.channel.watch"
RELAY = "gw.channel.relay"
UNIT = object()                                      # `Scene.walk_port`: выжимка обхода следует за юнитом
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
        self.up: bool | None = None                  # `Link.up`; None — по конфигу (конфига нет — линк не поднят)
        self.addr: str | None = LINK_ADDR            # `Link.addr`
        self.host = fake(gw_host_api.Api, "gw.host.Api")
        self.host.answer_with("env", self._env)
        self.conf_read = True                        # обход прочитал конфиг линка (`Plumbing.contract`/`link_print`)
        self.host.answer_with("link_conf", lambda: None if self.conf is None else LinkConf(conf=self.conf))
        self.host.answer_with("link", self._link)
        self.link_peer: LinkPeer | None = None
        self.host.answer_with("link_peer", lambda: self.link_peer)
        self.host.answer_with("plumbing", self._plumbing)
        self.walk_port: Any = UNIT                   # порт канала в выжимке обхода; `UNIT` — тот же, что в юните
        self.port_read = True                        # выжимка знает строки юнита (`ConfSeen.port_read`)
        self.host.answer_with("conf_seen", self._conf_seen)
        self.updates = fake(updates_api.Api, "updates.Api")
        self.updates.answer("alive", True)
        self.parts: list[Any] = []

    def _env(self) -> Env:
        return Env(client_subnet="10.8.0.0/24", link_if="awg-link", admin_ips=("10.8.0.2",), lan_mode=False,
                   lan_subnets=(), peer_lan_nets=(), resolver=None, channel_port=self.port)

    def _link(self) -> Link:
        up = self.conf is not None if self.up is None else self.up
        return Link(up=up, alive=up and self.alive, handshake="fresh" if up and self.alive else "absent",
                    rx=0, tx=0, addr=self.addr if up else None, peer=None,
                    month="2026-01", month_rx=0, month_tx=0, at=self.clock.moment(),
                    handshake_at=self.clock.moment() if up else None)

    def _plumbing(self) -> Plumbing:
        if not self.conf_read:
            contract, print_ = None, None
        elif self.conf is None:
            contract, print_ = "", ""
        else:
            contract, print_ = "1", prints.link_print(self.conf)
        return Plumbing(unit="active", enabled=True, mark="confirmed", lan_addr=None, router=None,
                        installed=True, contract=contract, link_print=print_)

    def _conf_seen(self) -> ConfSeen:
        p = self._plumbing()
        port = self.port if self.walk_port is UNIT else self.walk_port
        return ConfSeen(contract=p.contract, link_print=p.link_print, channel_port=port if self.port_read else None,
                        port_read=self.port_read)

    def log(self, *entry: Any) -> None:
        with self.lock:
            self.journal.append(entry)

    def entries(self, what: str | None = None) -> list[tuple[Any, ...]]:
        with self.lock:
            return [e for e in self.journal if what is None or e[0] == what]

    # ── части ────────────────────────────────────────────────────────────────
    def part(self, name: str, words: Iterable[str] = (), *,
             hello: Mapping[str, Any] | None = None, port: int | None = None,
             on_word: Callable[[str, Mapping[str, Any]], None] | None = None,
             on_open: Callable[[Server], None] | None = None) -> Any:
        """Часть по протоколу `Part`: разбирает `words` (каждое — в журнал, затем `on_word`), `hello` — поля приветствия, `port` — порт своей сессии."""
        p = fake(channel_needs.Part, f"Part/{name}")
        p.answer("name", name)
        p.answer_with("hello", lambda: dict(hello or {}))
        handlers = {k: self._handler(name, k, on_word) for k in words}
        p.answer_with("words", lambda: dict(handlers))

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


    def words(self, name: str | None = None) -> list[tuple[str, dict[str, Any]]]:
        """Принятые частями слова по порядку: (вид, тело)."""
        return [(e[2], e[3]) for e in self.entries("word") if name is None or e[1] == name]


class Waiter:
    """Шов ожидания тела (`build(wait=…)`): событие поставлено — `True`; срок вышел по подставным монотонным часам —
    `False`. Запрошенные сроки — `asked` по порядку; сколько потоков тела стоит в ожидании — `waiting`."""

    POLL_S = 0.005                                   # событие тела проверяется шагом: оно не будит условие стенда

    def __init__(self, clock: FakeClock) -> None:
        self.clock = clock
        self.cv = threading.Condition()
        self.asked: list[float] = []
        self.waiting = 0

    def __call__(self, event: threading.Event, timeout_s: float) -> bool:
        with self.cv:
            self.asked.append(float(timeout_s))
            deadline = self.clock.monotonic() + timeout_s
            self.waiting += 1
            self.cv.notify_all()
            try:
                while True:
                    if event.is_set():
                        return True
                    if self.clock.monotonic() >= deadline:
                        return False
                    self.cv.wait(self.POLL_S)
            finally:
                self.waiting -= 1
                self.cv.notify_all()

    def tick(self) -> None:
        with self.cv:
            self.cv.notify_all()

    def wait_asked(self, n: int, timeout: float = WAIT_S) -> bool:
        """Тело запросило не меньше `n` ожиданий и стоит в ожидании (с начала теста)."""
        with self.cv:
            return self.cv.wait_for(lambda: len(self.asked) >= n and self.waiting > 0, timeout)

    def count(self) -> int:
        with self.cv:
            return len(self.asked)

    def wait_term(self, term: float, n: int = 1, timeout: float = WAIT_S) -> bool:
        """Тело запросило ожидание сроком `term` не меньше `n` раз и стоит в ожидании."""
        with self.cv:
            return self.cv.wait_for(lambda: self.asked.count(float(term)) >= n and self.waiting > 0, timeout)


class Jitter:
    """Шов сдвига паузы (`build(jitter=…)`): границы каждого вызова — `calls`, ответ — `value` (по умолчанию 1)."""

    def __init__(self) -> None:
        self.calls: list[tuple[float, float]] = []
        self.value: float | Callable[[float, float], float] = 1.0

    def __call__(self, lo: float, hi: float) -> float:
        self.calls.append((lo, hi))
        return self.value(lo, hi) if callable(self.value) else self.value


class Ch:
    """Модуль `gw.channel` на стенде: сборка, транспорт в памяти, долгая задача в потоке теста."""

    def __init__(self, tmp_path: str | Path, scene: Scene | None = None, *, clock: FakeClock | None = None) -> None:
        self.clock = clock or (scene.clock if scene is not None else FakeClock())
        self.scene = scene or Scene(self.clock)
        self.net = Net(self.clock)
        self.waiter = Waiter(self.clock)
        self.jitter = Jitter()
        self.runner: Runner | None = None
        self.srv: Srv | None = None
        self.tmp_path = Path(tmp_path)
        self.tmp_path.mkdir(parents=True, exist_ok=True)
        self._st: Stand | None = None

    # ── сборка ───────────────────────────────────────────────────────────────
    def build(self) -> Stand:
        from awgbot.agent.gw.channel import build as channel_build
        parts: Bind[Any] = bound(tuple(self.scene.parts), "gw.channel.parts")
        self._st = stand(channel_build.build, NAME, self.tmp_path, role="gateway", clock=self.clock,
                         host=self.scene.host, updates=self.scene.updates, parts=parts,
                         monotonic=self.clock.monotonic, transport=self.net, wait=self.waiter,
                         jitter=self.jitter)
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
        """Обычная сессия: соединение, `hello` шлюза, `role` сервера; ждём, пока шлюз разобрал `role` и открытие
        отработало целиком (части сказали своё из `opened`, шлюз стоит в чтении): `online` поднимается раньше —
        слова теста, отправленные сразу по нему, обгоняли бы слова открытия."""
        s = self.accept(**(srv or {}))
        s.hello()
        s.role(**role)
        assert wait(lambda: self.api.state().online), "шлюз не открыл сессию после role"
        assert s.peer.wait_idle(), "шлюз не дошёл до чтения после role"
        return s

    def advance(self, seconds: float) -> None:
        """Сдвинуть подставные часы (и монотонные) и разбудить ждущих транспорта."""
        self.clock.shift(seconds=seconds)
        self.net.tick()
        self.waiter.tick()

    def redial(self, step: float = SESSION_PAUSES_S[-1] * 1.41) -> None:
        """Сессии нет — дождаться следующего набора адреса: шлюз встал в паузу (факт шва ожидания), часы вперёд на
        `step`. Больше паузы не проверяет: это — `test_session` о ступенях."""
        n = self.net.count()
        assert self.waiter.wait_asked(self.waiter.count() or 1), "шлюз не встал в паузу переподключения"
        self.advance(step)
        if not self.net.wait_dials(n + 1):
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

    # ── передача копии: такт исхода и его событие ────────────────────────────
    def relay_tick(self) -> "Ticking":
        """Ход такта `gw.channel.relay` в своём потоке (как ход вне расписания у ядра)."""
        return Ticking(self.st, RELAY)

    def relay_events(self) -> list[tuple[str, dict[str, Any]]]:
        """Исходы передач по порядку: (вариант, поля)."""
        return [(e.variant, dict(e.fields)) for e in self.st.events.of("evt_gateway_copy_relay")]

    def close(self) -> None:
        if self.runner is not None:
            self.runner.halt(2.0)
        for link in self.net.links:
            link.peer.close()


class Ticking:
    """Один ход такта модуля в потоке теста: `done()` — ход кончился, `error` — его исключение."""

    def __init__(self, st: Stand, name: str) -> None:
        self.error: list[BaseException] = []
        self.thread = threading.Thread(target=self._run, args=(st, name), daemon=True)
        self.thread.start()

    def _run(self, st: Stand, name: str) -> None:
        try:
            st.tick(name)
        except BaseException as e:                       # noqa: BLE001 — сбой хода — провал теста
            self.error.append(e)

    def done(self, timeout: float = WAIT_S) -> bool:
        self.thread.join(timeout)
        return not self.thread.is_alive()


def snap(**fields: Any) -> snapshot.Snapshot:
    """Снимок шлюза типом договора: поля `snapshot.FIELDS` (по умолчанию — версия, выход наружу, адрес в сети)."""
    body: dict[str, Any] = {"agent_version": "5.0.0", "awg_generation": 2, "egress_ok": True,
                            "lan_addr": "192.168.50.2", "boot_id": "b0"}
    body.update(fields)
    return snapshot.of(snapshot.sanitize(body))


def offline_state() -> State:
    return State(online=False, since=None, joining=False, need=None, need_here=False)


__all__ = ["CONF", "Ch", "FACT_S", "Jitter", "STEP_S", "Waiter", "GW_ADDR", "LINK_ADDR", "MARK", "NAME", "PRIV", "Peer",
           "RELAY", "SERVER_ADDR", "Scene", "Srv", "TASK", "Ticking", "WAIT_S", "WATCH", "offline_state", "snap", "wait"]

"""Стенд порции «канал конфигурации со шлюзом» (`slots/channel/**`, `jobs.py`) поверх общего стенда области и все
догадки порции — в одном месте.

Соединение со слушателем — общий способ стенда области: транспорт канала в памяти (`tests5/slots/_pipe.py`, шов
`transport` сборки слотов). Настоящий TCP на петле — только тестам самого слушателя и его адресов (`make(tcp=True)`):
сокет на адресе линка процесс агента открывает сам (`core/net/api.py` шапка), подставного сокета
службы хоста у этого слушателя по договору нет.

Что из договора:
- слушатель канала — долгая задача модуля `slots.channel` (`kernel.sched.Task`: `run(stop)` в
  своём потоке от старта до остановки); она в `Built.tasks` сборки слотов;
- слушатель — только на адресах линков, по серверу на адрес; слот узнаётся по паре адресов соединения (адрес
  сервера и адрес шлюза в /30 линка слота, как в 4.2.0) и по ключу, которым сошлась подпись;
  порт — настройка `app.routing.link_channel_port` (`model.CHANNEL_PORT`);
- код отказа на `hello` формы 5.x без нонса или с нонсом не по форме — `nonce` (`model.Fault`).

Догадки (правятся здесь на стыке):
1. Подсети линков стенда — из 127.0.0.0/8: слот `n` — `127.0.0.{4(n-1)}/30` (сервер — `.1`, `.5`, …; шлюз — `.2`,
   `.6`, …); так их видят строка слота (настройка `app.routing.link_cidrs`), `peers.heads` и `link.slot_side`. У
   транспорта в памяти адреса — только имена; у TCP шлюз подключается с адреса шлюзовой стороны своего слота
   (привязка исходящего адреса): на macOS петля — только 127.0.0.1, такие тесты там пропускаются (`need_loop`), на
   Linux (стенд ВМ) идут. Порт канала TCP — свободный порт ядра на момент сборки стенда.
2. Готовность TCP-слушателя — факт «на адресе:порте стоит слушающий сокет»: на Linux — по `/proc/net/tcp`
   (состояние LISTEN), иначе — пробой `bind` с `SO_REUSEADDR`. Пробного соединения нет. Пока слушатель встаёт,
   стенд пробоем не ходит (`Chan._listening`).
3. Живость линка — один пир ядра на интерфейсе линка (`w.live`), «давнее» рукопожатие — час назад.
4. Такты, действующие над хостом, — `acts = "host"` (`HOST_ACTS`): правило ядра (`kernel/sched.py` шапка).
"""
from __future__ import annotations

import errno
import socket
import threading
import time
from datetime import timedelta
from pathlib import Path
from typing import Any, Mapping

import pytest

from tests5.slots import _pipe
from tests5.slots._gw import Gw, again, raw_word
from tests5.slots._make import Slots
from tests5.slots._pipe import WAIT_S, GwConn

TASK = "slots.channel"
FAULT_BAD_NONCE = "nonce"
HOST_ACTS = frozenset({"slots.links", "slots.lanmap", "slots.smb", "slots.rekey_commit", "slots.terms"})
STALE = timedelta(hours=1)          # «давнее» рукопожатие линка
Listener = _pipe.Runner
until = _pipe.wait
SESSION_THREAD = "slots-channel"    # поток сессии слушателя (channel/server.py, `_spawn(self._serve, …)`)


def sessions_done(timeout: float = WAIT_S) -> bool:
    """Потоки сессий слушателя отработали целиком. `channel_alive` гаснет первым шагом закрытия, а запись «последний
    раз на связи» (по часам стенда) и память частей — следом в том же потоке: тест, что двигает часы или читает
    память частей после закрытия, ждёт конца потока, а не только `channel_alive`."""
    return bool(until(lambda: not [t for t in threading.enumerate() if t.name == SESSION_THREAD and t.is_alive()],
                      timeout))


# ── адреса и порты петли ─────────────────────────────────────────────────────

def loop_cidr(n: int) -> str:
    """Подсеть линка слота `n` на петле: сервер — первый адрес хоста, шлюз — второй."""
    return f"127.0.0.{4 * (n - 1)}/30"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def loop_ok(addr: str) -> bool:
    """Можно ли на этой машине открыть сокет на адресе `addr`."""
    try:
        with socket.socket() as s:
            s.bind((addr, 0))
    except OSError:
        return False
    return True


def need_loop(*addrs: str) -> None:
    """Тест с несколькими адресами петли: на машине, где их нет (macOS), — пропуск с причиной."""
    missing = [a for a in addrs if not loop_ok(a)]
    if missing:
        pytest.skip(f"на этой машине нет адресов петли {missing} (нужна Linux-ВМ стенда)")


def _proc_listening(addr: str, port: int) -> bool | None:
    path = Path("/proc/net/tcp")
    if not path.exists():
        return None
    want = f"{socket.inet_aton(addr)[::-1].hex().upper()}:{port:04X}"
    for row in path.read_text().splitlines()[1:]:
        cols = row.split()
        if len(cols) > 3 and cols[1] == want and cols[3] == "0A":
            return True
    return False


def listening(addr: str, port: int) -> bool:
    """На `addr:port` стоит слушающий TCP-сокет (догадка 2)."""
    seen = _proc_listening(addr, port)
    if seen is not None:
        return seen
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((addr, port))
        except OSError as e:
            return e.errno == errno.EADDRINUSE
    return False


def listen_addrs(port: int) -> set[str] | None:
    """Адреса, на которых слушает порт (только Linux: `/proc/net/tcp`; иначе `None`)."""
    path = Path("/proc/net/tcp")
    if not path.exists():
        return None
    out: set[str] = set()
    for row in path.read_text().splitlines()[1:]:
        cols = row.split()
        if len(cols) <= 3 or cols[3] != "0A":
            continue
        hexaddr, hexport = cols[1].split(":")
        if int(hexport, 16) == port:
            out.add(socket.inet_ntoa(bytes.fromhex(hexaddr)[::-1]))
    return out


# ── TCP-соединение подставного шлюза ─────────────────────────────────────────

class TcpEnd:
    """Байты TCP-соединения шлюза (тот же вид, что `_pipe.End`, кроме `read`); `source` — исходящий адрес."""

    def __init__(self, addr: str, port: int, source: str | None = None) -> None:
        self.sock = socket.create_connection((addr, port), timeout=WAIT_S,
                                             source_address=None if source is None else (source, 0))
        self.buf = b""
        self.sent = 0
        self.received = 0

    def send(self, line: bytes) -> bool:
        try:
            self.sock.sendall(line)
        except OSError:
            return False
        self.sent += len(line)
        return True

    def line(self, timeout: float = WAIT_S) -> bytes:
        """Следующая строка сервера; `b""` — сервер закрыл соединение; не пришла за срок — `AssertionError`."""
        end = time.monotonic() + timeout
        while b"\n" not in self.buf:
            left = end - time.monotonic()
            if left <= 0:
                raise AssertionError("сервер не ответил за срок и не закрыл соединение")
            self.sock.settimeout(left)
            try:
                chunk = self.sock.recv(65536)
            except socket.timeout:
                continue
            except OSError:
                chunk = b""
            if not chunk:
                rest, self.buf = self.buf, b""
                self.received += len(rest)
                return rest
            self.buf += chunk
        head, _, self.buf = self.buf.partition(b"\n")
        self.received += len(head) + 1
        return head + b"\n"

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


class Conn(GwConn):
    """TCP-соединение подставного шлюза со словами провода (тот же вид, что `_pipe.GwConn`)."""

    def __init__(self, gw: Gw, addr: str, port: int, *, source: str | None = None) -> None:
        super().__init__(gw, TcpEnd(addr, port, source))


# ── стенд ────────────────────────────────────────────────────────────────────

class Chan(Slots):
    """Общий стенд слотов с линками на петле; `tcp=True` — слушатель на настоящих TCP-сокетах (тесты слушателя и
    адресов), иначе — транспорт в памяти. `cidrs` — подсеть линка слота сверх правила `loop_cidr`
    (`{2: "192.0.2.0/30"}` — адреса нет на машине)."""

    def __init__(self, tmp_path: str | Path, *, settings: dict[str, object] | None = None,
                 cidrs: Mapping[int, str] | None = None, tcp: bool = False) -> None:
        self.tcp = tcp
        self.cidrs = dict(cidrs or {})
        base: dict[str, object] = {"app.routing.link_cidrs": [self.cidr(n) for n in range(1, 16)]}
        if tcp:
            base["app.routing.link_channel_port"] = free_port()
        Path(tmp_path).mkdir(parents=True, exist_ok=True)
        super().__init__(tmp_path, settings={**base, **(settings or {})})
        if not tcp:
            for n, cidr in self.cidrs.items():          # адрес, которого нет на машине, — не поднят и в памяти
                if not loop_ok(cidr.split("/")[0]):
                    self.pipe.down(self.srv_side_of(cidr))

    @staticmethod
    def srv_side_of(cidr: str) -> str:
        from tests5.slots._gw import sides
        return sides(cidr)[0]

    def cidr(self, n: int) -> str:
        return self.cidrs.get(n, loop_cidr(n))

    def transport(self) -> Any:
        return None if self.tcp else self.pipe

    def server_addr(self, n: int) -> str:
        return self.srv_side(n)

    def gw_addr(self, n: int) -> str:
        return self.gw_side(n)

    def is_listening(self, n: int) -> bool:
        addr = self.server_addr(n)
        return listening(addr, self.port) if self.tcp else self.pipe.listening(addr, self.port)

    def _listening(self, addr: str, run: _pipe.Runner) -> bool:
        if not self.tcp:
            return super()._listening(addr, run)
        # Пробой `bind` (не Linux) сам держит адрес:порт, пока открыт его сокет: попади в это окно `bind` слушателя,
        # тот получит `EADDRINUSE` и до следующей сверки состава не встанет. Поэтому сначала — что слушатель назвал
        # адрес своим (его сокет к этому времени уже слушает), и только потом — сам сокет.
        key, chan = (addr, self.port), self.built.api._ctx.parts.channel
        return bool(until(lambda: (key in chan.listening() and listening(addr, self.port)) or run.error is not None)) \
            and run.error is None

    def connect(self, n: int, gw: Gw | None = None, *, local: str | None = None, peer: str | None = None,
                addr: str | None = None) -> GwConn:
        """Соединение шлюза `gw` (по умолчанию — шлюза слота) с адреса шлюзовой стороны его слота на адрес сервера
        линка слота `n`; TCP — с привязкой исходящего адреса (нет его на машине — пропуск теста)."""
        if not self.tcp:
            return super().connect(n, gw, local=local or addr, peer=peer)
        gw = gw or self.gws[n]
        source = peer or self.gw_addr(gw.slot)
        need_loop(source)
        conn = Conn(gw, local or addr or self.server_addr(n), self.port, source=source)
        self.__dict__.setdefault("_conns", []).append(conn)
        return conn


def fault(w: Chan, n: int) -> str | None:
    """Код последнего отказа сессии слота (`Channel.fault`), `None` — отказа нет."""
    f = w.slots.channel(n).fault
    return None if f is None else f.code


def events(w: Chan, kind: str) -> list[Any]:
    return w.events("slots").of(kind)


def fields(e: Any) -> dict[str, Any]:
    """Поля события, ссылка на слот (запись `{id, name}` вида `slot` каталога) — номером."""
    out = dict(e.fields)
    if isinstance(out.get("slot"), dict):
        out["slot"] = out["slot"]["id"]
    return out


def alive_word(w: Chan, conn: GwConn, gw: Gw) -> bool:
    """Сессия принимает слова: слово семейства `upd` от шлюза дошло до верхнего модуля (`Rider.word`) — признак
    живой сессии одного канала, без чужих частей модуля."""
    from tests5.wire.gwchan import _make as words
    before = len(w.trail.of("rider.upd.word"))
    if not conn.send(gw.word("upd_ack", words.body("upd_ack"))):
        return False
    return bool(until(lambda: len(w.trail.of("rider.upd.word")) > before))


__all__ = ["Chan", "Conn", "FAULT_BAD_NONCE", "HOST_ACTS", "Listener", "STALE", "TASK", "TcpEnd", "WAIT_S",
           "Gw", "again", "alive_word", "events", "fault", "fields", "free_port", "listen_addrs", "listening", "loop_cidr", "loop_ok",
           "need_loop", "raw_word", "SESSION_THREAD", "sessions_done", "until"]

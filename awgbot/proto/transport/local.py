"""local.py — локальный сокет: Unix stream, одна строка JSON на сообщение.

Сервер принимает соединения и по правам подключившегося (со слов ядра)
выдаёт класс клиента; без класса соединение закрывается. Клиент здесь —
асинхронный `connect_unix` (симметричное соединение — бот и каналы);
синхронный — в `sync.py`.
"""
from __future__ import annotations

import asyncio
import errno
import logging
import os
import socket
import stat
import time
from typing import Awaitable, Callable, Final, Mapping, Sequence

from awgbot.common import log as reqlog
from awgbot.common import timeouts
from awgbot.proto import hello
from awgbot.proto.dispatch import Dispatcher, Session
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.frame import MAX_FDS, MAX_LINE, Request
from awgbot.proto.transport.peer import Peer
from awgbot.proto.transport.fds import Cred, close_all, peer_cred
from awgbot.proto.workers import Workers

log = logging.getLogger("awgbot.proto")

# Сокет агента — одно место для агента, терминала и бота: бот тела агента не импортирует, а путь у всех
# троих должен совпадать (юнит агента ставит его же в `AWG_AGENT_SOCK`, `install/lib/parts.sh`)
AGENT_SOCK: Final = "/run/awg-agent/agent.sock"

_CHUNK: Final = 65536
CLOSE_S: Final = 2.0                    # сколько закрытие сервера ждёт начатые исполнения
# ошибки приёма соединения, после которых слушать надо дальше: дескрипторы кончились, память, обрыв до приёма
_ACCEPT_RETRY: Final = frozenset({errno.EMFILE, errno.ENFILE, errno.ENOBUFS, errno.ENOMEM,
                                  errno.ECONNABORTED, errno.EINTR, errno.EAGAIN})


class SockLink:
    """Строки и дескрипторы поверх неблокирующего Unix-сокета."""

    def __init__(self, sock: socket.socket) -> None:
        sock.setblocking(False)
        self._sock: Final = sock
        self._loop: Final = asyncio.get_running_loop()
        self._buf = bytearray()
        self._fds: list[int] = []
        self._wlock: Final = asyncio.Lock()
        self._waiters: set[asyncio.Future[None]] = set()
        self._stalled: float | None = None                       # с какого момента лежит неполная строка или дескрипторы без неё
        self._closed = False

    async def _ready(self, write: bool) -> None:
        waiter: asyncio.Future[None] = self._loop.create_future()
        self._waiters.add(waiter)
        fd = self._sock.fileno()
        add, remove = ((self._loop.add_writer, self._loop.remove_writer) if write
                       else (self._loop.add_reader, self._loop.remove_reader))

        def wake() -> None:
            if not waiter.done():
                waiter.set_result(None)

        add(fd, wake)
        try:
            await waiter
        finally:
            self._waiters.discard(waiter)
            if not self._closed:
                remove(fd)

    async def read(self) -> bytes | None:
        while True:
            if self._closed:
                return None                                      # после закрытия буфер не отдаётся
            cut = self._buf.find(b"\n")
            if cut >= 0:
                line = bytes(self._buf[:cut])
                del self._buf[:cut + 1]
                self._stalled = None
                return line
            if len(self._buf) > MAX_LINE:
                raise ApiError("limit", {"why": "line", "max": MAX_LINE})
            try:
                data, fds, _flags, _addr = socket.recv_fds(self._sock, _CHUNK, MAX_FDS)
            except (BlockingIOError, InterruptedError):
                if not self._buf and not self._fds:
                    self._stalled = None
                    await self._ready(write=False)
                    continue
                # строка начата (или пришли дескрипторы), а конца нет: ждём не дольше срока записи —
                # иначе сосед держит у исполнителя байты и дескрипторы сколько захочет
                now = self._loop.time()
                if self._stalled is None:
                    self._stalled = now
                left = self._stalled + timeouts.LOCAL_WRITE - now
                try:
                    async with asyncio.timeout(max(left, 0.0)):
                        await self._ready(write=False)
                except TimeoutError:
                    raise ApiError("timeout", {"why": "line"}) from None
                continue
            self._fds.extend(fds)
            if len(self._fds) > 2 * MAX_FDS:                     # дескрипторы шлют, а сообщения их не заявляют
                raise ApiError("limit", {"why": "fds", "max": MAX_FDS})
            if not data:
                return None
            self._buf += data

    def take_fds(self, n: int) -> list[int]:
        if n > len(self._fds):
            raise ApiError("frame", {"why": "fds_short"})
        taken, self._fds = self._fds[:n], self._fds[n:]
        return taken

    def pending_fds(self) -> int:
        return len(self._fds)

    def drop_fds(self) -> None:
        close_all(self._fds)
        self._fds = []

    def idle(self) -> bool:
        return not self._buf

    async def write(self, line: bytes, fds: Sequence[int] = ()) -> None:
        """Строка целиком или ничего. Срок — `LOCAL_WRITE`: сосед не читает —
        канал закрыт. Отмена или ошибка после первого отправленного байта
        оставила бы в потоке полстроки, поэтому такой канал тоже закрывается."""
        async with self._wlock:
            view = memoryview(line)
            sent = 0
            with_fds = bool(fds)
            try:
                async with asyncio.timeout(timeouts.LOCAL_WRITE):
                    while sent < len(line):
                        if self._closed:
                            raise OSError("сокет закрыт")
                        try:
                            if with_fds:                         # дескрипторы едут с первым байтом строки
                                n = socket.send_fds(self._sock, [view[sent:]], list(fds))
                                with_fds = False
                            else:
                                n = self._sock.send(view[sent:])
                        except (BlockingIOError, InterruptedError):
                            await self._ready(write=True)
                            continue
                        sent += n
            except TimeoutError:
                self.close()
                raise OSError("сосед не читает: запись не уложилась в срок") from None
            except BaseException:
                if 0 < sent < len(line):
                    self.close()                                 # в потоке осталась оборванная строка
                raise

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self.drop_fds()
        try:
            fd = self._sock.fileno()
            if fd >= 0:
                self._loop.remove_reader(fd)
                self._loop.remove_writer(fd)
        except (OSError, RuntimeError):
            pass
        self._sock.close()
        for waiter in list(self._waiters):                       # чтение и запись, ждавшие сокет, видят закрытие
            if not waiter.done():
                waiter.set_result(None)


Classify = Callable[[Cred], str | None]


class UnixServer:
    """Слушатель локального сокета: соединение — класс клиента — `Peer`."""

    def __init__(self, path: str, dispatcher: Dispatcher, *, part: str, classify: Classify,
                 shares: Mapping[str, int], mode: int = 0o660, group: int | None = None,
                 max_peers: Mapping[str, int] | None = None,
                 on_peer: Callable[[Peer], Awaitable[None]] | None = None,
                 on_gone: Callable[[Peer], None] | None = None) -> None:
        """`shares` — доля потоков исполнителя на класс клиента (`{"bot": 8, "cli": 2}`),
        по записи на каждый класс диспетчера. `group` — группа файла сокета и его каталога
        (сокет core — `root:<группа агента> 0660`): без группы на каталоге клиент группы до
        файла не дойдёт, а каталог юнит заводит с группой процесса. `max_peers` — сколько соединений
        одновременно держит класс (нет записи — 8). `on_peer` — клиент представился
        (привет принят): с этого момента можно звать его операции. `on_gone` — соединение
        представившегося клиента закрыто (зовётся один раз, когда его уже нет в `peers`):
        то, что `on_peer` поставил на это соединение, снимается здесь. Извещения сервер
        принимает только как вызовы своих операций."""
        if dispatcher.greeter is None:
            raise TypeError("серверу сокета нужен привет: без него версии частей не сверяются")
        if set(shares) != set(dispatcher.classes):
            raise TypeError(f"доли потоков {sorted(shares)} — не по классам исполнителя {sorted(dispatcher.classes)}")
        if not set(max_peers or {}) <= set(dispatcher.classes):
            raise TypeError(f"потолки соединений {sorted(set(max_peers or {}) - set(dispatcher.classes))} — "
                            f"не классы исполнителя")
        self._path: Final = path
        self._dispatcher: Final = dispatcher
        self._part: Final = part
        self._classify: Final = classify
        self._workers: Final = Workers(shares, name=f"awgbot-{part}")
        self._mode: Final = mode
        self._group: Final = group
        self._max_peers: Final = dict(max_peers or {})
        self._on_peer: Final = on_peer
        self._on_gone: Final = on_gone
        self._sock: socket.socket | None = None
        self._inode: tuple[int, int] | None = None
        self._accept: asyncio.Task[None] | None = None
        self._peers: dict[Peer, asyncio.Task[None]] = {}
        self._sparse: Final = reqlog.Sparse(log)                 # один на сервер: и приём, и все соединения
        self._closing = False
        self._close_by: float | None = None              # закрытие идёт: до какого момента ждать исполнения

    async def start(self) -> None:
        folder = os.path.dirname(os.path.abspath(self._path))
        st = os.lstat(folder)
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.geteuid() or st.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
            raise OSError(f"каталог сокета {folder} должен принадлежать процессу и не быть доступным "
                          f"на запись группе и остальным")
        # Группа каталога — та же, что у файла сокета, одним правилом у всех слушателей: режим каталога
        # (у юнита — 0750) пропускает её к сокету, а права самого файла решают остальное
        if self._group is not None and st.st_gid != self._group:
            os.chown(folder, -1, self._group)
        try:
            if stat.S_ISSOCK(os.lstat(self._path).st_mode):
                probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                probe.settimeout(timeouts.LOCAL_CONNECT)
                try:
                    probe.connect(self._path)
                except (ConnectionRefusedError, FileNotFoundError):
                    pass                                         # сокет прежнего процесса: никто не слушает
                except OSError as e:                             # не ответил в срок — жив, но занят
                    raise OSError(f"сокет {self._path} занят: {e}") from None
                else:
                    raise OSError(f"сокет {self._path} занят живым процессом")
                finally:
                    probe.close()
            else:
                raise OSError(f"на пути сокета {self._path} стоит не сокет")
        except FileNotFoundError:
            pass
        # Сокет встаёт под временным именем в своём подкаталоге, закрытом для всех, кроме процесса,
        # получает группу и права явно и только потом — одним переименованием — своё имя: подключиться
        # к нему с не теми правами нельзя ни в какой момент, при любых правах самого каталога сокета
        # (у службы хоста он открыт группе на чтение). umask процесса не трогается: он общий у всех
        # потоков, а слушатель агента поднимается, когда они уже идут.
        stage = os.path.join(folder, f".new.{os.getpid()}")
        staged = os.path.join(stage, "s")
        with _quiet():
            os.unlink(staged)                                    # остаток прежнего процесса с тем же номером
        with _quiet():
            os.rmdir(stage)
        os.mkdir(stage, 0o700)
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            os.chmod(stage, 0o700)                               # umask только снимает биты: права — явно
            sock.bind(staged)
            if self._group is not None:
                os.chown(staged, -1, self._group)
            os.chmod(staged, self._mode)
            os.rename(staged, self._path)
        except BaseException:
            sock.close()
            with _quiet():
                os.unlink(staged)
            raise
        finally:
            with _quiet():
                os.rmdir(stage)
        made = os.lstat(self._path)
        self._inode = (made.st_dev, made.st_ino)
        sock.listen(64)
        sock.setblocking(False)
        self._sock = sock
        self._accept = asyncio.ensure_future(self._accept_loop(sock))

    async def _accept_loop(self, sock: socket.socket) -> None:
        loop = asyncio.get_running_loop()
        pause, said = 0.2, set()
        while not self._closing:
            try:
                conn, _ = await loop.sock_accept(sock)
            except OSError as e:
                if self._closing:
                    return
                if e.errno not in said:                          # одна строка на вид ошибки, а не на каждую попытку
                    said.add(e.errno)
                    level = logging.WARNING if e.errno in _ACCEPT_RETRY else logging.ERROR
                    log.log(level, "локальный сокет %s: соединение не принято: %s", self._path, e)
                await asyncio.sleep(pause)                       # дескрипторы кончились — дать им освободиться
                pause = min(pause * 2, 5.0)
                continue
            pause = 0.2
            said.clear()
            try:
                self._admit(conn)
            except Exception:                                    # noqa: BLE001 — один клиент не роняет приём
                log.exception("локальный сокет %s: сбой приёма соединения", self._path)
                conn.close()

    def _admit(self, conn: socket.socket) -> None:
        cred = peer_cred(conn)
        client = self._classify(cred) if cred is not None else None
        if client is None or client not in self._dispatcher.classes:
            self._say("class", "соединение без класса (%s) — закрыто", cred)
            conn.close()
            return
        same = sum(1 for p in self._peers if p.session.client == client)
        if same >= self._max_peers.get(client, 8):
            self._say(f"peers:{client}", "соединений класса %s больше потолка — закрыто", client)
            conn.close()
            return
        peer = Peer(SockLink(conn), part=self._part, dispatcher=self._dispatcher, workers=self._workers,
                    session=Session(client), on_greeted=self._on_peer, sparse=self._sparse)
        self._peers[peer] = asyncio.ensure_future(self._run(peer))
        asyncio.get_running_loop().call_later(timeouts.LOCAL_HELLO + 1.0, self._greeted_or_out, peer)

    def _say(self, kind: str, text: str, *args: object) -> None:
        """Отказ в приёме — редкой строкой журнала на вид: поток таких соединений журнал не затопит."""
        self._sparse.say(kind, logging.WARNING, "локальный сокет %s: " + text, self._path, *args)

    def _greeted_or_out(self, peer: Peer) -> None:
        if not peer.closed and not peer.session.greeted:
            self._say("silent", "соединение %s не представилось — закрыто", peer.session.client)
            peer.shut()

    async def _run(self, peer: Peer) -> None:
        try:
            await peer.serve()
        finally:
            self._peers.pop(peer, None)
            if self._on_gone is not None and peer.session.greeted:
                try:
                    self._on_gone(peer)
                except Exception:                                # noqa: BLE001 — уборка за одним клиентом не роняет сервер
                    log.exception("локальный сокет %s: сбой обработчика закрытого соединения", self._path)
            # закрытие сервера ждёт исполнения своим сроком: соединение — только его остатком, а не своим
            if self._close_by is None:
                await peer.aclose()
            else:
                await peer.aclose(wait=max(0.0, min(CLOSE_S, self._close_by - time.monotonic())))

    @property
    def peers(self) -> tuple[Peer, ...]:
        return tuple(self._peers)

    async def settle(self, limit: float) -> None:
        """Дождаться, пока запросы, принятые к этому моменту, ответят и ответы лягут в сокеты, — не дольше `limit`
        секунд; соединения и приём остаются. Для остановки, чья работа уже кончилась: от потока до сокета ответ идёт
        ещё несколько шагов цикла, а `close` рвёт соединения сразу."""
        working = [task for peer in self._peers for task in peer.tasks()]
        if working:
            await asyncio.wait(working, timeout=max(0.0, limit))

    async def close(self, limit: float = CLOSE_S) -> None:
        """Снять сокет и соединения; начатые исполнения ждутся не дольше `limit` секунд."""
        self._closing = True
        self._close_by = time.monotonic() + max(0.0, limit)
        if self._accept is not None:
            self._accept.cancel()
            await asyncio.gather(self._accept, return_exceptions=True)
        if self._sock is not None:
            self._sock.close()
        peers, runs = list(self._peers), list(self._peers.values())
        for peer in peers:
            peer.shut()                                          # сначала закрыть всех, потом ждать — одним сроком
        working = [task for peer in peers for task in peer.tasks()]
        if working:
            await asyncio.wait(working, timeout=max(0.0, limit))
        if runs:
            await asyncio.gather(*runs, return_exceptions=True)
        self._workers.close()
        if self._inode is not None:
            with _quiet():
                found = os.lstat(self._path)
                if (found.st_dev, found.st_ino) == self._inode:  # чужой файл на этом пути не трогаем
                    os.unlink(self._path)


class _quiet:
    """Уборка, которой нечего сообщить, если убирать уже нечего."""

    def __enter__(self) -> None:
        return None

    def __exit__(self, kind: object, value: object, trace: object) -> bool:
        return isinstance(value, OSError)


async def connect_unix(path: str, *, part: str, via: str, dispatcher: Dispatcher | None = None,
                       shares: Mapping[str, int] | None = None, peer_class: str | None = None,
                       on_notify: Callable[[Request], Awaitable[None]] | None = None,
                       ) -> tuple[Peer, asyncio.Task[None]]:
    """Асинхронный клиент: соединение и задача его чтения. Привет — за вызывающим
    (`await peer.hello()`). `via` — имя части исполнителя на том конце (`agent`,
    `core`): оно стоит в отказах. `dispatcher` — свои операции, которые вправе
    звать исполнитель; тогда нужны `peer_class` — каким классом он для них
    будет — и `shares` с его долей. `on_notify` — извещения исполнителя
    (события, факты)."""
    workers: Workers | None = None
    session: Session | None = None
    if dispatcher is not None:
        if peer_class is None or shares is None or peer_class not in shares:
            raise TypeError("своим операциям нужны класс соседа и его доля потоков")
        workers, session = Workers(shares, name=f"awgbot-{part}"), Session(peer_class)
        session.greeted = True                                   # привет говорит клиент; исполнитель на том конце известен
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.setblocking(False)
    try:
        await asyncio.to_thread(hello.fingerprint)               # отпечаток поставки — до соединения, не в цикле событий
        await asyncio.wait_for(asyncio.get_running_loop().sock_connect(sock, path), timeouts.LOCAL_CONNECT)
    except BaseException as e:                                   # и при отмене ожидающего — ничего не оставить
        sock.close()
        if workers is not None:
            workers.close()
        if isinstance(e, (OSError, asyncio.TimeoutError)):
            raise RemoteError("unavailable", {"why": "connect", "os": str(e)[:120]}, via=via) from None
        raise
    peer = Peer(SockLink(sock), part=part, via=via, dispatcher=dispatcher, workers=workers, session=session,
                on_notify=on_notify)
    return peer, asyncio.ensure_future(_serve(peer, workers))


async def _serve(peer: Peer, workers: Workers | None) -> None:
    try:
        await peer.serve()
    finally:
        await peer.aclose()
        if workers is not None:
            workers.close()

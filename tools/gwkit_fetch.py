"""
tools/gwkit_fetch.py — загрузка тарбола исходников AmneziaWG по адресу из `install/awg.lock` для
`awg-bot gw-kit`, когда в кэше сервера его нет.

Только IPv4 (`awgbot/common/net4.py`: у сервера v6-маршрута наружу нет, v6-адрес первым стоил бы
секунды на каждом соединении). Сроки — свои, не библиотеки: разрешение имени — не дольше `RESOLVE_S`
(системный резолвер своего срока не даёт), соединение 5 с, каждое чтение 10 с, и, как у установщика
(`curl --speed-time 10 --speed-limit 1024`), отдача медленнее `SPEED_MIN` байт/с за `SPEED_S` — сбой:
сервер, отдающий по байту чуть чаще срока чтения, иначе тянул бы загрузку без конца. Отказ соединения,
срок или ответ 5xx — повтор (всего три попытки). Только https; переадресации (GitHub отдаёт архив тега
с codeload) — не больше пяти и тоже на https. Размер ограничен: тарбол больше предела — не тот файл.
sha256 сверяет вызывающий.
"""
from __future__ import annotations

import http.client
import ssl
import threading
import time
import urllib.parse
from typing import Any, Callable, Final, Mapping, Protocol

from awgbot.common import net4

RESOLVE_S: Final = 5.0
CONNECT_S: Final = 5.0
READ_S: Final = 10.0
SPEED_S: Final = 10.0
SPEED_MIN: Final = 1024
TRIES: Final = 3
PAUSE_S: Final = 1.0
REDIRECTS: Final = 5
SIZE_MAX: Final = 64 * 1024 * 1024
CHUNK: Final = 64 * 1024
_MOVED: Final = frozenset({301, 302, 303, 307, 308})
AGENT: Final = "awg-bot-gw-kit"


class FetchError(Exception):
    """Не скачалось; текст — причина коротко."""


class _Again(FetchError):
    """Сбой, который стоит повторить: соединение, срок, 5xx."""


class Response(Protocol):
    @property
    def status(self) -> int: ...
    def getheader(self, name: str) -> str | None: ...
    def read1(self, amt: int, /) -> bytes: ...


class Conn(Protocol):
    def request(self, method: str, url: str, *, headers: Mapping[str, str]) -> None: ...
    def getresponse(self) -> Response: ...
    def close(self) -> None: ...


Connect = Callable[[str], Conn]
Clock = Callable[[], float]


def _resolve4(host: str, port: int) -> list[Any]:
    """IPv4-адреса хоста; резолвер не ответил за `RESOLVE_S` — `TimeoutError` (поток с ним отвиснет сам:
    он демон, выход процесса его не ждёт)."""
    box: dict[str, Any] = {}
    done = threading.Event()

    def run() -> None:
        try:
            box["out"] = net4.getaddrinfo4(host, port)
        except BaseException as e:                       # noqa: BLE001 — отказ отдаётся спросившему как есть
            box["error"] = e
        finally:
            done.set()

    threading.Thread(target=run, name="gw-kit-resolve", daemon=True).start()
    if not done.wait(RESOLVE_S):
        raise TimeoutError(f"{host}: DNS не ответил за {RESOLVE_S:g} с")
    if "error" in box:
        raise box["error"]
    out: list[Any] = box["out"]
    return out


def _connect(netloc: str) -> Conn:
    """TLS-соединение по первому ответившему IPv4-адресу; имя разрешено с потолком, дальше — `connect4` по
    адресу (резолвер он уже не спрашивает), проверка сертификата — по имени."""
    parts = urllib.parse.urlsplit("//" + netloc)
    host, port = parts.hostname or "", parts.port or 443
    last: OSError = OSError(f"у {host} нет IPv4-адреса")
    for *_rest, sa in _resolve4(host, port):
        try:
            sock = net4.connect4(str(sa[0]), port, timeout=READ_S, connect_timeout=CONNECT_S)
            break
        except OSError as e:
            last = e
    else:
        raise last
    ctx = ssl.create_default_context()
    conn = http.client.HTTPSConnection(host, port, timeout=READ_S, context=ctx)
    try:
        conn.sock = ctx.wrap_socket(sock, server_hostname=host)   # готовый сокет: своего соединения не будет
    except BaseException:
        sock.close()
        raise
    return conn


def _body(resp: Response, clock: Clock) -> bytes:
    got = bytearray()
    since, mark = clock(), 0
    while True:
        chunk = resp.read1(CHUNK)                     # что пришло: `read` ждал бы весь кусок, и сторож скорости с ним
        if not chunk:
            if getattr(resp, "length", None):
                raise _Again("соединение оборвалось посреди файла")
            return bytes(got)
        got += chunk
        if len(got) > SIZE_MAX:
            raise FetchError("файл больше ожидаемого")
        now = clock()
        if now - since >= SPEED_S:
            if len(got) - mark < SPEED_MIN * (now - since):
                raise _Again(f"отдача медленнее {SPEED_MIN} байт/с")
            since, mark = now, len(got)


def _once(url: str, connect: Connect, clock: Clock) -> bytes:
    for _ in range(REDIRECTS + 1):
        parts = urllib.parse.urlsplit(url)
        if parts.scheme != "https" or not parts.hostname:
            raise FetchError(f"адрес не https: {url}")
        path = urllib.parse.urlunsplit(("", "", parts.path or "/", parts.query, ""))
        try:
            conn = connect(parts.netloc)
        except (OSError, http.client.HTTPException) as e:
            raise _Again(f"нет соединения с {parts.hostname}: {e}") from None
        try:
            conn.request("GET", path, headers={"User-Agent": AGENT, "Accept": "*/*"})
            resp = conn.getresponse()
            if resp.status in _MOVED:
                where = resp.getheader("Location")
                if not where:
                    raise FetchError(f"переадресация без адреса ({resp.status})")
                url = urllib.parse.urljoin(url, where)
                continue
            if resp.status >= 500:
                raise _Again(f"ответ {resp.status}")
            if resp.status != 200:
                raise FetchError(f"ответ {resp.status}")
            return _body(resp, clock)
        except (OSError, http.client.HTTPException) as e:
            raise _Again(f"обрыв или срок: {e}") from None
        finally:
            conn.close()
    raise FetchError("слишком много переадресаций")


def fetch(url: str, *, connect: Connect = _connect, sleep: Callable[[float], None] = time.sleep,
          clock: Clock = time.monotonic) -> bytes:
    """Байты по `url`; не скачалось — `FetchError` с причиной последней попытки."""
    last: FetchError = FetchError("не скачалось")
    for attempt in range(TRIES):
        try:
            return _once(url, connect, clock)
        except _Again as e:
            last = e
            if attempt + 1 < TRIES:
                sleep(PAUSE_S)
    raise FetchError(str(last))

"""probe.py — зонды транзита и факты обвязки хоста: служба хоста отвечает фактом, а
выводы (жив ли шлюз, где чинить, работоспособна ли функция) — у вызывающего.

Зонд наружу — TCP-соединение С МЕТКОЙ (SO_MARK): ровно тем путём, которым
ходит трафик пользователей (правило по метке → таблица фичи → линк → шлюз →
его NAT). Метка на сокете требует прав, поэтому зонд — здесь, а не у агента.
Несколько целей разом, первый успех — ответ: один внешний хост — сам по себе
точка отказа. Пинг до шлюза по линку — программа `ping` (ICMP тоже требует
прав), медиана RTT. Факты обвязки — то, что самопроверка транзита прежде
спрашивала у хоста командами: `ip`, сборка резолвера, его юнит, интерфейс
линка, маршрут подсети пользователей.

"""
from __future__ import annotations

import ipaddress
import json
import logging
import re
import socket
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Final, Sequence

from awgbot.common import timeouts
from awgbot.common.deadline import bounded
from awgbot.core.os.host import Host
from awgbot.core.route.model import FACT_LINE, Facts, Probe, ProbeTarget, SubnetRoute
from awgbot.proto.errors import ApiError
from awgbot.proto.types import SHAPES, Addr4, IfName, Net4

log = logging.getLogger("awgbot.core")

READ_S: Final = timeouts.LOCAL_READ - 1.0
PING_GAP_S: Final = 0.3                       # `ping -i`: пауза между запросами
SO_MARK: Final = getattr(socket, "SO_MARK", 36)
_PING_TIME: Final = re.compile(r"time=([\d.]+) ms")


# ── зонд: общие функции ──────────────────────────────────────────────────────

def _first4(host: str, port: int) -> tuple[str, int] | None:
    """Первый IPv4-адрес имени; не разрешилось или имя не по форме кодека — `None`."""
    try:
        infos = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        return None
    if not infos:
        return None
    addr = infos[0][4]
    return str(addr[0]), int(addr[1])


def resolve4(host: str, port: int, timeout: float) -> tuple[str, int] | None:
    """Адрес цели в IPv4: адрес — как есть, имя — разрешением не дольше `timeout`. Резолвер
    системы своего срока не знает (он может ждать недоступный сервер имён минуты), поэтому
    разрешение идёт в своём потоке (`common/deadline.bounded`), а зонд его не ждёт сверх срока: не успело —
    `None`, поток дорабатывает сам и ничего не держит."""
    try:
        ipaddress.IPv4Address(host)
        return host, port
    except ValueError:
        pass
    try:
        return bounded(_first4, host, port, timeout=timeout, name="core-probe-resolve")
    except Exception:                                   # noqa: BLE001 — срок вышел или резолвер сбоил иначе: «не разрешилось»
        return None


def tcp_probe(host: str, port: int, timeout: float, mark: int) -> int | None:
    """TCP-соединение с меткой; удалось — за сколько миллисекунд, нет — None.
    Имя цели разрешается только в IPv4: туннели и маркировка — v4. `timeout` — общий срок
    попытки: разрешение имени и соединение делят его (не больше `PROBE_TIMEOUT_MAX`)."""
    started = time.monotonic()
    addr = resolve4(host, port, timeout)
    if addr is None:
        return None
    left = timeout - (time.monotonic() - started)
    if left <= 0:
        return None
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, SO_MARK, int(mark))
        sock.settimeout(left)
        sock.connect(addr)
        return int((time.monotonic() - started) * 1000)
    except OSError:
        return None
    finally:
        sock.close()


def probe_any(targets: Sequence[tuple[str, int]], timeout: float, mark: int) -> Probe:
    """Одна попытка по всем целям разом: первый успех — ответ, остальные
    соединения дотикают свой срок в фоне (выход из контекста пула ждал бы их)."""
    if not targets:
        return Probe(False, None)
    if len(targets) == 1:
        ms = tcp_probe(targets[0][0], targets[0][1], timeout, mark)
        return Probe(ms is not None, ms)
    pool = ThreadPoolExecutor(max_workers=len(targets))
    try:
        futs = [pool.submit(tcp_probe, h, p, timeout, mark) for h, p in targets]
        for f in as_completed(futs):
            ms = f.result()
            if ms is not None:
                return Probe(True, ms)
        return Probe(False, None)
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


def parse_ping(out: str) -> int | None:
    """Медиана RTT по строкам `time=… ms`; ответов нет — None."""
    vals = sorted(float(m) for m in _PING_TIME.findall(out))
    return int(round(vals[len(vals) // 2])) if vals else None


def ping_argv(addr: str, count: int, timeout: float) -> list[str]:
    return ["ping", "-c", str(int(count)), "-i", str(PING_GAP_S), "-W", str(int(timeout)), addr]


def ping_budget(count: int, timeout: float) -> float:
    """Сколько ждать программу: запросы с паузой и ожидание последнего, с запасом."""
    return int(count * (timeout + 0.5)) + 3


def subnet_route_of(routes: list[Any]) -> SubnetRoute:
    """Маршрут подсети по ответу `ip -j route show <подсеть>`: первый явный
    маршрут (не по умолчанию): куда ведёт (линк, шлюз) и его строка словами."""
    for r in routes:
        if not isinstance(r, dict) or r.get("dst") in (None, "default"):
            continue
        dev = r.get("dev") if isinstance(r.get("dev"), str) and SHAPES[IfName](r.get("dev")) else None
        via = r.get("gateway") if isinstance(r.get("gateway"), str) and SHAPES[Addr4](r.get("gateway")) else None
        text = " ".join(str(x) for x in (r.get("dst"), "via" if via else "", via or "", "dev", dev or "") if x)
        return SubnetRoute(True, IfName(dev) if dev else None, Addr4(via) if via else None, text[:FACT_LINE])
    return SubnetRoute(False, None, None, "")


def dnsmasq_build(out: str) -> tuple[str, bool]:
    """Из `dnsmasq --version`: строка версии и есть ли в сборке `nftset` (без `no-`)."""
    first = out.strip().splitlines()[0][:FACT_LINE] if out.strip() else ""
    opts = " " + " ".join(line.split(":", 1)[1] for line in out.splitlines()
                          if line.startswith("Compile time options:")) + " "
    return first, (" nftset " in opts and " no-nftset " not in opts)


# ── исполнение ────────────────────────────────────────────────────────

class Probes:
    def __init__(self, host: Host, *, resolver_unit: str) -> None:
        self._host: Final = host
        self._unit: Final = resolver_unit

    def probe(self, targets: tuple[ProbeTarget, ...], timeout: int, mark: int) -> Probe:
        return probe_any([(t.host, int(t.port)) for t in targets], float(timeout), mark)

    def ping(self, addr: Addr4, count: int, timeout: int) -> int | None:
        done = self._host.run(ping_argv(str(addr), count, timeout), timeout=ping_budget(count, timeout), ok=range(256))
        return parse_ping(done.out)

    def facts(self, link: IfName | None, subnets: tuple[Net4, ...]) -> Facts:
        ip_ok = self._ok(["ip", "-V"]) or self._ok(["ip", "--version"])
        try:
            done = self._host.run(["dnsmasq", "--version"], timeout=READ_S, ok=range(256))
            dnsmasq, nftset = dnsmasq_build(done.out)
            dnsmasq_present = True
        except ApiError as e:
            if e.name != "unavailable":
                raise
            dnsmasq, nftset, dnsmasq_present = "", False, False
        unit = f"{self._unit}.service"
        unit_ok = unit in self._out(["systemctl", "list-unit-files", unit])
        link_ok = None if link is None else self._ok(["ip", "link", "show", str(link)])
        routes = []
        for net in subnets:
            try:
                got = json.loads(self._out(["ip", "-j", "route", "show", str(net)]) or "[]")
            except ValueError:
                got = []
            routes.append(subnet_route_of(got if isinstance(got, list) else []))
        return Facts(ip_ok, dnsmasq_present, dnsmasq, nftset, unit_ok, link_ok, tuple(routes))

    def _ok(self, argv: list[str]) -> bool:
        """Код 0; программы нет или она отказала — ложь: это факт, а не отказ."""
        try:
            return self._host.run(argv, timeout=READ_S, ok=range(256)).code == 0
        except ApiError:
            return False

    def _out(self, argv: list[str]) -> str:
        """Вывод программы при коде 0; иначе (нет программы, отказ) — пусто."""
        try:
            done = self._host.run(argv, timeout=READ_S, ok=range(256))
        except ApiError:
            return ""
        return done.out if done.code == 0 else ""

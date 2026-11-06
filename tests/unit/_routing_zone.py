"""Сетевое пространство зоны гостевого экземпляра для тестов транзита.

Гость (резерв: бот второй стороны в зоне) таблицу транзита ставит сам —
`nft` и `ip` своими руками через `infra/routing/base._host`. Здесь `_host`
остаётся настоящим (перевод кодов, отсутствия программы и таймаута в
`RoutingError`/`RoutingUnavailable`), а подменён под ним запуск программ:
команды уходят подставному хосту `FakeHost` с ядром таблицы транзита
`RouteKernel` (`tests/corekit.py`) — тем же, что стоит за core в тестах хоста.
"""
from __future__ import annotations

import subprocess
import types

from awgbot.common import config
from awgbot.infra.routing import backend, base
from tests.corekit import NFT_LOAD, ROUTE_LIST, FakeHost, RouteKernel


# `dnsmasq --version` сборки с наборами nftables (так её печатает Debian 13)
DNSMASQ_NFTSET = ("Dnsmasq version 2.90  Copyright (c) 2000-2024 Simon Kelley\n"
                  "Compile time options: IPv6 GNU-getopt DBus no-UBus i18n IDN2 DHCP DHCPv6 no-Lua TFTP "
                  "conntrack ipset nftset auth cryptohash DNSSEC loop-detect inotify dumpfile\n")


class Zone:
    """Ядро зоны и журнал запусков. `missing` — программы, которых в зоне нет
    (запуск — `FileNotFoundError`, как у `subprocess.run`); `slow` — программы,
    которые не уложились в срок. `dnsmasq` — что печатает `dnsmasq --version`
    (резолвер — программа бота, а не core: подставному хосту core её не отдать)."""

    def __init__(self, monkeypatch, *, guest: bool = True):
        self.host = FakeHost()
        self.kernel = RouteKernel(self.host)
        self.missing: set[str] = set()
        self.slow: set[str] = set()
        self.runs: list[tuple[tuple[str, ...], bytes | None]] = []
        self.dnsmasq = DNSMASQ_NFTSET
        monkeypatch.setattr(base, "subprocess", types.SimpleNamespace(
            run=self._run, PIPE=subprocess.PIPE, TimeoutExpired=subprocess.TimeoutExpired))
        if guest:
            monkeypatch.setattr(config, "GUEST", True)
        monkeypatch.setattr(backend, "_zone", backend.InZone())   # процесс гостя только что запущен

    def _run(self, args, input=None, stdout=None, stderr=None, timeout=None):
        args = tuple(args)
        self.runs.append((args, input))
        if args[0] in self.missing:
            raise FileNotFoundError(2, "No such file or directory", args[0])
        if args[0] in self.slow:
            raise subprocess.TimeoutExpired(list(args), timeout)
        if args[0] == "dnsmasq":
            assert args == ("dnsmasq", "--version"), args
            return subprocess.CompletedProcess(list(args), 0, self.dnsmasq.encode(), b"")
        done = self.host.run(args, timeout=timeout or 20, stdin=input, ok=range(256))
        return subprocess.CompletedProcess(list(args), done.code, done.out.encode(), done.err.encode())

    def restart(self):
        """Перезапуск процесса гостя: образа в памяти нет, ядро зоны — как было."""
        backend._zone = backend.InZone()

    def loads(self) -> list[str]:
        """Тексты операций `nft -f -` по порядку (и отвергнутых ядром тоже)."""
        return [stdin.decode("ascii") for args, stdin in self.runs if args == NFT_LOAD]

    def reads(self) -> int:
        """Сколько раз таблица транзита прочитана из ядра."""
        return sum(1 for args, _ in self.runs if args == ROUTE_LIST)

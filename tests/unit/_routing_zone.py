"""Сетевое пространство зоны гостевого экземпляра для тестов транзита.

Гость (резерв: бот второй стороны в зоне) таблицу транзита ставит сам —
`nft` и `ip` своими руками исполнителем зоны (`infra/zonexec.py`). Здесь
исполнитель остаётся настоящим (перечень программ, перевод кодов,
отсутствия программы и таймаута в `RoutingError`/`RoutingUnavailable`), а
подменён под ним запуск программ: команды уходят подставному хосту `FakeHost`
с ядром таблицы транзита `RouteKernel` (`tests/corekit.py`) — тем же, что
стоит за core в тестах хоста. Файлы юнитов, которые видит гость, — во
временном каталоге (`units`): по умолчанию там юниты `HostFacts`.
"""
from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from awgbot.common import config
from awgbot.infra import zonexec
from awgbot.infra.routing import backend, inzone
from tests.corekit import DNSMASQ_NFTSET, NFT_LOAD, ROUTE_LIST, FakeHost, HostFacts, RouteKernel


class Zone:
    """Ядро зоны и журнал запусков. `missing` — программы, которых в зоне нет
    (запуск — `FileNotFoundError`, как у `subprocess.run`); `slow` — программы,
    которые не уложились в срок. `dnsmasq` — что печатает `dnsmasq --version`
    (у гостя резолвер — программа зоны, её запускает сам процесс); пинг
    зоны — `facts` (`HostFacts` того же хоста), юниты — файлами в `units`."""

    def __init__(self, monkeypatch, *, guest: bool = True):
        self.host = FakeHost()
        self.kernel = RouteKernel(self.host)
        self.facts = HostFacts(self.host)
        self.missing: set[str] = set()
        self.slow: set[str] = set()
        self.runs: list[tuple[tuple[str, ...], bytes | None]] = []
        self.dnsmasq = DNSMASQ_NFTSET
        monkeypatch.setattr(zonexec, "_spawn", self._run)
        if guest:
            monkeypatch.setattr(config, "GUEST", True)
        monkeypatch.setattr(backend, "_zone", backend.InZone())   # процесс гостя только что запущен
        self._units = tempfile.TemporaryDirectory()
        self.units = Path(self._units.name)
        for unit in self.facts.units:
            (self.units / unit).write_text("[Unit]\n", encoding="utf-8")
        monkeypatch.setattr(inzone, "UNIT_DIRS", (str(self.units),))

    def _run(self, args, input=None, stdout=None, stderr=None, timeout=None):
        args = tuple(args)
        self.runs.append((args, input))
        if args[0] in self.missing:
            raise FileNotFoundError(2, "No such file or directory", args[0])
        if args[0] in self.slow:
            raise subprocess.TimeoutExpired(list(args), timeout)
        if args[0] == "dnsmasq":
            if args[:2] == ("dnsmasq", "--test"):                   # проверка конфига списков резолвера зоны
                return subprocess.CompletedProcess(list(args), 0, b"", b"")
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

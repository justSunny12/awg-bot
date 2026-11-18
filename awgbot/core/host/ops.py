"""ops.py — исполнение операций модуля host над частями модуля: порт sshd — `sshd.py`; факты,
которые спрашивают программу или каталоги ядра, и уборка сборок модуля ядра — `facts.py`;
замеры и загрузка — `metrics.py`; поколение AWG хоста — `awggen.py`."""
from __future__ import annotations

from typing import Final

from awgbot.core.host.awggen import AwgGenFile
from awgbot.core.host.facts import Facts
from awgbot.core.host.metrics import Meter
from awgbot.core.host.model import (AwgGen, AwgModule, Boot, Gen, Kernels, Metrics, PortHolder, PortPut, PruneHow,
                                    Rivals, Smart, SshdOwner)
from awgbot.core.host.sshd import Sshd
from awgbot.core.job.model import JobId, Started
from awgbot.core.model import Ran
from awgbot.core.os.host import Host
from awgbot.core.os.jobs import Jobs
from awgbot.proto.types import Port


class HostOps:
    def __init__(self, host: Host, jobs: Jobs, *, scripts: str | None, data_dir: str, scale: float = 1.0) -> None:
        """`scripts` — каталог скриптов поставки (с косой чертой): из него уборка сборок модуля
        ядра; `data_dir` — каталог данных агента (его файловая система — в замерах); `scale` —
        множитель сроков процесса (ожидания вне программ)."""
        self._sshd: Final = Sshd(host, jobs, scale=scale)
        self._facts: Final = Facts(host, scripts=scripts)
        self._meter: Final = Meter(host, data_dir=data_dir)
        self._gen: Final = AwgGenFile(host)

    def port_busy(self, port: Port) -> PortHolder | None:
        return self._sshd.port_busy(port)

    def sshd_effective(self) -> tuple[Port, ...]:
        return self._sshd.effective()

    def sshd_listening(self) -> tuple[Port, ...]:
        return self._sshd.listening()

    def sshd_owner(self) -> SshdOwner:
        return self._sshd.owner()

    def omv_firewall_rules(self) -> int:
        return self._sshd.omv_firewall_rules()

    def sshd_port_put(self, port: Port) -> Started:
        return self._sshd.port_put(port)

    def port_put_result(self, job: JobId) -> PortPut:
        return self._sshd.result(job)

    def boot(self) -> Boot:
        return self._meter.boot()

    def metrics(self) -> Metrics:
        return self._meter.metrics()

    def fw_rivals(self) -> Rivals:
        return self._facts.rivals()

    def smart(self, dev: str) -> Smart | None:
        return self._facts.smart(dev)

    def throttled(self) -> int | None:
        return self._facts.throttled()

    def awg_module(self) -> AwgModule:
        return self._facts.awg_module()

    def kernels(self) -> Kernels:
        return self._facts.kernels()

    def awg_prune(self) -> Ran[PruneHow]:
        return self._facts.awg_prune()

    def awg_gen(self) -> AwgGen:
        return self._gen.get()

    def awg_gen_put(self, applied: Gen, target: Gen | None) -> bool:
        return self._gen.put(applied, target)

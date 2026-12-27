"""Как тесты поднимают модуль `sshaccess` — все догадки о том, чего договор не называет, в одном месте.

Что взято из договора: `sshaccess/api.py` — четыре операции, такт `sshaccess.drift` (период `monitor`, будится
коммитом `firewall`), исполнение порта `firewall.Sshd` (`sshaccess/serves.py`, над `host.sshd_listening`);
нужды — `firewall.filter()`, `firewall.enabled()`, `firewall.ssh_port_put(port)`; сторона хоста — операции
`host.port_busy`, `sshd_listening`, `sshd_effective`, `sshd_owner`, `sshd_port_put`, `port_put_result` и
`job.wait` (задание `sshdport`).

Догадки (на стыке правится только этот файл):
- `sshaccess/build.py::build(base, *, host, firewall) -> Built[Api]`; `firewall` — договор `firewall.api.Inbound`
  (половина «вход», её зовёт модуль);
- сторона хоста — `sshaccess._host.core.Core(host_client)`;
- исполнение порта `firewall.Sshd` — `sshaccess/serves.py::Sshd(sshaccess_api)` (конструктор берёт исполнителя
  `Api` модуля, как у прочих `serves.py` области);
- журнал `Scene.journal` — общий порядок вызовов службы хоста и `firewall` (правило «таблица → sshd → откат»).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Literal

from awgbot.agent.firewall import api as firewall_api
from awgbot.agent.firewall.model import Filter
from awgbot.agent.kernel.host import HostRefused
from awgbot.core.host.model import PortHolder, PortPut, SshdOwner
from awgbot.core.job.model import Job, Started
from awgbot.core.model import Ran
from awgbot.proto.errors import HostRefusal
from tests5.kit import FakeClock, FakeHost, Stand, fake, stand

JOB = "0123456789abcdef"


class Scene:
    """sshd хоста и таблица глазами модуля: что слушает sshd, чей конфиг, кто держит порты, чем кончится
    задание смены порта. Отвечает из своего состояния и пишет общий журнал с вызовами `firewall`."""

    def __init__(self, *, table: int = 22, listening: tuple[int, ...] | None = (22,), owner: str = "",
                 filter_on: bool = True) -> None:
        self.host = FakeHost()
        self.table = table
        self.listening = listening              # None — служба хоста отказывает (не узнать)
        self.owner: str | None = owner          # None — `sshd_owner` отказывает
        self.owner_detail = ""
        # порты по конфигу (`sshd -T`): `None` — как слушает sshd; `effective_refused` — служба хоста отказывает
        self.effective: tuple[int, ...] | None = None
        self.effective_refused = False
        self.filter_on = filter_on
        self.busy: dict[int, str | None] = {}   # порт → имя процесса, который его слушает
        self.busy_unknown = False               # `port_busy` отказывает
        self.job_end: tuple[str, str | None] = ("ok", None)   # исход задания `sshdport`: (end, why)
        # `firewall.ssh_port_put` отказывает (таблица не встала): порты, на которых отказ; `kept` — порт таблицы
        # при этом уже названный (настройка за sshd, как у `firewall`), иначе — прежний
        self.put_refused: set[int] = set()
        self.put_kept = False
        self.start_refusal: Literal["failed", "timeout", "busy"] | None = None   # код отказа `host.sshd_port_put` (`timeout` — ответ не пришёл)
        self.wait_unknown = False               # `job.wait` — номер неизвестен (служба хоста перезапущена)
        self.running = False                    # `job.running` называет задание `sshdport`
        self.peek: Callable[[], Any] | None = None   # что видит и делает тест посреди постановки таблицы
        self.peeked: list[Any] = []
        self.journal: list[tuple[str, dict[str, Any]]] = []
        h = self.host
        h.answer_with("host.sshd_listening", self._logged("host.sshd_listening", self._listening))
        h.answer_with("host.sshd_effective", self._logged("host.sshd_effective", self._effective))
        h.answer_with("host.sshd_owner", self._logged("host.sshd_owner", self._owner))
        h.answer_with("host.omv_firewall_rules", self._logged("host.omv_firewall_rules", lambda: 0))
        h.answer_with("host.port_busy", self._logged("host.port_busy", self._busy))
        h.answer_with("host.sshd_port_put", self._logged("host.sshd_port_put", self._start))
        h.answer_with("job.running", self._logged("job.running", self._running))
        h.answer_with("job.wait", self._logged("job.wait", self._wait))
        h.answer_with("host.port_put_result", self._logged("host.port_put_result", self._result))
        self.firewall = fake(firewall_api.Inbound)
        self.firewall.answer_with("filter", self._filter)
        self.firewall.answer_with("enabled", lambda: self.filter_on)
        self.firewall.answer_with("ssh_port_put", self._logged("firewall.ssh_port_put", self._port_put))

    # ── ответы ───────────────────────────────────────────────────────────────
    def _logged(self, op: str, fn: Callable[..., Any]) -> Callable[..., Any]:
        def run(**args: Any) -> Any:
            self.journal.append((op, dict(args)))
            return fn(**args)
        return run

    @staticmethod
    def refusal(op: str, why: str = "exit") -> HostRefused:
        return HostRefused(HostRefusal(op=op, code="failed", why=why, detail="DUMMY"))

    def _listening(self) -> tuple[int, ...]:
        if self.listening is None:
            raise self.refusal("host.sshd_listening", "timeout")
        return tuple(self.listening)

    def _effective(self) -> tuple[int, ...]:
        if self.effective_refused:
            raise self.refusal("host.sshd_effective")
        return self.effective if self.effective is not None else self._listening()

    def _owner(self) -> SshdOwner:
        if self.owner is None:
            raise self.refusal("host.sshd_owner")
        files = ("/etc/ssh/sshd_config",) if self.owner else ()
        return SshdOwner(kind=self.owner, port=None, detail=self.owner_detail, files=files)  # type: ignore[arg-type]

    def _busy(self, port: int) -> PortHolder | None:
        if self.busy_unknown:
            raise self.refusal("host.port_busy")
        if port in self.busy:
            return PortHolder(proc=self.busy[port])
        if self.listening and port in self.listening:
            return PortHolder(proc="sshd")
        return None

    def _filter(self) -> Filter:
        return Filter(enabled=self.filter_on, allow=["192.0.2.10"], ssh_port=self.table, open_tcp=[], open_udp=[])

    def _start(self, port: int) -> Started:
        if self.start_refusal is not None:
            raise HostRefused(HostRefusal(op="host.sshd_port_put", code=self.start_refusal, why="", detail="DUMMY"))
        return Started(job=JOB)

    def _running(self) -> tuple[Job, ...]:
        return (Job(id=JOB, kind="sshdport", ran=None),) if self.running else ()

    def _port_put(self, port: int, settled: bool = False) -> int:
        if self.peek is not None:                 # до постановки: постановка ещё идёт (медлит)
            self.peeked.append(self.peek())
        before = self.table
        if port in self.put_refused:
            if self.put_kept or settled:          # как у `firewall`: при `settled` настройка остаётся названным
                self.table = port
            raise self.refusal("fw.host_put")
        self.table = port
        return before

    def _wait(self, id: str, seconds: int) -> Job:
        if self.wait_unknown:
            raise HostRefused(HostRefusal(op="job.wait", code="invalid", why="unknown", detail="DUMMY"))
        end, why = self.job_end
        ran = Ran(end=end, how="done" if end == "ok" else None, why=why)            # type: ignore[arg-type]
        if end == "ok":
            self.listening = (self.journal_port(),)
        return Job(id=id, kind="sshdport", ran=ran)

    def journal_port(self) -> int:
        puts = [a["port"] for op, a in self.journal if op == "host.sshd_port_put"]
        return int(puts[-1])

    def _result(self, job: str) -> PortPut:
        return PortPut(written=(), path="/etc/ssh/sshd_config", ports=(22,), program=None)

    # ── журнал ───────────────────────────────────────────────────────────────
    def ops(self, prefix: str = "") -> list[str]:
        return [op for op, _ in self.journal if op.startswith(prefix)]

    def settled(self) -> list[tuple[int, bool]]:
        """Постановки порта таблицы: порт и `settled`."""
        return [(int(a["port"]), bool(a.get("settled"))) for op, a in self.journal if op == "firewall.ssh_port_put"]

    def writes(self) -> list[tuple[str, Any]]:
        """Записи по порядку: порт таблицы и задание sshd."""
        return [(op, a.get("port")) for op, a in self.journal if op in ("firewall.ssh_port_put", "host.sshd_port_put")]


def sshaccess_stand(tmp_path: str | Path, scene: Scene | None = None, *, role: str = "server",
                    clock: FakeClock | None = None) -> tuple[Stand, Scene]:
    """Модуль sshaccess своей сборкой над `Scene` (по умолчанию: sshd слушает порт таблицы 22, конфиг — ничей)."""
    from awgbot.agent.sshaccess import build as sshaccess_build
    from awgbot.agent.sshaccess._host import core as sshaccess_host
    scene = scene or Scene()
    Path(tmp_path).mkdir(parents=True, exist_ok=True)
    st = stand(sshaccess_build.build, "sshaccess", tmp_path, role=role, clock=clock,   # type: ignore[arg-type]
               host=sshaccess_host.Core(scene.host), firewall=scene.firewall)
    return st, scene


def sshd_port(st: Stand) -> Any:
    """Исполнение порта `firewall.Sshd` над модулем стенда."""
    from awgbot.agent.sshaccess import serves as sshaccess_serves
    return sshaccess_serves.Sshd(st.api)


__all__ = ["JOB", "Scene", "sshaccess_stand", "sshd_port"]

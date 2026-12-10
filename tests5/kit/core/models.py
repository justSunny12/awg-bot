"""Подставные программы с поведением (обработчики `handler=` правил) и готовые картины хоста.

Обработчик исполняется в процессе подставной программы: `(args, stdin, state) -> (out, err, code)`,
`state` — данные правила (JSON).
"""
from __future__ import annotations

from typing import Any, Sequence

from tests5.kit.core.hostprog import (SSHD_DROPINS, SSHD_MAIN, SSHD_PID, SSHD_SOCKET_DROPIN, WORLD,  # noqa: F401
                                      _config_ports, _load, _save, _socket_port, _world_path, sock, ss, world_ss,
                                      world_sshd, world_systemctl)
from tests5.kit.core.system import FakeSystem

SS = "hostprog:ss"                    # лёгкий модуль обработчиков, см. hostprog
SSHD_BIN = "/usr/sbin/sshd"


def listening(system: FakeSystem, sockets: Sequence[dict[str, Any]]) -> None:
    """`ss` отвечает по таблице `sockets` на любой вызов."""
    system.program("ss", handler=SS, state=list(sockets))


def process(system: FakeSystem, pid: int, *, exe: str, uid: int, name: str | None = None) -> None:
    """Процесс в `/proc` корня: `exe` — ссылка на бинарь, `status` — имя и `Uid:`."""
    system.link(f"/proc/{pid}/exe", exe)
    proc_name = name or exe.rsplit("/", 1)[-1]
    system.file(f"/proc/{pid}/status", f"Name:\t{proc_name}\nPid:\t{pid}\nUid:\t{uid}\t{uid}\t{uid}\t{uid}\n")
    system.file(f"/proc/{pid}/comm", proc_name + "\n")


def real_sshd(system: FakeSystem, pid: int = SSHD_PID) -> None:
    """Настоящий sshd: его бинарь и uid 0."""
    process(system, pid, exe=SSHD_BIN, uid=0, name="sshd")


# ── sshd хоста: конфиги файлами корня, `ss`, `sshd`, `systemctl` по одной картине ──
class SshdWorld:
    """sshd хоста одной картиной: главный конфиг и drop-in'ы — файлы корня; `sshd -T` называет
    порты из строк `Port` (ни одной — 22) либо `effective`; `sshd -t` отказывает при
    `check_ok=False`; слушает то, что прочитал при последнем `systemctl restart` (при
    `socket=True` слушает systemd — адреса drop-in'а сокета, `systemctl show -p Listen` называет
    их же); `silent` — после перезапуска никто не слушает; `only6` — после перезапуска слушатели
    только на `[::]`; `fail_restart` — столько ближайших перезапусков отказывают; `busy` — порт →
    имя чужого процесса (пусто — сокет без имени); `privsep` — `sshd -t`/`-T` без /run/sshd отказывают,
    остановка службы его убирает, перезапуск заводит (каталог /run под корнем есть, /run/sshd — нет);
    `socket_active` / `socket_enabled` (через `set`) — ssh.socket только запущен или только включён;
    `socket_show_fail` — `systemctl show` о сокете отказывает.
    Сокеты sshd держит настоящий sshd."""

    def __init__(self, system: FakeSystem, *, main: str | None = "Include /etc/ssh/sshd_config.d/*.conf\nPort 22\n",
                 socket: bool = False, check_ok: bool = True, silent: bool = False,
                 effective: Sequence[int] | None = None, units: Sequence[str] = ("ssh.service",),
                 privsep: bool = False) -> None:
        self.system = system
        if main is not None:
            system.file(SSHD_MAIN, main)
        system.dir(SSHD_DROPINS)
        system.dir("/etc/systemd/system")             # есть на любом хосте с systemd: drop-in сокета ложится в него
        if privsep:
            system.dir("/run")
        self.state ={"state": str(system.state), "root": str(system.root)}
        world = {"listening": [], "socket": socket, "check_ok": check_ok, "silent": silent,
                 "effective": list(effective) if effective is not None else None, "fail_restart": 0,
                 "units": list(units), "busy": {}, "restarts": [], "addrs": None, "only6": False,
                 "privsep": privsep}
        _save(self.state, world)
        world["listening"] = [_socket_port(str(system.root))] if socket else _config_ports(str(system.root))
        _save(self.state, world)
        real_sshd(system)
        system.program("ss", handler="hostprog:world_ss", state=self.state)
        system.program("sshd", handler="hostprog:world_sshd", state=self.state)
        system.program("systemctl", handler="hostprog:world_systemctl", state=self.state)

    def get(self) -> dict[str, Any]:
        return _load(self.state)

    def set(self, **changes: Any) -> None:
        world = _load(self.state)
        if "listening" in changes:
            world["addrs"] = None                     # слушатели заданы портами — на 0.0.0.0
        world.update(changes)
        _save(self.state, world)

    def put(self, name: str, text: str) -> None:
        self.system.file(f"{SSHD_DROPINS}/{name}", text)

    def configs(self) -> dict[str, bytes]:
        found = self.system.tree("/etc/ssh")
        found.update(self.system.tree(SSHD_SOCKET_DROPIN))
        return found


__all__ = ["SS", "SSHD_PID", "SSHD_BIN", "sock", "ss", "listening", "process", "real_sshd", "SSHD_MAIN",
           "SSHD_DROPINS", "SSHD_SOCKET_DROPIN", "SshdWorld", "world_ss", "world_sshd", "world_systemctl"]

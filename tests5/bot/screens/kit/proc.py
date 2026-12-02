"""Процесс роли стенда экранов — сторона мира: запуск, вызовы, обратные порты, журнал, остановка.

    role = RoleProc(Job(version="1.3.0", line="1.0.0", ports=("dial",)), {"dial": world.dial})
    role.version()                     # ("1.3.0", "1.0.0") — у процесса тестов свой выпуск
    role.call("run", "модуль:имя", …)  # операция в процессе роли
    role.stop()

Контекст — `forkserver` с предзагрузкой модулей сборки роли: первый запуск в воркере платит за импорт один раз,
следующие — за `fork` готового сервера. Сервер запускается при первом запуске роли, после импорта `tests5/conftest.py`,
поэтому окружение (`AWG_RELEASE_NO_KEYCHAIN`, `AWG_BUILD_UNSIGNED`) роль получает то же, что процесс тестов.

Вызов мира ждёт ответа не дольше `WAIT_S`: синхронный вызов из цикла событий, пока роль синхронно ждёт того же цикла
(обратный порт), иначе висел бы вечно; провал называет операцию. Смерть процесса — `RoleError` с кодом выхода и хвостом
журнала роли сразу (ожидание идёт и по признаку конца процесса). Остановка — `down` с пределом `STOP_S`, затем
`terminate`, затем `kill`; попытки роли выйти в сеть — провал остановки, как провал теста у процесса тестов.
"""
from __future__ import annotations

import collections
import logging
import multiprocessing
import threading
from multiprocessing.connection import Connection, wait
from typing import Any, Callable, Mapping

from . import proc_child
from .proc_child import Fault, Job

PRELOAD = ["tests5.bot.screens.kit.proc_child", "tests5.bot.screens.kit.proc_role", "tests5.roles._make",
           "awgbot.agent.serve"]
WAIT_S = 30.0                        # предел провала: роль не ответила на вызов мира
STOP_S = 5.0                         # предел остановки процесса роли на каждом шаге (down, terminate)
TAIL = 40                            # строк журнала роли в провале

_ctx = multiprocessing.get_context("forkserver")
_ctx.set_forkserver_preload(PRELOAD)


class RoleError(Exception):
    """Провал процесса роли: исключение, которое pickle не везёт (`kind`, `text`, `trace` роли), смерть процесса
    (`code` — код выхода) или молчание дольше предела; `tail` — последние строки журнала роли."""

    def __init__(self, what: str, *, kind: str = "", text: str = "", trace: str = "", code: int | None = None,
                 tail: tuple[str, ...] = ()) -> None:
        self.kind, self.text, self.trace, self.code, self.tail = kind, text, trace, code, tail
        parts = [what]
        if kind:
            parts.append(f"{kind}: {text}")
        if trace:
            parts.append("трасса роли:\n" + trace.rstrip())
        if tail:
            parts.append("хвост журнала роли:\n" + "\n".join(tail))
        super().__init__("\n".join(parts))


class RoleProc:
    """Процесс одной роли. `ports` — объекты мира под именами `job.ports`: их зовёт роль обратным каналом."""

    def __init__(self, job: Job, ports: Mapping[str, Callable[..., Any]] | None = None) -> None:
        self.job = job
        self._ports = dict(ports or {})
        assert set(self._ports) == set(job.ports), f"порты мира {sorted(self._ports)} ≠ задания {sorted(job.ports)}"
        self.name = job.name or job.role or "вход"
        self._tail: collections.deque[str] = collections.deque(maxlen=TAIL)
        self._lock = threading.Lock()
        self._log_lock = threading.Lock()
        self._broken = ""
        self._reported = False
        self._stopped = False
        control, control_child = _ctx.Pipe()
        back, back_child = _ctx.Pipe()
        log, log_child = _ctx.Pipe(duplex=False)
        self._proc = _ctx.Process(target=proc_child.main, args=(job, control_child, back_child, log_child),
                                  name=f"role-{self.name}", daemon=True)
        self._proc.start()
        # свои копии концов роли закрыты: смерть процесса — конец канала и у мира
        for end in (control_child, back_child, log_child):
            end.close()
        self._control: Connection = control
        self._back: Connection = back
        self._log: Connection = log
        self.pid: int = self._proc.pid or 0
        self._threads = [threading.Thread(target=self._serve_back, name=f"back-{self.name}", daemon=True),
                         threading.Thread(target=self._read_log, name=f"log-{self.name}", daemon=True)]
        for t in self._threads:
            t.start()

    def alive(self) -> bool:
        return not self._stopped and self._proc.is_alive()

    def version(self) -> tuple[str, str]:
        """Выпуск и линия процесса роли — те, что читают её модули."""
        found = self.call("version")
        return found[0], found[1]

    def call(self, op: str, *args: Any, **kw: Any) -> Any:
        """Операция в процессе роли; исключение роли — само (с трассой роли заметкой) или `RoleError`. Журнал роли,
        записанный до ответа, к возврату уже переиздан."""
        with self._lock:
            if self._stopped or self._broken:
                raise RoleError(f"роль {self.name}: «{op}» после «{self._broken or 'остановлена'}»",
                                tail=tuple(self._tail))
            try:
                self._control.send((op, args, kw))
            except (BrokenPipeError, ConnectionResetError):
                raise self._died(op) from None
            ready = wait([self._control, self._proc.sentinel], WAIT_S)
            if not ready:
                self._broken = f"«{op}» без ответа {WAIT_S} с"
                self._reported = True
                raise RoleError(f"роль {self.name}: {self._broken}", tail=tuple(self._tail))
            if self._control not in ready:
                raise self._died(op)
            try:
                kind, value = self._control.recv()
            except (EOFError, OSError):
                raise self._died(op) from None
        self._drain_log()
        if kind == "ok":
            return value
        raise proc_child.raised(value, "роли", lambda f: self._error(op, f))

    def stop(self) -> None:
        """Остановить процесс роли и дождаться его конца. Вторая остановка — ничего."""
        if self._stopped:
            return
        self._stopped = True
        tried: list[str] = []
        failed: BaseException | None = None
        with self._lock:
            if not self._broken and self._proc.is_alive():
                try:
                    self._control.send(("down", (), {}))
                    if self._control in wait([self._control, self._proc.sentinel], STOP_S):
                        kind, value = self._control.recv()
                        if kind == "ok":
                            tried = value
                        else:
                            failed = proc_child.raised(value, "роли", lambda f: self._error("down", f))
                except (EOFError, OSError):
                    pass
                self._proc.join(STOP_S)
            self._control.close()
        for step in (self._proc.terminate, self._proc.kill):
            if self._proc.is_alive():
                step()
                self._proc.join(STOP_S)
        for t in self._threads:
            t.join(STOP_S)
        self._drain_log()
        self._back.close()
        self._log.close()
        code = self._proc.exitcode
        self._proc.close()
        if code != 0 and not self._reported:
            raise RoleError(f"роль {self.name}: процесс завершился с кодом {code} при остановке", code=code,
                            tail=tuple(self._tail))
        if failed is not None:
            raise failed
        if tried:
            raise AssertionError(f"роль {self.name} пыталась выйти в сеть: " + "; ".join(tried))

    def kill(self) -> None:
        """Мир убивает процесс роли сигналом, как ядро — зависший агент: смерть названа миром, поэтому вызовы
        после неё — `RoleError`, а остановка не повторяет её провалом."""
        with self._lock:
            self._broken = "процесс роли убит миром"
            self._reported = True
            self._proc.kill()
            self._proc.join(STOP_S)

    def _error(self, op: str, found: Fault) -> RoleError:
        return RoleError(f"роль {self.name}: «{op}»", kind=found.kind, text=found.text, trace=found.trace,
                         tail=tuple(self._tail))

    def _died(self, op: str) -> RoleError:
        self._proc.join(STOP_S)
        for t in self._threads:
            t.join(STOP_S)
        self._drain_log()
        self._broken = "процесс роли завершился"
        self._reported = True
        code = self._proc.exitcode
        return RoleError(f"роль {self.name}: процесс завершился с кодом {code} на «{op}»", code=code,
                         tail=tuple(self._tail))

    def _serve_back(self) -> None:
        while True:
            if self._back not in wait([self._back, self._proc.sentinel]):
                return
            try:
                port, args, kw = self._back.recv()
            except (EOFError, OSError):
                return
            try:
                reply: tuple[str, Any] = ("ok", self._ports[port](*args, **kw))
            except BaseException as exc:  # noqa: BLE001 — исход порта мира уходит роли как есть
                reply = ("err", proc_child.fault(exc))
            try:
                self._back.send(reply)
            except OSError:
                return
            except Exception as exc:  # noqa: BLE001 — ответ, который pickle не везёт, — отказ того же вызова
                self._back.send(("err", proc_child.fault(exc)))

    def _read_log(self) -> None:
        while True:
            ready = wait([self._log, self._proc.sentinel])
            if not self._drain_log() or self._log not in ready:
                return

    def _drain_log(self) -> bool:
        """Переиздать всё, что роль уже записала; `False` — канал журнала кончился."""
        with self._log_lock:
            try:
                while self._log.poll():
                    record: logging.LogRecord = self._log.recv()
                    self._tail.append(f"{record.levelname} {record.name}: {record.getMessage()}")
                    logging.getLogger(record.name).handle(record)
            except (EOFError, OSError):
                return False
        return True


__all__ = ["PRELOAD", "RoleError", "RoleProc", "STOP_S", "TAIL", "WAIT_S"]

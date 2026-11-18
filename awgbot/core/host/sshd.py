"""sshd.py — порт sshd хоста: чтения по факту и смена порта с откатом.

Как sshd берёт порт, зависит от дистрибутива:
  • классика (Debian, Ubuntu ≤ 22.04): `Port` в /etc/ssh/sshd_config, иногда
    в /etc/ssh/sshd_config.d/*.conf — директива накопительная, второй `Port`
    добавляет порт, а не заменяет, поэтому лишние строки гасятся;
  • socket-активация (Ubuntu ≥ 22.10: ssh.socket): порт в конфиге sshd
    игнорируется, слушает systemd — нужен drop-in к ssh.socket.
Итог в обоих случаях проверяется по факту: `sshd -T` называет ровно новый
порт, а после перезапуска на нём есть слушающий сокет.

Смена — задание `sshdport`: любой провал после первой записи возвращает файлы байт в
байт (нового файла — убирает), а если перезапуск уже шёл — перезапускает обратно. Исход —
код причины (`sshd_*`), данные причины — `PortPut` (чтение `port_put_result`), текст
программ — `Ran.text`.
"""
from __future__ import annotations

import json
import logging
import os.path
import re
import time
from dataclasses import dataclass, field
from typing import Callable, Final

from awgbot.common import timeouts
from awgbot.core.host._res import (OMV_CONFIG, SERVICE_UNITS, SOCKET_DROPIN, SOCKET_UNIT, SSHD_CONFIG,
                                   SSHD_DROPIN_DIR)
from awgbot.core.host.model import DETAIL, FILES, PATH, PORTS, PROC, PortHolder, PortPut, SshdOwner, SshdProgram
from awgbot.core.job.model import JobId, Started
from awgbot.core.model import Ran, Why
from awgbot.core.os.host import Done, Host, errno_word, tail
from awgbot.core.os.jobs import Jobs, Outcome
from awgbot.proto.errors import ApiError, invalid
from awgbot.proto.types import Port

log = logging.getLogger("awgbot.core")

JOB_PORT: Final = "sshdport"
READ_S: Final = timeouts.LOCAL_READ - 1.0            # программа чтения — в классе «чтение»
SLOW_S: Final = 20.0                                 # `sshd -T` и база OMV: чтения класса «применение», срок прежний
LISTEN_S: Final = (timeouts.LOCAL_APPLY - 6.0) / 3   # до трёх программ подряд в классе «применение»
RUN_S: Final = 20.0                                  # программа смены порта: проверки, перечитка юнитов
RESTART_S: Final = 60.0                              # остановка и перезапуск
LISTEN_WAIT_S: Final = 5.0                           # сколько ждём слушателя после перезапуска
LISTEN_STEP_S: Final = 0.5
NEW_MODE: Final = 0o644                              # права нового файла; прежний сохраняет свои
# шапка, которую служба хоста пишет в главный файл sshd один раз: порт правят в боте
OUR_HEAD: Final = ("# Port managed by awg-bot (Telegram bot: «🛡 SSH-доступ» → «🅿️ Порт»).\n"
                   "# Change the SSH port in the bot, not here: it keeps the host firewall on this port.\n"
                   "# Other settings in this file are not touched by awg-bot.\n")

_PORT_RE: Final = re.compile(r"^(\s*)Port\s+\S+", re.IGNORECASE)
# ListenAddress с портом: «адрес:порт» (IPv4, имя) или «[IPv6]:порт»; IPv6 без
# скобок (`ListenAddress 2001:db8::1`, `::`) порта не несёт — не наш случай
_ADDR_PORT_RE: Final = re.compile(r"^\s*ListenAddress\s+(\[[^\]\s]+\]|[^\s:\[\]]+):\d+(\s|$)", re.IGNORECASE)
_PROC_RE: Final = re.compile(r'users:\(\("([^"]+)"')
_PID_RE: Final = re.compile(r'\(\("([^"]+)",pid=(\d+)')
_OMV_HEAD_RE: Final = re.compile(r"openmediavault", re.IGNORECASE)
_GEN_HEAD_RE: Final = re.compile(r"auto-?generated|managed by|do not edit", re.IGNORECASE)
_OUR_HEAD_RE: Final = re.compile(r"awg-bot", re.IGNORECASE)
_HEAD_LINES: Final = 5
_STATUS_MAX: Final = 1 << 16                         # `/proc/<pid>/status` — пара килобайт


# ── разбор вывода и текст конфига ────────────────────────────────────────────

def busy_of(out: str) -> PortHolder | None:
    """Кто держит порт по первой строке `ss`: имя из `users:(("nginx",pid=…))`; сокет
    есть, а имени не видно (сокет ядра) — `PortHolder(None)`; строк нет — `None`."""
    lines = out.strip().splitlines()
    if not lines:
        return None
    m = _PROC_RE.search(lines[0])
    return PortHolder(m.group(1)[:PROC] if m else None)


def effective_of(out: str) -> list[int]:
    """Порты из вывода `sshd -T` (строки `port N`), в его порядке."""
    ports = []
    for ln in out.splitlines():
        parts = ln.split()
        if len(parts) == 2 and parts[0] == "port" and parts[1].isdigit() and 1 <= int(parts[1]) <= 65535:
            ports.append(int(parts[1]))
    return ports


def listening_of(out: str, real: Callable[[int], bool]) -> list[int]:
    """Порты сокетов из `ss -Hltnp`, среди держателей которых есть процесс
    `sshd`, признанный настоящим (`real(pid)`): сокеты socket-юнитов держит
    systemd, а имя процесса выставляет кто угодно."""
    ports: list[int] = []
    for ln in out.splitlines():
        parts = ln.split()
        if len(parts) < 4:
            continue
        holders = [(name, int(pid)) for name, pid in _PID_RE.findall(ln)]
        if not any(name == "sshd" and real(pid) for name, pid in holders):
            continue
        port = parts[3].rsplit(":", 1)[-1]
        if port.isdigit() and 1 <= int(port) <= 65535 and int(port) not in ports:
            ports.append(int(port))
    return sorted(ports)


def rewrite_port(text: str, port: int, primary: bool) -> str:
    """Текст конфига с одним `Port`. primary — главный файл: первая строка
    `Port` (или закомментированная `#Port`) становится `Port N`, остальные
    гасятся; ни одной нет — `Port N` встаёт после блока `Include` в начале
    (Include в Debian стоит первым, и drop-in'ы с портом иначе перекрыли бы
    нас). В drop-in'ах все `Port` только гасятся."""
    out: list[str] = []
    done = False
    for ln in text.splitlines():
        m = _PORT_RE.match(ln)
        if m and primary and not done:
            out.append(f"{m.group(1)}Port {port}")
            done = True
            continue
        if m:
            out.append(f"{m.group(1)}# {ln.strip()}  # выключено awg-bot: порт задаётся кнопкой")
            continue
        if primary and not done and re.match(r"^\s*#\s*Port\s+\d+\s*$", ln, re.IGNORECASE):
            out.append(f"Port {port}")
            done = True
            continue
        out.append(ln)
    if primary and not done:
        at = 0
        for i, ln in enumerate(out):
            if re.match(r"^\s*Include\b", ln, re.IGNORECASE):
                at = i + 1
        out.insert(at, f"Port {port}")
    res = "\n".join(out)
    res = res + "\n" if text.endswith("\n") or not text else res
    if primary and not any("managed by awg-bot" in ln for ln in res.splitlines()[:_HEAD_LINES]):
        res = OUR_HEAD + res                              # один раз, в первых строках
    return res


class _Stop(Exception):
    """Смена порта остановлена: код причины, текст для `Ran.text` и данные причины."""

    def __init__(self, why: Why, text: str, *, path: str | None = None, ports: tuple[int, ...] = (),
                 program: str | None = None) -> None:
        super().__init__(text)
        self.why: Final = why
        self.path: Final = path
        self.ports: Final = ports
        self.program: Final = program


@dataclass
class _Undo:
    """Что вернуть при провале: файлы (прежние байты и права; `None` — файла не
    было), перечитку юнитов (drop-in сокета уже лёг) и команды перезапуска,
    которые успели пойти; какие файлы уже переписаны (для итога)."""
    files: dict[str, tuple[bytes | None, int]] = field(default_factory=dict)
    reload: bool = False
    after: list[list[str]] = field(default_factory=list)
    written: list[str] = field(default_factory=list)


class Sshd:
    def __init__(self, host: Host, jobs: Jobs, *, scale: float = 1.0, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        """`scale` — множитель сроков процесса: ожидание слушателя после перезапуска (сроки
        программ умножает сам хост)."""
        self._host: Final = host
        self._jobs: Final = jobs
        self._wait_s: Final = LISTEN_WAIT_S * scale
        self._step_s: Final = LISTEN_STEP_S * scale
        self._clock: Final = clock
        self._sleep: Final = sleep

    # ── чтения ───────────────────────────────────────────────────────────────
    def port_busy(self, port: int) -> PortHolder | None:
        done = self._host.run(["ss", "-Hlntup", f"sport = :{_port(port)}"], timeout=READ_S)
        return busy_of(done.out)

    def effective(self, timeout: float = SLOW_S) -> tuple[Port, ...]:
        """Не узнать — отказ программы (`unavailable{why: program}`, `failed{why: spawn |
        timeout | exit}` с `program`), а не пусто."""
        ports = effective_of(self._host.run(["sshd", "-T"], timeout=timeout).out)
        return tuple(Port(p) for p in ports[:PORTS])

    def listening(self) -> tuple[Port, ...]:
        """Конфиг может быть не применён (OMV записал, sshd не перезапущен; правили
        руками) — фильтр должен совпадать с тем, куда придёт пакет, поэтому
        первичен факт. Отказ любой из программ — отказ вызова, не «пусто»: пустой
        ответ значит только «sshd не запущен»."""
        ports = listening_of(self._host.run(["ss", "-Hltnp"], timeout=LISTEN_S).out, self._is_sshd)
        if not ports and self._host.run(["systemctl", "is-enabled", "--quiet", SOCKET_UNIT],
                                        timeout=LISTEN_S, ok=range(256)).code == 0:
            return self.effective(LISTEN_S)
        return tuple(Port(p) for p in ports[:PORTS])

    def owner(self) -> SshdOwner:
        """OMV — есть его база и (шапка файла говорит «openmediavault» или база
        отвечает про sshd); иная программа — шапка файла или drop-in'а
        «auto-generated / managed by / do not edit». cloud-init (drop-in только
        про пароли) и пакетный conffile Debian — не владельцы: порт там никто
        не перепишет."""
        heads = {f: self._head(f) for f in self._configs()}
        main = heads.get(SSHD_CONFIG, [])
        if self._host.exists(OMV_CONFIG):
            conf = self._omv("conf.service.ssh")
            if _OMV_HEAD_RE.search("\n".join(main)) or isinstance(conf, dict):
                port = str(conf.get("port")) if isinstance(conf, dict) else ""
                known = port.isdigit() and 1 <= int(port) <= 65535
                return SshdOwner("omv", Port(int(port)) if known else None,
                                 (main or [""])[0].strip("# ").strip()[:DETAIL], (SSHD_CONFIG,))
        for path, head in heads.items():
            if "cloud-init" in path:
                continue
            for ln in head:
                if _OUR_HEAD_RE.search(ln):
                    continue                              # наша метка — владелец бот
                if ln.lstrip().startswith("#") and _GEN_HEAD_RE.search(ln):
                    return SshdOwner("generator", None, ln.strip("# ").strip()[:DETAIL], (path[:PATH],))
        return SshdOwner("", None, "", ())

    def omv_firewall_rules(self) -> int:
        """Правила OMV (Сеть → Файервол) живут в ip filter рядом с нашей таблицей,
        и drop там окончателен."""
        doc = self._omv("conf.system.network.iptables.rule", empty="[]")
        return len(doc) if isinstance(doc, list) else 0

    # ── смена порта ──────────────────────────────────────────────────────────
    def port_put(self, port: int) -> Started:
        port = _port(port)
        return Started(self._jobs.start(JOB_PORT, lambda: self.move(port)))

    def result(self, job: JobId) -> PortPut:
        got = self._jobs.result(job, JOB_PORT).data
        return got if isinstance(got, PortPut) else PortPut((), None, (), None)

    def move(self, port: int) -> Outcome[PortPut]:
        """Работа задания: конфиги → `sshd -T` называет только новый порт →
        перезапуск → сокет слушает. Любой провал — как было."""
        undo = _Undo()
        try:
            self._move(port, undo)
        except _Stop as e:
            self._back(undo)
            log.info("sshd: порт %d не встал (%s)", port, e.why)
            return Outcome(Ran("refused", why=e.why, text=tail(str(e))),
                           PortPut((), _path(e.path), tuple(Port(p) for p in e.ports[:PORTS]), _program(e.program)))
        except BaseException:                             # любой отказ после правки файлов — файлы как были
            self._back(undo)
            raise
        log.info("sshd: порт %d; переписаны %s", port, ", ".join(undo.written) or "—")
        return Outcome(Ran("ok", how="done"), PortPut(_paths(undo.written), None, (Port(port),), None))

    def _move(self, port: int, undo: _Undo) -> None:
        # Сначала все файлы прочитаны и проверены, потом — запись: ListenAddress с
        # портом в drop-in'е находился, когда главный файл уже был переписан, и
        # отказ оставлял его таким без отката.
        plan: list[tuple[str, bytes | None, str]] = []
        for path in self._configs():
            try:
                raw: bytes | None = self._host.read(path)
            except FileNotFoundError:
                if path != SSHD_CONFIG:
                    continue
                raw = None
            except OSError as e:
                raise _Stop("sshd_read", errno_word(e), path=path) from None
            except ApiError:                              # длиннее предела чтения
                raise _Stop("sshd_read", "", path=path) from None
            text = _decode(raw or b"")
            if any(_ADDR_PORT_RE.match(ln) for ln in text.splitlines()):
                raise _Stop("sshd_listen", "", path=path)
            new = rewrite_port(text, port, primary=(path == SSHD_CONFIG))
            if new != text:
                plan.append((path, raw, new))
        for path, raw, new in plan:
            self._put(path, raw, new, undo)
        chk = self._prog(["sshd", "-t"])
        if chk.code != 0:
            raise _Stop("sshd_check", chk.err.strip() or chk.out.strip())
        got = self._prog(["sshd", "-T"])
        if got.code != 0:
            raise _Stop("sshd_effective", got.err.strip(), program="sshd")
        eff = effective_of(got.out)
        if eff != [port]:
            raise _Stop("sshd_effective", "", ports=tuple(eff))

        if self._prog(["systemctl", "is-enabled", "--quiet", SOCKET_UNIT]).code == 0:
            try:
                prev: bytes | None = self._host.read(SOCKET_DROPIN)
            except FileNotFoundError:
                prev = None
            except OSError as e:
                raise _Stop("sshd_read", errno_word(e), path=SOCKET_DROPIN) from None
            except ApiError:
                raise _Stop("sshd_read", "", path=SOCKET_DROPIN) from None
            undo.reload = True
            self._put(SOCKET_DROPIN, prev, f"[Socket]\nListenStream=\nListenStream={port}\n", undo, folder=True)
            self._prog(["systemctl", "daemon-reload"])
            # иначе прежний sshd держит прежний порт
            cmds = [["systemctl", "stop", "ssh.service"], ["systemctl", "restart", SOCKET_UNIT]]
        else:
            cmds = [["systemctl", "restart", self._service_unit()]]
        for cmd in cmds:
            stop = cmd[1] == "stop"
            undo.after = [] if stop else [cmd]            # не удался — эта же команда уже с прежними файлами
            proc = self._prog(cmd, RESTART_S)
            if proc.code != 0 and not stop:
                raise _Stop("sshd_restart", proc.err.strip() or proc.out.strip(), program="systemctl")
        undo.after = cmds
        if not self._listens(port):
            raise _Stop("sshd_silent", "")

    def _put(self, path: str, prev: bytes | None, text: str, undo: _Undo, *, folder: bool = False) -> None:
        """Конфиг демона или drop-in сокета: подменой, права прежнего файла (нового —
        0644). Что было, запоминается до записи: откат вернёт и недописанное."""
        try:
            mode = self._host.mode(path)
            undo.files[path] = (prev, NEW_MODE if mode is None else mode)
            if folder:
                self._host.mkdir(os.path.dirname(path), mode=0o755)
            self._host.write(path, _encode(text), mode=undo.files[path][1])
        except OSError as e:
            raise _Stop("sshd_write", errno_word(e), path=path) from None
        undo.written.append(path)

    def _back(self, undo: _Undo) -> None:
        for path, (prev, mode) in undo.files.items():
            try:
                if prev is None:
                    self._host.remove(path)
                else:
                    self._host.write(path, prev, mode=mode)
            except OSError as e:
                log.error("sshd: не вернул %s: %s", path, e)
        for cmd in ([["systemctl", "daemon-reload"]] if undo.reload else []) + undo.after:
            try:
                self._host.run(cmd, timeout=RESTART_S if cmd in undo.after else RUN_S, ok=range(256))
            except ApiError as e:
                log.error("sshd: откат — %s не отработала: %s %s", " ".join(cmd), e.name, e.data.get("why") or "")
        undo.written.clear()                              # откат вернул прежние файлы: переписанных нет

    def _listens(self, port: int) -> bool:
        end = self._clock() + self._wait_s
        while True:
            proc = self._prog(["ss", "-Hltn", f"sport = :{port}"])
            if proc.code == 0 and proc.out.strip():
                return True
            if self._clock() >= end:
                return False
            self._sleep(self._step_s)

    def _service_unit(self) -> str:
        """ssh.service (Debian/Ubuntu) или sshd.service (остальные)."""
        for unit in SERVICE_UNITS:
            proc = self._prog(["systemctl", "list-unit-files", "--no-legend", unit])
            if proc.code == 0 and unit in proc.out:
                return unit
        return SERVICE_UNITS[0]

    # ── хост ─────────────────────────────────────────────────────────────────
    def _prog(self, argv: list[str], timeout: float = RUN_S) -> Done:
        """Программа смены порта: её код разбирает вызывающий, а «нет на хосте»,
        «не запустилась» и «не ответила в срок» — остановка с откатом."""
        try:
            return self._host.run(argv, timeout=timeout, ok=range(256))
        except ApiError as e:
            detail = str(e.data.get("detail") or "")
            if e.name == "failed" and e.data.get("why") == "timeout":
                raise _Stop("sshd_slow", detail, program=argv[0]) from None
            if e.name == "unavailable":
                raise _Stop("tool_missing", "", program=argv[0]) from None
            raise _Stop("sshd_program", detail, program=argv[0]) from None

    def _configs(self) -> list[str]:
        """Главный файл и drop-in'ы `*.conf` по именам — как их подключает `Include`
        (скрытые файлы его шаблон не берёт)."""
        names = [n for n in self._host.names(SSHD_DROPIN_DIR) if n.endswith(".conf") and not n.startswith(".")]
        return [SSHD_CONFIG] + [f"{SSHD_DROPIN_DIR}/{n}" for n in sorted(names)]

    def _head(self, path: str) -> list[str]:
        try:
            return self._host.read(path).decode("utf-8", "replace").splitlines()[:_HEAD_LINES]
        except (OSError, ApiError):
            return []

    def _omv(self, key: str, *, empty: str = "null") -> object:
        """`omv-confdbadm read <ключ>` разобранным JSON; `None` — не OMV, команда
        отказала, не ответила в срок или ответила не JSON."""
        try:
            done = self._host.run(["omv-confdbadm", "read", key], timeout=SLOW_S, ok=range(256))
        except ApiError:
            return None
        if done.code != 0:
            return None
        try:
            doc: object = json.loads(done.out.strip() or empty)
        except ValueError:
            return None
        return doc

    def _is_sshd(self, pid: int) -> bool:
        """Сокет принадлежит sshd, а не процессу с таким же именем: имя (comm)
        выставляет кто угодно, а бинарь (`/proc/<pid>/exe`) и действующий uid 0 (строка
        `Uid:` в `/proc/<pid>/status`) — нет."""
        exe = self._host.link(f"/proc/{pid}/exe")
        return exe is not None and os.path.basename(exe.split(" (deleted)")[0]) == "sshd" and self._uid(pid) == 0

    def _uid(self, pid: int) -> int | None:
        """Действующий uid процесса — второе число строки `Uid:` (реальный, действующий,
        сохранённый, файловый); не прочитать — `None`."""
        try:
            text = self._host.read(f"/proc/{pid}/status", limit=_STATUS_MAX).decode("ascii", "replace")
        except (OSError, ApiError):
            return None
        for line in text.splitlines():
            key, _, rest = line.partition(":")
            if key == "Uid":
                ids = rest.split()
                return int(ids[1]) if len(ids) >= 2 and ids[1].isdigit() else None
        return None


def _port(port: int) -> int:
    if type(port) is not int or not 1 <= port <= 65535:
        raise invalid("port", "shape")
    return port


def _paths(paths: list[str]) -> tuple[str, ...]:
    return tuple(p[:PATH] for p in paths[:FILES + 1])


def _path(path: str | None) -> str | None:
    return None if path is None else path[:PATH]


def _program(name: str | None) -> SshdProgram | None:
    """Программа причины — из перечня договора."""
    known: dict[str, SshdProgram] = {"sshd": "sshd", "systemctl": "systemctl", "omv-confdbadm": "omv-confdbadm",
                                     "ss": "ss"}
    return known.get(name or "")


def _decode(raw: bytes) -> str:
    """Текст конфига; байты не из UTF-8 переживают правку как были."""
    return raw.decode("utf-8", "surrogateescape")


def _encode(text: str) -> bytes:
    return text.encode("utf-8", "surrogateescape")


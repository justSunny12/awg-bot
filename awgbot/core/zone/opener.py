"""opener.py — процесс открытия резерва временным юнитом и сертификат вебхука гостя.

Процесс открытия (`awg-bot reserve open`, tools/rsvopen.py) — единственный код на
резерве, который видит ключи пакета второй стороны. Агент называет данные: вход
(секреты), ждать ли вторую строку, размеры пакета, базы и снимка. Программу,
аргументы, свойства песочницы и окружение составляет core:

- вход — файлом 0600 в своём каталоге в памяти (`/run/awg-core/rsvopen`), имя
  случайное; процесс читает его и удаляет — на постоянный диск секреты не ложатся,
  в аргументы и журнал не идут; вторая строка (конверт с ключом пакета) — файлом
  рядом, процесс ждёт его появления; путь к нему, пока процесс ждёт, core держит
  и записью в своём каталоге времени работы, рядом с каталогом входа: перезапуск
  core, переживший этот каталог, путь не теряет, а пересозданный каталог уносит
  и запись — тогда передача отказывает с причиной, как прежде (в новом каталоге
  входа процесс строку не ждёт); запись уходит вместе с ожиданием (передача,
  остановка, новый запуск);
- юнит — без `--collect` и с `--remain-after-exit`: завершившийся процесс (и с
  кодом 0) остаётся в systemd до следующего запуска — код завершения читается
  его свойствами и после перезапуска агента; перед запуском прежний юнит
  останавливается и сбрасывается;
- stderr — в `rsvopen.err` состояния зоны (0600, с начала каждого запуска), stdout
  — в никуда, как у прежнего запуска с трубой.

Сертификат вебхука гостя делает core (`openssl` — только здесь): во временные
файлы своего каталога в памяти, затем в хранилище гостя с прежними правами —
закладкой, владелец — пользователь гостевого экземпляра (каталог его).

Перед запуском хранилище гостя монтируется заново пустым (`before` у `start`):
в нём могли остаться файлы и ссылки прежнего гостя, а процесс открытия
заполняет его от root. Прежний процесс открытия к этому моменту уже остановлен.

Песочница юнита: кроме файловой — без systemd хоста (тот же перечень, что у
юнитов гостя), без своих пространств имён, без правки параметров и модулей
ядра; из привилегий — только чтение и запись файлов не своего владельца.
"""
from __future__ import annotations

import ipaddress
import logging
import os
import posixpath
import re
import secrets
import threading
from typing import Callable, Final

from awgbot.common import timeouts
from awgbot.common.rsvsize import open_memory_mb
from awgbot.core.os.host import Host, errno_word, tail
from awgbot.core.zone.model import DIR, NOT_RUNNING, NOT_WAITING, TAIL_MAX, OpenState, WebhookCert
from awgbot.proto.errors import ApiError, invalid

log = logging.getLogger("awgbot.core")

OPEN_UNIT: Final = "awg-bot-rsvopen"          # имя юнита: по нему core узнаёт процесс и даёт ему класс `open`
OPEN_SERVICE: Final = f"{OPEN_UNIT}.service"
OPEN_DIR: Final = "/run/awg-core/rsvopen"     # вход и вторая строка процесса, временные файлы сертификата
OPEN_WAIT_NOTE: Final = "rsvopen.wait"        # запись пути второй строки — в каталоге времени работы core
# каталоги приложения — те же имена и переопределения, что у прежней обёртки и у скрипта поставки
APP_CONF_DIR: Final = os.environ.get("AWG_BOT_CONF_DIR", "/etc/awg-bot/conf")
APP_DATA_DIR: Final = os.environ.get("AWG_BOT_DATA_DIR", "/var/lib/awg-bot")
APP_ENV_FILE: Final = "/etc/awg-bot/env"      # секреты сервера: процессу открытия закрыты
ERR_NAME: Final = "rsvopen.err"
TAIL_LINES: Final = 3
TAIL_READ: Final = 64 * 1024                  # байт конца rsvopen.err, из которых берётся хвост
SHOW_S: Final = timeouts.LOCAL_READ - 1.0     # свойства юнита: класс «чтение»
PREP_STOP_S: Final = 20.0                     # прежний юнит перед запуском — запуск укладывается в класс «применение»
RESET_S: Final = 10.0
SPAWN_S: Final = 15.0                         # постановка юнита: работы процесса не ждёт
STOP_S: Final = 30.0                          # остановка по просьбе агента — прежний срок
CERT_S: Final = 60.0                          # openssl — прежний срок
_ACTIVE: Final = frozenset({"active", "activating", "deactivating", "reloading"})
_HOST_NAME: Final = re.compile(r"[A-Za-z0-9.-]{1,253}")   # та же форма, что у собственного адреса резерва
_LINE_NAME: Final = re.compile(r"in-[0-9a-f]{16}\.line")  # имя файла второй строки — как его даёт запуск
_SHOW: Final = ("LoadState", "ActiveState", "SubState", "Result", "ExecMainStatus")
# systemd хоста — юнитам зоны закрыт: личный сокет менеджера, его varlink, системная шина и initctl дали бы
# запуск любого юнита и любой команды мимо песочницы (под другим именем юнита — и другой класс у core).
# Тот же перечень пишет скрипт зоны в юниты гостя и его резолвера (NO_SYSTEMD в reserve-zone-setup.sh)
NO_SYSTEMD: Final = ("-/run/systemd/private", "-/run/systemd/io.systemd.Manager", "-/run/dbus/system_bus_socket",
                     "-/run/initctl")
# Привилегии процесса открытия: монтирует, запускает и меняет владельцев за него служба хоста и скрипт зоны,
# сеть (провайдер DNS, авторитетные серверы) — обычные сокеты. Самому процессу нужно только читать и писать
# файлы не своего владельца: диск гостя прежнего обслуживания (снимок, журнал данных) принадлежит
# пользователю гостевого экземпляра
OPEN_CAPS: Final = ("CAP_DAC_OVERRIDE", "CAP_DAC_READ_SEARCH")


def sandbox_props(*, base: str, data_dir: str, env_file: str, run_dir: str, var_dir: str, state_dir: str,
                  open_dir: str, memory_mb: int) -> list[str]:
    """Свойства песочницы юнита процесса открытия — одним списком (`-p …`), чтобы
    стенд запускал его ровно так же. Каталоги из ReadWritePaths создаются до
    запуска и помечены «-»: несуществующий путь без «-» роняет юнит (код 226)."""
    pkg = f"{data_dir}/reserve/guest.pkg"
    jrn = f"{data_dir}/reserve/jrn"
    return ["-p", f"MemoryMax={int(memory_mb)}M", "-p", "MemorySwapMax=0", "-p", "LimitCORE=0", "-p", "Nice=5",
            "-p", "PrivateTmp=yes", "-p", "ProtectHome=yes", "-p", "ProtectSystem=strict",
            "-p", "NoNewPrivileges=yes", "-p", "ProtectControlGroups=yes",
            "-p", f"CapabilityBoundingSet={' '.join(OPEN_CAPS)}",
            "-p", "RestrictNamespaces=yes", "-p", "ProtectKernelTunables=yes", "-p", "ProtectKernelModules=yes",
            # сокет core процессу открытия открыт классом `open`: ровно хранилище, клон и юнит гостя;
            # env сервера и systemd хоста — закрыты
            "-p", f"InaccessiblePaths=-{env_file} {' '.join(NO_SYSTEMD)}",
            "-p", f"WorkingDirectory={base}",
            # хранилище гостя, диск гостя и состояние зоны; скрипт зоны (юниты в /etc/systemd, пространство)
            # запускает core; каталог входа — процесс удаляет прочитанный вход и вторую строку
            "-p", f"ReadWritePaths=-{run_dir} -{var_dir} -{state_dir} -{open_dir}",
            # из каталога данных резерва процессу виден только пакет второй стороны и её
            # журнал (сегменты событий и пачки счётчиков под её K) — на чтение: ни база
            # резерва (и её WAL), ни стороны линков, ни копии
            "-p", f"TemporaryFileSystem={data_dir}:ro",
            "-p", f"BindReadOnlyPaths=-{pkg} -{jrn}"]


def exit_code(result: str, status: int) -> int:
    """Код завершения так, как его отдавал запускающему `systemd-run --pipe`:
    итог `success` — 0 (в том числе по SuccessExitStatus), выход с кодом — этот код,
    сигнал — 255, прочее (OOM, срок, отказ запуска) — 1."""
    if result == "success":
        return 0
    if result == "exit-code" and status > 0:
        return min(status, 255)
    if result == "signal":
        return 255
    return 1


def err_tail(text: str) -> str:
    """Хвост stderr для причины: до трёх последних непустых строк через « · », до 200 знаков."""
    lines = text.strip().splitlines()[-TAIL_LINES:]
    return " · ".join(t.strip() for t in lines if t.strip())[:TAIL_MAX]


class Opener:
    def __init__(self, host: Host, *, scripts: str | None, awg_bot: str, open_dir: str, run_dir: str, var_dir: str,
                 state_dir: str, ids: Callable[[], tuple[int, int]], data_dir: str = APP_DATA_DIR,
                 conf_dir: str = APP_CONF_DIR, env_file: str = APP_ENV_FILE) -> None:
        """`scripts` — каталог скриптов поставки (его родитель — каталог установки,
        рабочий каталог процесса); `awg_bot` — установщик поставки, через который
        идёт команда `reserve open`; `open_dir` — каталог core в памяти для входа
        (его родитель — каталог времени работы core: там же запись пути второй
        строки); `ids` — uid и gid пользователя гостевого экземпляра."""
        self._host: Final = host
        self._ids: Final = ids
        self._scripts: Final = scripts
        self._bin: Final = awg_bot
        self._open: Final = open_dir
        self._run: Final = run_dir
        self._var: Final = var_dir
        self._state: Final = state_dir
        self._data: Final = data_dir
        self._conf: Final = conf_dir
        self._env: Final = env_file
        self._lock: Final = threading.Lock()
        self._line: str | None = None             # куда ляжет вторая строка, пока процесс её ждёт
        # запись пути второй строки — рядом с каталогом входа, но не в нём: процессу открытия каталог
        # времени работы core только на чтение, и путь, куда core положит ключ, он не подменит
        self._note_path: Final = posixpath.join(posixpath.dirname(open_dir.rstrip("/")), OPEN_WAIT_NOTE)

    # ── запуск ───────────────────────────────────────────────────────────────
    def start(self, data: str, await_k: bool, pkg_bytes: int, db_bytes: int, rep_bytes: int,
              guard: Callable[[], None] = lambda: None, before: Callable[[], None] = lambda: None,
              cap: Callable[[int], int] = lambda mb: mb) -> None:
        """Под замком: `guard` — первым (гость не работает), его отказ — отказ запуска,
        ничего не тронуто; затем прежний процесс открытия остановлен и его вход убран;
        только потом `before` (хранилище гостя заново пустым): прежний процесс в своём
        пространстве монтирования видит новое хранилище и дописал бы в него файлы
        прежнего пакета. Отказ `before` — отказ запуска. `cap` — верх потолка памяти
        процесса по памяти хоста (размеры снимка берутся с диска гостя)."""
        if self._scripts is None:
            raise ApiError("unavailable", {"why": "scripts"})
        if not self._host.exists(self._bin):
            raise ApiError("failed", {"cmd": "awg-bot", "why": "absent"})
        base = posixpath.dirname(self._scripts.rstrip("/"))
        memory = cap(open_memory_mb(pkg_bytes, db_bytes, rep_bytes))
        with self._lock:
            guard()
            self._line = None
            self._unnote()
            self._clear()
            before()
            for folder in (self._var, self._state, self._open):
                self._dirs(folder)
            err = f"{self._state}/{ERR_NAME}"
            try:
                self._host.write(err, b"", mode=0o600)           # хвост прошлого открытия — не причина этого
                stderr = f"StandardError=append:{err}"
            except (OSError, ApiError) as e:
                log.warning("процесс открытия: %s не создан (%s) — stderr процесса не сохранится", err,
                            errno_word(e) if isinstance(e, OSError) else e.name)
                stderr = "StandardError=null"
            tag = secrets.token_hex(8)
            entry = f"{self._open}/in-{tag}.json"
            line = f"{self._open}/in-{tag}.line" if await_k else None
            self._write(entry, data.encode("utf-8"))
            props = sandbox_props(base=base, data_dir=self._data, env_file=self._env, run_dir=self._run,
                                  var_dir=self._var, state_dir=self._state, open_dir=self._open, memory_mb=memory)
            env = (("AWG_BOT_CONF_DIR", self._conf), ("AWG_BOT_DATA_DIR", self._data), ("AWG_BOT_ENV", "/dev/null"))
            argv = ["systemd-run", "--quiet", "--remain-after-exit", f"--unit={OPEN_UNIT}", *props,
                    "-p", "StandardOutput=null", "-p", stderr, *(f"--setenv={k}={v}" for k, v in env),
                    self._bin, "reserve", "open", "--input", entry, *(["--line", line] if line else [])]
            try:
                done = self._host.run(argv, timeout=SPAWN_S, ok=range(256))
            except ApiError as e:
                self._drop(entry)
                if e.name == "unavailable":                     # systemd-run нет — запасного пути без песочницы нет
                    raise ApiError("failed", {"cmd": "systemd-run", "why": "absent"}) from None
                raise
            if done.code != 0:
                self._drop(entry)
                raise ApiError("failed", {"cmd": "systemd-run", "code": done.code, "tail": tail(done.err or done.out)})
            self._line = line
            if line is not None:
                self._note(line)
        log.info("процесс открытия: юнит %s поставлен (потолок памяти %d МБ%s)", OPEN_UNIT, memory,
                 ", ждёт вторую строку" if await_k else "")

    def send(self, line: str) -> None:
        with self._lock:
            # после перезапуска core памяти о пути нет — он в записи; запись снимается до передачи:
            # вторая строка ложится один раз
            path, self._line = self._line or self._noted(), None
            self._unnote()
            if path is None:
                raise ApiError("denied", {"why": NOT_WAITING})
            if self._read().run != "running":
                raise ApiError("denied", {"why": NOT_RUNNING})
            self._write(path, line.encode("utf-8"))
        log.info("процесс открытия: вторая строка передана")

    def state(self) -> OpenState:
        return self._read()

    def stop(self) -> None:
        with self._lock:
            self._line = None
            self._unnote()
            self._host.run(["systemctl", "stop", OPEN_SERVICE], timeout=STOP_S, ok=range(256))
            self._sweep()

    # ── сертификат вебхука гостя ─────────────────────────────────────────────
    def webhook_cert(self, host: str) -> WebhookCert:
        try:
            ipaddress.ip_address(host)
            san = f"IP:{host}"
        except ValueError:
            if _HOST_NAME.fullmatch(host) is None:
                raise invalid("host", "shape") from None
            san = f"DNS:{host}"
        self._dirs(self._open)
        tag = secrets.token_hex(8)
        tmp_key, tmp_crt = f"{self._open}/cert-{tag}.key", f"{self._open}/cert-{tag}.crt"
        key, crt = f"{self._run}/webhook.key", f"{self._run}/webhook.crt"
        ids = self._ids()
        try:
            done = self._host.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                                   "-nodes", "-keyout", tmp_key, "-out", tmp_crt, "-days", "3650", "-subj", f"/CN={host}",
                                   "-addext", f"subjectAltName={san}"], timeout=CERT_S, ok=range(256))
            if done.code != 0:
                raise ApiError("failed", {"cmd": "openssl", "code": done.code, "tail": tail(done.err or done.out)})
            try:
                key_pem, crt_pem = self._host.read(tmp_key, limit=64 * 1024), self._host.read(tmp_crt, limit=64 * 1024)
            except OSError as e:
                raise ApiError("failed", {"cmd": "openssl", "why": "read", "os": errno_word(e)}) from None
            self._place(key, key_pem, mode=0o600, owner=ids)
            self._place(crt, crt_pem, mode=0o644, owner=ids)  # сертификат — как его клал openssl (umask службы)
        finally:
            self._drop(tmp_key)
            self._drop(tmp_crt)
        log.info("сертификат вебхука гостя на %s выпущен", host)
        return WebhookCert(key, crt)

    # ── хост ─────────────────────────────────────────────────────────────────
    def _read(self) -> OpenState:
        try:
            done = self._host.run(["systemctl", "show", OPEN_SERVICE, *(f"--property={p}" for p in _SHOW)],
                                  timeout=SHOW_S, ok=range(256))
        except ApiError as e:
            raise ApiError("failed", {"cmd": "systemctl", "why": "show", "was": e.name}) from None
        if done.code != 0:
            raise ApiError("failed", {"cmd": "systemctl", "why": "show", "code": done.code})
        got = dict(ln.split("=", 1) for ln in done.out.splitlines() if "=" in ln)
        active, result = got.get("ActiveState", ""), got.get("Result", "")[:32]
        if got.get("LoadState", "") in ("not-found", "") and active in ("inactive", ""):
            return OpenState("none", None, "", "")
        if active in _ACTIVE and got.get("SubState") != "exited":
            return OpenState("running", None, result, "")
        try:
            status = int(got.get("ExecMainStatus") or 0)
        except ValueError:
            status = 0
        return OpenState("exited", exit_code(result, status), result, self._tail())

    def _tail(self) -> str:
        try:
            with self._host.open(f"{self._state}/{ERR_NAME}") as f:
                f.seek(0, os.SEEK_END)
                f.seek(max(0, f.tell() - TAIL_READ))
                raw = f.read(TAIL_READ)
        except (OSError, ApiError):
            return ""
        return err_tail(raw.decode("utf-8", "replace"))

    def _clear(self) -> None:
        """Прежний юнит — прочь: работающий остановить, завершившийся сбросить; входы,
        которые прежний процесс не прочёл, — тоже."""
        try:
            prev: OpenState | None = self._read()
        except ApiError:
            prev = None                                  # не узнать — остановить и сбросить вслепую
        if prev is None or prev.run == "running":
            self._host.run(["systemctl", "stop", OPEN_SERVICE], timeout=PREP_STOP_S, ok=range(256))
        if prev is None or prev.run == "exited":
            self._host.run(["systemctl", "reset-failed", OPEN_SERVICE], timeout=RESET_S, ok=range(256))
        if prev is not None and prev.run == "exited" and prev.result == "success":
            # `--remain-after-exit`: успешно завершившийся юнит «активен» — его снимает только остановка
            self._host.run(["systemctl", "stop", OPEN_SERVICE], timeout=PREP_STOP_S, ok=range(256))
        self._sweep()

    def _note(self, line: str) -> None:
        """Путь второй строки — в запись: core, перезапущенный посреди ожидания
        (падение, правка юнита), отвечает на передачу ключа, пока процесс жив.
        Запись — над каталогом входа, не в нём: путь, который мог бы править
        процесс открытия, стал бы для core адресом записи от root. Каталог над
        ним к этому моменту есть (каталог входа создан до запуска). Не
        записалась — строка в журнал: путь в памяти, до перезапуска core."""
        try:
            self._host.write(self._note_path, line.encode("utf-8"), mode=0o600)
        except (OSError, ApiError) as e:
            log.warning("процесс открытия: путь второй строки не записан (%s) — перезапуск core его потеряет",
                        errno_word(e) if isinstance(e, OSError) else e.name)

    def _noted(self) -> str | None:
        """Путь из записи — только той формы, какую даёт запуск: файл в каталоге входа."""
        try:
            raw = self._host.read(self._note_path, limit=4096).decode("utf-8", "replace").strip()
        except (OSError, ApiError):
            return None
        folder, name = posixpath.split(raw)
        return raw if folder == self._open and _LINE_NAME.fullmatch(name) else None

    def _unnote(self) -> None:
        self._drop(self._note_path)

    def _sweep(self) -> None:
        for name in self._host.names(self._open):
            if name.startswith("in-"):
                self._drop(f"{self._open}/{name}")

    def _dirs(self, path: str) -> None:
        """Каталог с недостающими родителями: последний — 0700, промежуточные —
        0755 (как `os.makedirs`); существующий не трогается."""
        parts = path.rstrip("/").split("/")
        for i in range(2, len(parts) + 1):
            sub = "/".join(parts[:i])
            try:
                self._host.mkdir(sub, mode=0o700 if i == len(parts) else 0o755)
            except OSError as e:
                raise ApiError("failed", {"why": DIR, "path": path, "os": errno_word(e)}) from None

    def _write(self, path: str, data: bytes, *, mode: int = 0o600) -> None:
        try:
            self._host.write(path, data, mode=mode)
        except OSError as e:
            raise ApiError("failed", {"why": "write", "os": errno_word(e)}) from None

    def _place(self, path: str, data: bytes, *, mode: int, owner: tuple[int, int]) -> None:
        """В хранилище гостя — закладкой: каталог его, ссылка на пути не проходит."""
        folder, name = posixpath.split(path)
        try:
            self._host.place(folder, name, data, mode=mode, owner=owner)
        except OSError as e:
            raise ApiError("failed", {"why": "write", "os": errno_word(e)}) from None

    def _drop(self, path: str) -> None:
        try:
            self._host.remove(path)
        except (OSError, ApiError):
            pass

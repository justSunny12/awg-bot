"""opener.py — процесс открытия резерва временным юнитом и сертификат вебхука гостя.

Процесс открытия (`awg-bot reserve open`) — единственный код на резерве, который видит
ключи пакета второй стороны. Агент называет данные: вход (секреты), ждать ли вторую
строку, размеры пакета, базы и снимка. Программу, аргументы, свойства песочницы и
окружение составляет служба хоста:

- вход — файлом 0600 в своём каталоге в памяти (`Paths.open_dir`), имя случайное; процесс
  читает его и удаляет — на постоянный диск секреты не ложатся, в аргументы и журнал не
  идут; вторая строка (конверт с ключом пакета) — файлом рядом, процесс ждёт его
  появления; путь к нему, пока процесс ждёт, служба хоста держит и записью в своём каталоге
  времени работы, рядом с каталогом входа: перезапуск службы хоста, переживший этот
  каталог, путь не теряет, а пересозданный каталог уносит и запись — тогда передача
  отказывает (в новом каталоге входа процесс строку не ждёт); запись уходит вместе с
  ожиданием (передача, остановка, новый запуск);
- юнит — без `--collect` и с `--remain-after-exit`: завершившийся процесс (и с кодом 0)
  остаётся в systemd до следующего запуска — код завершения читается его свойствами и
  после перезапуска агента; перед запуском прежний юнит останавливается и сбрасывается;
- stderr — в файл каталога состояния зоны (каталог службы хоста, 0700; файл 0600, с начала
  каждого запуска; его открывает systemd), stdout — в никуда; хвост служба хоста читает без
  следования ссылкам и только обычным файлом; ход открытия процесс сообщает агенту сам, не
  файлом.

Сертификат вебхука гостя делает служба хоста (`openssl` — только здесь): во временные файлы
своего каталога в памяти, затем в хранилище гостя — закладкой, владелец — пользователь
гостевого экземпляра (каталог его).

Перед запуском хранилище гостя монтируется заново пустым (`before` у `start`): в нём
могли остаться файлы и ссылки прежнего гостя, а процесс открытия заполняет его от root.
Прежний процесс открытия к этому моменту уже остановлен.

Песочница юнита: кроме файловой — без systemd хоста (тот же перечень, что у юнитов гостя),
без каталога части бота, файла адаптера бота (токен — в настройках службы хоста) и файла
секретов агента, без своих пространств имён, без
правки параметров и модулей ядра; из привилегий — только чтение и запись файлов не своего
владельца.
"""
from __future__ import annotations

import ipaddress
import logging
import posixpath
import re
import secrets
import threading
from typing import Callable, Final, Mapping

from awgbot.core.os.host import Host, errno_word, read_failed, scrub, tail, write_failed
from awgbot.core.unit.model import UnitResult
from awgbot.core.zone._res import (AGENT_SECRETS, OPEN_ERR, OPEN_SERVICE, OPEN_UNIT, OPEN_WAIT_NOTE, RESERVE_JRN,
                                   RESERVE_PKG, RUN_DIR, VAR_DIR, WEBHOOK_CRT, WEBHOOK_KEY)
from awgbot.core.zone.model import TAIL_MAX, OpenState, WebhookCert, open_memory_mb
from awgbot.proto.errors import ApiError, invalid

log = logging.getLogger("awgbot.core")

TAIL_LINES: Final = 3
TAIL_READ: Final = 64 * 1024                  # байт конца stderr процесса, из которых берётся хвост
SHOW_S: Final = 4.0                           # свойства юнита: класс «чтение»
PREP_STOP_S: Final = 20.0                     # прежний юнит перед запуском — запуск укладывается в класс «применение»
RESET_S: Final = 10.0
SPAWN_S: Final = 15.0                         # постановка юнита: работы процесса не ждёт
STOP_S: Final = 30.0                          # остановка по просьбе агента
CERT_S: Final = 60.0                          # openssl
PEM_MAX: Final = 64 * 1024
_ACTIVE: Final = frozenset({"active", "activating", "deactivating", "reloading"})
# имя DNS: метки до 63 знаков из латиницы, цифр и дефиса, не с дефиса по краям; всё имя — до 253 знаков
_HOST_NAME: Final = re.compile(r"(?=.{1,253}\Z)(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)*"
                               r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", re.ASCII)
_LINE_NAME: Final = re.compile(r"in-[0-9a-f]{16}\.line")  # имя файла второй строки — как его даёт запуск
_SHOW: Final = ("LoadState", "ActiveState", "SubState", "Result", "ExecMainStatus")
_RESULTS: Final[Mapping[str, UnitResult]] = {r: r for r in ("success", "protocol", "timeout", "exit-code", "signal",
                                                             "core-dump", "watchdog", "start-limit-hit", "resources",
                                                             "oom-kill")}
# systemd хоста — юнитам зоны закрыт: личный сокет менеджера, его varlink, системная шина и initctl дали бы
# запуск любого юнита и любой команды мимо песочницы (под другим именем юнита — и другой класс у службы
# хоста). Тот же перечень пишет скрипт зоны в юниты гостя и его резолвера (NO_SYSTEMD в reserve-zone-setup.sh)
NO_SYSTEMD: Final = ("-/run/systemd/private", "-/run/systemd/io.systemd.Manager", "-/run/dbus/system_bus_socket",
                     "-/run/initctl")
# Привилегии процесса открытия: монтирует, запускает и меняет владельцев за него служба хоста и скрипт зоны,
# сеть (провайдер DNS, авторитетные серверы) — обычные сокеты. Самому процессу нужно только читать и писать
# файлы не своего владельца: диск гостя прежнего обслуживания (снимок, журнал данных) принадлежит
# пользователю гостевого экземпляра
OPEN_CAPS: Final = ("CAP_DAC_OVERRIDE", "CAP_DAC_READ_SEARCH")


def sandbox_props(*, base: str, agent_data: str, agent_conf: str, bot_conf: str, core_conf: str, open_dir: str,
                  memory_mb: int) -> list[str]:
    """Свойства песочницы юнита процесса открытия — одним списком (`-p …`), чтобы
    стенд запускал его ровно так же. Каталоги из ReadWritePaths создаются до
    запуска и помечены «-»: несуществующий путь без «-» роняет юнит (код 226)."""
    pkg = f"{agent_data}/{RESERVE_PKG}"
    jrn = f"{agent_data}/{RESERVE_JRN}"
    hidden = (f"-{bot_conf}", f"-{core_conf}", f"-{agent_conf}/{AGENT_SECRETS}", *NO_SYSTEMD)
    return ["-p", f"MemoryMax={int(memory_mb)}M", "-p", "MemorySwapMax=0", "-p", "LimitCORE=0", "-p", "Nice=5",
            "-p", "PrivateTmp=yes", "-p", "ProtectHome=yes", "-p", "ProtectSystem=strict",
            "-p", "NoNewPrivileges=yes", "-p", "ProtectControlGroups=yes",
            "-p", f"CapabilityBoundingSet={' '.join(OPEN_CAPS)}",
            "-p", "RestrictNamespaces=yes", "-p", "ProtectKernelTunables=yes", "-p", "ProtectKernelModules=yes",
            # сокет службы хоста процессу открытия открыт классом `open`: ровно хранилище, клон и юнит гостя;
            # токен части бота, секреты агента и systemd хоста — закрыты
            "-p", f"InaccessiblePaths={' '.join(hidden)}",
            "-p", f"WorkingDirectory={base}",
            # хранилище и диск гостя; каталог входа — процесс удаляет прочитанный вход и вторую строку
            "-p", f"ReadWritePaths=-{RUN_DIR} -{VAR_DIR} -{open_dir}",
            # из каталога данных агента процессу виден только пакет второй стороны и её
            # журнал (сегменты событий и пачки счётчиков под её K) — на чтение: ни база
            # резерва (и её WAL), ни копии
            "-p", f"TemporaryFileSystem={agent_data}:ro",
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
    """Хвост stderr для причины: до трёх последних непустых строк через « · », без ключей, до 200 знаков."""
    lines = scrub(text).strip().splitlines()[-TAIL_LINES:]
    return " · ".join(t.strip() for t in lines if t.strip())[:TAIL_MAX]


class Opener:
    def __init__(self, host: Host, *, scripts: str | None, awg_bot: str, open_dir: str, state_dir: str,
                 agent_data: str, agent_conf: str, bot_conf: str, core_conf: str,
                 ids: Callable[[], tuple[int, int]]) -> None:
        """`scripts` — каталог скриптов поставки (его родитель — каталог установки,
        рабочий каталог процесса); `awg_bot` — установщик поставки, через который
        идёт команда `reserve open`; `open_dir` — каталог службы хоста в памяти для входа
        (его родитель — каталог времени работы службы хоста: там же запись пути второй
        строки); `state_dir` — каталог состояния зоны (службы хоста: туда ложится stderr
        процесса); каталоги частей агента и бота и настроек службы хоста — для песочницы;
        `ids` — uid и gid пользователя гостевого экземпляра."""
        self._host: Final = host
        self._ids: Final = ids
        self._scripts: Final = scripts
        self._bin: Final = awg_bot
        self._open: Final = open_dir.rstrip("/")
        self._data: Final = agent_data.rstrip("/")
        self._conf: Final = agent_conf.rstrip("/")
        self._bot: Final = bot_conf.rstrip("/")
        self._core_conf: Final = core_conf.rstrip("/")
        self._state: Final = state_dir.rstrip("/")
        self._lock: Final = threading.Lock()
        self._line: str | None = None             # куда ляжет вторая строка, пока процесс её ждёт
        # запись пути второй строки — рядом с каталогом входа, но не в нём: процессу открытия каталог
        # времени работы службы хоста только на чтение, и путь, куда она положит ключ, он не подменит
        self._note_path: Final = posixpath.join(posixpath.dirname(self._open), OPEN_WAIT_NOTE)

    # ── запуск ───────────────────────────────────────────────────────────────
    def start(self, data: str, await_k: bool, pkg_bytes: int, db_bytes: int, rep_bytes: int, *,
              guard: Callable[[], None], before: Callable[[], None], cap: Callable[[int], int]) -> None:
        """Под замком: `guard` — первым (гость не работает), его отказ — отказ запуска,
        ничего не тронуто; затем прежний процесс открытия остановлен и его вход убран;
        только потом `before` (хранилище гостя заново пустым): прежний процесс в своём
        пространстве монтирования видит новое хранилище и дописал бы в него файлы
        прежнего пакета. Отказ `before` — отказ запуска. `cap` — верх потолка памяти
        процесса по памяти хоста (размеры снимка берутся с диска гостя)."""
        if self._scripts is None:
            raise ApiError("unavailable", {"why": "scripts"})
        if not self._host.exists(self._bin):
            raise ApiError("failed", {"why": "spawn", "program": "awg-bot", "detail": "absent"})
        base = posixpath.dirname(self._scripts.rstrip("/"))
        memory = cap(open_memory_mb(pkg_bytes, db_bytes, rep_bytes))
        with self._lock:
            guard()
            self._line = None
            self._unnote()
            self._clear()
            before()
            for folder in (VAR_DIR, self._state, self._open):
                self._dirs(folder)
            err = f"{self._state}/{OPEN_ERR}"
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
            props = sandbox_props(base=base, agent_data=self._data, agent_conf=self._conf, bot_conf=self._bot,
                                  core_conf=self._core_conf, open_dir=self._open, memory_mb=memory)
            env = (("AWG_BOT_CONF_DIR", self._conf), ("AWG_BOT_DATA_DIR", self._data), ("AWG_BOT_ENV", "/dev/null"))
            argv = ["systemd-run", "--quiet", "--remain-after-exit", f"--unit={OPEN_UNIT}", *props,
                    "-p", "StandardOutput=null", "-p", stderr, *(f"--setenv={k}={v}" for k, v in env),
                    self._bin, "reserve", "open", "--input", entry, *(["--line", line] if line else [])]
            try:
                done = self._host.run(argv, timeout=SPAWN_S, ok=range(256))
            except ApiError as e:
                self._drop(entry)
                if e.name == "unavailable":                     # systemd-run нет — запасного пути без песочницы нет
                    raise ApiError("failed", {"why": "spawn", "program": "systemd-run", "detail": "absent"}) from None
                raise
            if done.code != 0:
                self._drop(entry)
                raise ApiError("failed", {"why": "spawn", "program": "systemd-run", "code": done.code,
                                          "detail": tail(done.err or done.out)})
            self._line = line
            if line is not None:
                self._note(line)
        log.info("процесс открытия: юнит %s поставлен (потолок памяти %d МБ%s)", OPEN_UNIT, memory,
                 ", ждёт вторую строку" if await_k else "")

    def send(self, line: str) -> None:
        with self._lock:
            # после перезапуска службы хоста памяти о пути нет — он в записи; запись снимается до
            # передачи: вторая строка ложится один раз
            path, self._line = self._line or self._noted(), None
            self._unnote()
            if path is None:
                raise ApiError("denied", {"why": "not_waiting"})
            if self._read().run != "running":
                raise ApiError("denied", {"why": "not_running"})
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
        if "%" in host:                                  # адрес с областью (`fe80::1%…`) — не адрес сертификата
            raise invalid("host", "shape")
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
        key, crt = f"{RUN_DIR}/{WEBHOOK_KEY}", f"{RUN_DIR}/{WEBHOOK_CRT}"
        ids = self._ids()
        try:
            done = self._host.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                                   "-nodes", "-keyout", tmp_key, "-out", tmp_crt, "-days", "3650", "-subj", f"/CN={host}",
                                   "-addext", f"subjectAltName={san}"], timeout=CERT_S, ok=range(256))
            if done.code != 0:
                raise ApiError("failed", {"why": "spawn", "program": "openssl", "code": done.code,
                                          "detail": tail(done.err or done.out)})
            try:
                key_pem, crt_pem = self._host.read(tmp_key, limit=PEM_MAX), self._host.read(tmp_crt, limit=PEM_MAX)
            except OSError as e:
                raise read_failed(tmp_key, e) from None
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
        except ApiError as e:                            # systemd не ответил: «не узнать» — не «не работает»
            raise ApiError("failed", {"why": "show", "program": "systemctl", "detail": e.name}) from None
        if done.code != 0:
            raise ApiError("failed", {"why": "show", "program": "systemctl", "code": done.code,
                                      "detail": tail(done.err or done.out)})
        got = dict(ln.split("=", 1) for ln in done.out.splitlines() if "=" in ln)
        active, result = got.get("ActiveState", ""), _RESULTS.get(got.get("Result", ""), "")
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
            raw = self._host.tail_in(self._state, OPEN_ERR, TAIL_READ)
        except (OSError, ApiError, ValueError):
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
        """Путь второй строки — в запись: служба хоста, перезапущенная посреди ожидания
        (падение, правка юнита), отвечает на передачу ключа, пока процесс жив. Запись —
        над каталогом входа, не в нём: путь, который мог бы править процесс открытия,
        стал бы для службы хоста адресом записи от root. Каталог над ним к этому моменту
        есть (каталог входа создан до запуска). Не записалась — строка в журнал: путь в
        памяти, до перезапуска службы хоста."""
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
                raise ApiError("failed", {"why": "dir", "path": path, "detail": errno_word(e)}) from None

    def _write(self, path: str, data: bytes, *, mode: int = 0o600) -> None:
        try:
            self._host.write(path, data, mode=mode)
        except OSError as e:
            raise write_failed(path, e) from None

    def _place(self, path: str, data: bytes, *, mode: int, owner: tuple[int, int]) -> None:
        """В хранилище гостя — закладкой: каталог его, ссылка на пути не проходит."""
        folder, name = posixpath.split(path)
        try:
            self._host.place(folder, name, data, mode=mode, owner=owner)
        except OSError as e:
            raise write_failed(path, e) from None

    def _drop(self, path: str) -> None:
        try:
            self._host.remove(path)
        except (OSError, ApiError):
            pass

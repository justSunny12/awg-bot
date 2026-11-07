"""Общее для тестов агента, которые правят юнит обвязки: юнит — файл
подставного хоста core (`core_inproc` из tests/conftest.py, класс `_Unit`),
`systemctl show / restart / daemon-reload` юнита — ответы того же хоста, и
ответ systemctl в старом виде (`_cp`).

Строки окружения юнита агент читает и правит только через core (`unit.env`,
`unit.env_put`, `unit.state`, `unit.restart`): если агент сам позовёт
`systemctl` про юнит обвязки или `daemon-reload`, подставной `subprocess`
агента бросит ошибку — это ошибка теста, а не сценарий."""
from __future__ import annotations

import subprocess
import threading
import types
from pathlib import Path

from awgbot.common import config
from awgbot.core.os.host import Done
from awgbot.core.unit import ops as unit_ops
from awgbot.infra import gwguard, systemd
from awgbot.util import gwlink
from tests.corekit import SCRIPTS, File

UNIT_TEXT = """[Unit]
Description=awg-bot: линк до сервера AWG и изоляция пользователей (шлюз)
After=network-online.target awg-quick@awg0.service
Wants=network-online.target awg-quick@awg0.service

[Service]
Type=oneshot
RemainAfterExit=yes
# Подсеть вшита: app.yaml на шлюзе нет, смена подсети = новый бандл с ВПС.
Environment=CLIENT_SUBNET=10.8.1.0/24
Environment=LINK_IF=awglink
Environment="ADMIN_IPS=10.8.1.2"
Environment=GATEWAY_PUBKEY=AAAAPUBKEY=
Environment=GATEWAY_PREV_PUBKEY=
Environment=LAN_MODE=1
Environment="LAN_SUBNETS=192.168.68.0/24"
Environment=RESOLVER=10.9.1.1
Environment="PEER_LAN_NETS="
Environment=LINK_CHANNEL_PORT=8787
EnvironmentFile=-/etc/awg-gw/firewall.env
ExecStart=/usr/local/sbin/routing-gw-setup.sh --apply /etc/amnezia/amneziawg/awglink.conf
Restart=on-failure
RestartSec=10

[Install]
WantedBy=multi-user.target
"""

GW_UNIT = unit_ops.GW_UNIT
UNIT_FILE = f"{unit_ops.UNIT_DIR}/{GW_UNIT}"          # юнит обвязки на хосте core
SD_SHOW = ("systemctl", "show", GW_UNIT)
SD_RESTART = ("systemctl", "restart", GW_UNIT)
SD_RELOAD = ("systemctl", "daemon-reload")


SETUP = SCRIPTS + "routing-gw-setup.sh"               # скрипт обвязки шлюза: его запускает core из каталога поставки


class SetupRun:
    """Прогон скрипта обвязки у core, каким его видит подставной хост: режим
    (`--link-apply`, `--uplink`, …), argv целиком, окружение ровно то, что
    передал core, и текст конфига из временного файла core в момент прогона
    (`None` — режим без файла или файла нет)."""

    def __init__(self, argv, env, text):
        self.argv = list(argv)
        self.mode = self.argv[1] if len(self.argv) > 1 else ""
        self.path = self.argv[2] if len(self.argv) > 2 else ""
        self.env = dict(env)
        self.text = text


def on_setup(host, fn):
    """Отвечать на скрипт обвязки у core функцией `fn(run: SetupRun) -> (код, вывод)`.

    Файл конфига core кладёт во временный файл своего каталога состояния и
    убирает после прогона — текст читается здесь, пока прогон идёт; окружение
    — из журнала хоста (шаг запуска записан до ответа)."""
    def answer(argv, stdin):
        env = host.events[-1].env
        text = None
        if len(argv) > 2 and argv[2] in host.files:
            text = host.files[argv[2]].data.decode("utf-8")
        rc, out = fn(SetupRun(argv, env, text))
        return Done(rc, out.decode("utf-8", "replace") if isinstance(out, bytes) else out, "")
    host.on((SETUP,), answer)


def gw_lock(local):
    """Замок обвязки шлюза у core в том же процессе (`ApplyLock`). Его часы
    переводятся на `time.monotonic` по имени: тест, подменивший часы (`_Clock`),
    ждёт замок подставным временем — иначе ожидание шло бы настоящими
    секундами при мгновенном `sleep`."""
    import time
    op = local.core.dispatcher.ops["link.gw_uplink_begin"]
    lock = op.fn.__self__._gw._lock
    lock._clock = lambda: time.monotonic()
    return lock


def _cp(rc=0, out=b"", err=b""):
    return subprocess.CompletedProcess([], rc, stdout=out, stderr=err)


def _done(outcome):
    """Исход для подставного хоста core: `CompletedProcess` прежних тестов —
    в `Done`, исключение (`ApiError` хоста) — как есть."""
    if isinstance(outcome, BaseException):
        raise outcome
    if isinstance(outcome, subprocess.CompletedProcess):
        def _t(b):
            return b.decode("utf-8", "replace") if isinstance(b, bytes) else (b or "")
        return Done(outcome.returncode, _t(outcome.stdout), _t(outcome.stderr))
    return outcome


class _Unit:
    """Шлюз для этих тестов: юнит обвязки — файл хоста core, systemctl — его ответы.

    `restart` — чем отвечает `systemctl restart` юнита: список исходов по
    порядку вызовов (последний повторяется); исход — CompletedProcess, `Done`
    или исключение хоста (`ApiError`). `reload` — так же для `daemon-reload`.
    `active` — ActiveState в ответе `systemctl show`. `started_with` — с каким
    окружением юнит стартовал при каждом рестарте (что увидел скрипт обвязки).
    `calls` — systemctl, который отдал core, и подставные команды агента, по
    порядку. `stray` — systemctl юнита обвязки, позванный агентом мимо core.
    """

    def __init__(self, tmp_path, monkeypatch, text: str | None = UNIT_TEXT):
        from awgbot.infra import coreclient
        from tests.corekit import LocalCore
        local = coreclient._caller
        assert isinstance(local, LocalCore), "юнит обвязки ждёт core в том же процессе (фикстура core_inproc)"
        self.core = local
        self.host = local.host
        # наличие юнита агент пока смотрит сам (plumbing_installed): отметка рядом
        self.marker = tmp_path / config.GW_UNIT
        self.calls: list[list[str]] = []
        self.stray: list[list[str]] = []
        self.restart: list = [_cp(0)]
        self.reload: list = [_cp(0)]                   # исходы `systemctl daemon-reload`
        self.active = "active"
        self.started_with: list[dict] = []
        self.gate: threading.Event | None = None      # держать рестарт, пока не отпустят
        self.in_restart = threading.Event()
        self.host.on(SD_SHOW, self._sd_show)
        self.host.on(SD_RESTART, self._sd_restart)
        self.host.on(SD_RELOAD, self._sd_reload)
        if text is not None:
            self.put(text)
        target = f"/etc/systemd/system/{config.GW_UNIT}"
        real_path = Path

        def _path(p, *rest):
            return self.marker if str(p) == target and not rest else real_path(p, *rest)

        monkeypatch.setattr(gwguard, "Path", _path)
        fake = types.SimpleNamespace(run=self._run, CompletedProcess=subprocess.CompletedProcess,
                                     SubprocessError=subprocess.SubprocessError,
                                     TimeoutExpired=subprocess.TimeoutExpired)
        monkeypatch.setattr(gwguard, "subprocess", fake)
        monkeypatch.setattr(systemd, "subprocess", fake)

    # ── юнит на хосте core ───────────────────────────────────────────────────
    def put(self, text: str, mode: int = 0o600) -> None:
        """Положить юнит (как генератор обвязки), мимо журнала хоста."""
        self.host.files[UNIT_FILE] = File(text.encode("utf-8"), mode)
        self.marker.write_text("юнит лежит на хосте core\n", encoding="utf-8")

    def remove(self) -> None:
        self.host.files.pop(UNIT_FILE, None)
        self.marker.unlink(missing_ok=True)

    def text(self) -> str:
        f = self.host.files.get(UNIT_FILE)
        return "" if f is None else f.data.decode("utf-8")

    def mode(self) -> int:
        return self.host.files[UNIT_FILE].mode

    def lines(self) -> dict[str, str]:
        """Строки `Environment=` юнита {ключ: значение} — как их видит systemd
        (в кавычках и без — одно и то же)."""
        return {ln.key: ln.value for ln in unit_ops.env_lines(self.text())}

    def writes(self) -> list[bytes]:
        """Что core записывал в юнит, по порядку."""
        return [e.data for e in self.host.events if e.kind == "write" and e.path == UNIT_FILE]

    # ── systemctl на хосте core ──────────────────────────────────────────────
    def _sd_show(self, argv, stdin):
        self.calls.append(list(argv))
        return Done(0, f"ActiveState={self.active}\nUnitFileState=enabled\nResult=success\n", "")

    def _sd_restart(self, argv, stdin):
        self.calls.append(list(argv))
        have = self.lines()
        self.started_with.append({k: have.get(k, "") for k in gwlink.BUNDLE_KEYS})
        self.in_restart.set()
        if self.gate is not None:
            self.gate.wait(5)
        outcome = self.restart[min(self.restarts, len(self.restart)) - 1]
        return _done(outcome)

    def _sd_reload(self, argv, stdin):
        self.calls.append(list(argv))
        n = len([c for c in self.calls if c[:2] == ["systemctl", "daemon-reload"]])
        return _done(self.reload[min(n, len(self.reload)) - 1])

    # ── subprocess агента ────────────────────────────────────────────────────
    def _run(self, argv, **kw):
        argv = list(argv)
        if argv[:1] == ["systemctl"] and (GW_UNIT in argv or "daemon-reload" in argv):
            self.stray.append(argv)
            raise AssertionError(f"агент сам зовёт systemctl юнита обвязки мимо core: {argv}")
        return _cp(0)

    @property
    def restarts(self) -> int:
        return len([c for c in self.calls if c[:2] == ["systemctl", "restart"]])

    def env(self) -> dict:
        return {k: gwguard.unit_env(k) for k in gwlink.BUNDLE_KEYS}

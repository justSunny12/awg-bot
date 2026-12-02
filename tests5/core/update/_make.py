"""Догадки тестов модуля `update` — всё, чего договор не называет, а тестам нужно, в одном месте.

Договор называет команды установщика (`awg-bot update`, `__update_guard --alive`,
`__update_commit`, `__update_revert [--check]`, `__prev_data_sweep`, `restore --yes <копия>`),
то, что установка и её служебные команды идут временным юнитом без ожидания итога, а
`revert_ready` и `prev_sweep` — обычным запуском с ожиданием; коды отказов. Как поставлен
временный юнит, где лежат ключи поставки, файл архива и отметка замка установки — закрытое
службы хоста. Тесты поэтому сверяют вызовы подставных программ по смыслу (какая программа,
какие слова команды установщика, есть ли путь архива), а не по флагам.

Догадки (сверить на стыке):
- установщик — `/usr/local/bin/awg-bot` (умолчание `AWG_CORE_AWG_BOT`), подставная программа на
  его месте; временный юнит — запуск `systemd-run`, в чьих аргументах есть путь установщика,
  за ним — слова команды (`update <архив>`, `__update_commit`, …); шаг набора `hold` доходит
  до установщика строкой в аргументах `systemd-run` (окружение юнита — его флагами);
- ключи подписи стенда служба хоста берёт из каталога, названного переменной окружения
  `KEYS_ENV` (путь хоста под подставным корнем; при корне `/` такая настройка — отказ старта);
  не назван — ключи установленной поставки (`awgbot/core/keys/*.pub`, настоящие), а подписывать
  тесты вправе только тестовым семенем;
- установленный выпуск — `awgbot.proto.release.VERSION` (выпуск кода, на котором работает
  служба хоста);
- архив выпуска — tar.gz с `awgbot/__version__.py` (форма `core/verify.py`); подпись —
  JSON `core/verify.py` (поля `v`, `key`, `version`, `sha256`, `sig`);
- замок установки держит живой процесс, чей номер записан в `<состояние службы хоста>/update-running`
  (так его кладёт установщик: `update_lock`); служба хоста узнаёт «жив ли» по `/proc/<номер>`
  корня; номер в тестах — живой процесс теста (жив и для `kill(pid, 0)`), мёртвый — номер
  дождавшегося конца дочернего процесса;
- каталог резервных копий — `<данные агента>/backups` (реестр: `/var/lib/awg-bot/backups/*`).
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
from typing import Any

from nacl.signing import SigningKey

from awgbot.core import verify
from awgbot.proto.release import VERSION

from tests5.kit.core import models
from tests5.kit.core.system import AGENT_DATA, CORE_STATE, FakeSystem

INSTALLER = "/usr/local/bin/awg-bot"
SPAWN = "systemd-run"
KEYS_ENV = "AWG_CORE_KEYS"                     # каталог ключей подписи стенда (путь хоста под корнем)
KEYS_DIR = "/opt/awg-bot/awgbot/core/keys"     # где тест кладёт ключи «поставки» под корнем
MARK = f"{CORE_STATE}/update-running"
BACKUPS = f"{AGENT_DATA}/backups"

# семена тестовых ключей подписи (не ключи выпусков: собраны в коде)
MAIN_SEED = bytes([0x11]) * 32
SPARE_SEED = bytes([0x22]) * 32
STRANGER_SEED = bytes([0x33]) * 32
SEEDS = {"main": MAIN_SEED, "spare": SPARE_SEED}
INSTALLED = VERSION


# ── версии ───────────────────────────────────────────────────────────────────
def _digits(v: str) -> list[int]:
    return [int(x) for x in v.split(".")]


def older(v: str = INSTALLED) -> str:
    """Выпуск на ступень старше: последняя ненулевая цифра на единицу меньше, хвост — 9."""
    d = _digits(v)
    for i in range(len(d) - 1, -1, -1):
        if d[i] > 0:
            d[i] -= 1
            d[i + 1:] = [9] * (len(d) - i - 1)
            return ".".join(map(str, d))
    raise ValueError(f"старше {v} выпуска нет")


def newer(v: str = INSTALLED) -> str:
    d = _digits(v)
    d[-1] += 1
    return ".".join(map(str, d))


def hotfix(v: str = INSTALLED) -> str:
    """Тот же выпуск с четвёртой цифрой: новее установленного X.Y.Z."""
    return v + ".1" if len(_digits(v)) == 3 else newer(v)


# ── архив и подпись ──────────────────────────────────────────────────────────
def archive(version: str | None = None, *, extra: bytes = b"", version_file: bool = True) -> bytes:
    """Архив поставки: `awgbot/__version__.py` с `version` (нет — новее установленного)."""
    version = version or newer()
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        members: list[tuple[str, bytes]] = [("./awg-bot.sh", b"#!/bin/bash\n" + extra), ("./awgbot/__init__.py", b"")]
        if version_file:
            members.append(("./awgbot/__version__.py", f'__version__ = "{version}"\n'.encode()))
        for path, data in members:
            info = tarfile.TarInfo(path)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def pub_line(seed: bytes) -> str:
    return base64.b64encode(bytes(SigningKey(seed).verify_key)).decode("ascii") + "\n"


def sign(data: bytes, seed: bytes = MAIN_SEED, *, version: str | None = None, sha256: str | None = None,
         **over: Any) -> str:
    """Подпись архива тестовым семенем (форма `core/verify.py`): `version`/`sha256` — что
    подписано (нет — что в архиве); `over` — поля поверх подписанного (подделка)."""
    key = SigningKey(seed)
    if version is None:
        version = verify.archive_version(io.BytesIO(data))
    sha256 = sha256 or sha(data)
    doc: dict[str, Any] = {"v": 1, "key": verify.key_id(bytes(key.verify_key)), "version": version, "sha256": sha256,
                           "sig": base64.b64encode(key.sign(verify.message(version, sha256)).signature).decode()}
    doc.update(over)
    return json.dumps(doc, separators=(",", ":")) + "\n"


def tool_sign(data: bytes, folder: str, role: str = "main", tmp: Any = None) -> str:
    """Подпись инструментом выпуска (`tools/release_sign.py`) тестовым семенем окружением
    (`AWG_RELEASE_SEED`, связка ключей закрыта)."""
    from tools import release_sign
    path = os.path.join(tmp, "awg-bot.tgz")
    with open(path, "wb") as f:
        f.write(data)
    old = os.environ.get(release_sign.SEED_ENV)
    os.environ[release_sign.SEED_ENV] = base64.b64encode(SEEDS[role]).decode()
    try:
        from pathlib import Path
        return release_sign.sign(Path(path), role, Path(folder)).decode("ascii")
    finally:
        if old is None:
            os.environ.pop(release_sign.SEED_ENV, None)
        else:
            os.environ[release_sign.SEED_ENV] = old


# ── хост ─────────────────────────────────────────────────────────────────────
def delivery(system: FakeSystem, env: dict[str, str], roles: tuple[str, ...] = ("main", "spare"),
             broken: str | None = None) -> str:
    """Каталог ключей поставки под корнем с тестовыми открытыми ключами ролей `roles`
    (`broken` — роль, чей файл испорчен); каталог служба хоста получает окружением."""
    folder = system.dir(KEYS_DIR)
    for role in ("main", "spare"):
        system.remove(f"{KEYS_DIR}/{role}.pub")
    for role in roles:
        system.file(f"{KEYS_DIR}/{role}.pub", "не ключ\n" if role == broken else pub_line(SEEDS[role]))
    env[KEYS_ENV] = KEYS_DIR
    return str(folder)


TAKES = "tests5.core.update._make:takes_lock"
LOCKING = ("update", "__update_revert", "restore")     # команды установщика, что берут замок установки


def takes_lock(args: list[str], stdin: bytes, state: dict[str, str]) -> tuple[str, str, int]:
    """Обработчик подставного `systemd-run`: установщик в юните первым делом берёт замок
    установки — отметка с живым номером процесса (`state["pid"]`, его `/proc` под корнем).
    Служебные команды без замка (`__update_commit`, `__update_guard`) отметки не пишут."""
    words = [args[i + 1] for i, a in enumerate(args[:-1]) if a.endswith(INSTALLER)]
    if words and words[0] in LOCKING:
        os.makedirs(state["proc"], exist_ok=True)
        tmp = state["mark"] + ".tmp"
        with open(tmp, "w", encoding="ascii") as f:
            f.write(f"{state['pid']}\n")
        os.replace(tmp, state["mark"])
    return "", "", 0


def takes_lock_state(system: FakeSystem) -> dict[str, str]:
    pid = os.getpid()
    return {"pid": str(pid), "mark": str(system.path(MARK)), "proc": str(system.path(f"/proc/{pid}"))}


def installer(system: FakeSystem) -> None:
    """Установщик на хосте (подставная программа на его пути) и `systemd-run`, чей юнит
    установки, отката и восстановления сразу берёт замок установки (`takes_lock`): служба хоста
    отвечает на них, только увидев замок. Замок держится до `finished`."""
    system.program_at(INSTALLER, "awg-bot")
    system.install(SPAWN)
    system.dir(CORE_STATE)
    system.program(SPAWN, handler=TAKES, state=takes_lock_state(system))


def gated(system: FakeSystem, gate: str) -> None:
    """`systemd-run` ждёт ворот `gate`, затем юнит берёт замок установки, как в `installer`."""
    system.program(SPAWN, gate=gate, handler=TAKES, state=takes_lock_state(system))


def finished(system: FakeSystem) -> None:
    """Установщик в юните закончил: замок установки свободен."""
    system.remove(MARK)


def no_installer(system: FakeSystem) -> None:
    system.remove(INSTALLER)


def spawns(system: FakeSystem) -> list[Any]:
    """Запуски временных юнитов установщика (`systemd-run` с путём установщика)."""
    return [c for c in system.calls(SPAWN) if any(system.logical(a) == INSTALLER for a in c.args)]


def command(system: FakeSystem, call: Any) -> tuple[str, ...]:
    """Слова команды установщика в запуске временного юнита — всё после его пути."""
    args = list(call.args)
    for i, a in enumerate(args):
        if system.logical(a) == INSTALLER:
            return tuple(args[i + 1:])
    raise AssertionError(f"в запуске {call.argv} нет установщика")


def files_holding(system: FakeSystem, *blobs: bytes) -> list[str]:
    """Файлы корня, чьё содержимое — один из `blobs` (поиск архива и подписи)."""
    return sorted(p for p, data in system.tree("/").items() if data in blobs)


def live_installer(system: FakeSystem) -> int:
    """Замок установки держит живой процесс: номер — в отметке, процесс — в `/proc`."""
    pid = os.getpid()
    models.process(system, pid, exe="/usr/bin/bash", uid=0, name="bash")
    system.file(f"/proc/{pid}/cmdline", f"/bin/bash\0{INSTALLER}\0update\0".encode())
    system.file(MARK, f"{pid}\n")
    return pid


def dead_pid() -> int:
    """Номер процесса, которого уже нет (дочерний, дождались конца)."""
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    return p.pid


def backup(system: FakeSystem, name: str = "restore-pending.tgz.enc", *, plan: bool = True) -> str:
    """Копия, приготовленная агентом к восстановлению, и план рядом с её ключом (другой файл служба хоста
    не берёт)."""
    path = f"{BACKUPS}/{name}"
    system.file(path, b"DUMMY backup\n", 0o600)
    if plan:
        system.file(f"{BACKUPS}/restore-pending.plan.json", '{"copy_key": "DUMMY"}', 0o600)
    return path

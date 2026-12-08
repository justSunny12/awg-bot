"""Обвязка тестов входа слияния копии: живая база и база копии сервера, подготовленная копия под одноразовым
ключом с планом рядом, вход в процессе теста."""
from __future__ import annotations

import base64
import dataclasses
import io
import json
import tarfile
from pathlib import Path
from typing import Any, Callable

import pytest

from awgbot.agent import restore as entry
from awgbot.agent import roles
from awgbot.agent.backups import _crypto, merging as bk, plan as _plan
from awgbot.agent.backups._archive import DB_NAME
from awgbot.agent.backups._label import NAME as LABEL, SCHEMA
from awgbot.agent.backups._restore import PLAN_KEY
from awgbot.agent.backups.build import COPIES
from awgbot.agent.kernel import state
from awgbot.agent.kernel.wholedb import copy_out, open_ro
from awgbot.agent.kernel.wiring import Built
from awgbot.agent.main import DB_FILE, Settings
from awgbot.proto import release
from tests5.kit.clock import FakeClock
from tests5.kit.db import kernel_db

CREATED = "2026-01-10T12:00:00+03:00"


def tar(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


class Rig:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.data, self.etc = tmp / "data", tmp / "etc"
        (self.etc / "agent").mkdir(parents=True)
        (self.data / COPIES).mkdir(parents=True)
        self.live = self.data / DB_FILE
        # сокет агента — коротким путём от рабочего каталога (фикстура переходит в `tmp`): длина пути сокета
        # ограничена ядром, и длинный путь вход судил бы как «не узнать» — агент работает
        self.conf = Settings(role="server", sock="a.sock", core_sock=str(tmp / "absent.sock"),
                             data=self.data, etc=self.etc, bot_uid=None, sock_gid=None)
        self.clock = FakeClock()
        kernel = self._started(self.live, "live-boot")
        copy_out(kernel, tmp / "same.db")
        kernel.close()
        self._started(tmp / "other.db", "copy-boot").close()
        self.key = _crypto.new_key()

    def _started(self, path: Path, boot: str) -> Any:
        """База сервера после первого старта: служебный профиль заведён своим шагом старта."""
        kernel = kernel_db(path, roles.defs("server"))
        with kernel.tx(immediate=True):
            state.put(kernel.conn(), "host_boot_id", boot)
        for step in entry.assemble(self.conf, kernel, self.clock.clock).of("users").starts:
            if step.name == "users.service_profile":
                step.run()
        return kernel

    def prepare(self, *, same: bool = True, extra: dict[str, bytes] | None = None,
                tweak: Callable[[dict[str, Any]], None] | None = None) -> bytes:
        """Копия, как её кладёт подготовка запуска: архив под одноразовым ключом и файл плана с ключом."""
        db_path = self.tmp / ("same.db" if same else "other.db")
        with open_ro(db_path) as db:
            line = db.state("db_line")
        label = {"schema": SCHEMA, "version": "5.0.0", "db_line": line, "created_at": CREATED, "gateways": []}
        plain = tar({LABEL: json.dumps(label).encode(), DB_NAME: db_path.read_bytes(), **(extra or {})})
        doc = _plan.plan(label, str(db_path), str(self.live), prints={}, now=self.clock.now()).to_dict()
        doc[PLAN_KEY] = base64.b64encode(self.key).decode()
        if tweak is not None:
            tweak(doc)
        self.plan = json.dumps(doc).encode()
        return _crypto.seal(plain, self.key)

    def run(self, raw: bytes, out: Any = None) -> tuple[int, bytes, str]:
        """Вход, как его зовёт сценарий: копия и план — содержимым дескрипторов."""
        out, err = out if out is not None else io.BytesIO(), io.StringIO()
        rc = entry.run(self.conf, raw, self.plan, out, err, self.clock.clock)
        return rc, (out.getvalue() if isinstance(out, io.BytesIO) else b""), err.getvalue()

    def news(self) -> list[str]:
        return sorted(str(p.relative_to(self.tmp)) for p in self.tmp.rglob("*" + bk.SUFFIX))

    def tree(self) -> dict[str, tuple[int, int]]:
        """Файлы живых каталогов, кроме результата и спутников журнала живой базы: указатель журнала читатель
        SQLite отмечает сам (байты базы сверяет отдельный тест)."""
        return {str(p.relative_to(self.tmp)): (p.stat().st_mtime_ns, p.stat().st_size)
                for root in (self.data, self.etc) for p in root.rglob("*")
                if not p.name.endswith((bk.SUFFIX, "-shm", "-wal"))}


@pytest.fixture
def rig(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Rig:
    monkeypatch.setattr(release, "VERSION", "5.0.0")
    monkeypatch.chdir(tmp_path)
    return Rig(tmp_path)


def steps(monkeypatch: pytest.MonkeyPatch, *steps: Built[object]) -> None:
    real = entry.assemble

    def assemble(conf: Any, kernel: Any, clock: Any) -> roles.Assembled:
        got = real(conf, kernel, clock)
        return dataclasses.replace(got, modules=(*got.modules, *steps))
    monkeypatch.setattr(entry, "assemble", assemble)


def refusal(err: str) -> dict[str, Any]:
    got: dict[str, Any] = json.loads(err.strip().splitlines()[-1])
    assert set(got) == {"code", "detail"}
    return got


def members(out: bytes) -> dict[str, bytes]:
    with tarfile.open(fileobj=io.BytesIO(out)) as tar:
        names = tar.getnames()
        got = {n: tar.extractfile(n).read() for n in names}       # type: ignore[union-attr]
    assert names[-1] == bk.MERGE, "итог слияния — не последний член архива"
    return got

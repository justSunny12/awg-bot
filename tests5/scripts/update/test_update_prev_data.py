"""awg-bot.sh: снимок данных перед переходом через версию совместимости и
возврат на прежнюю версию (install/lib/rollback.sh).

Обновление с версии ниже COMPAT_FLOOR нового кода раньше было дорогой в одну
сторону: сторож не взводился, удержание набора снималось, откат набора
отказывал. Теперь вторая половина обновления первым делом кладёт в
`$INSTALL_DIR/.prev-data` базу, каталог настроек и юниты (meta — версии, время,
sha256 каждого файла), и с этим снимком назад ведут сторож, откат набора и
команда `awg-bot rollback` (после фиксации — 7 дней или до следующего
обновления).

Цена ошибки: снимок, снятый после переписи юнитов или не целиком, — откат на
данные, которых прежний код не прочтёт; откат кода без данных — то же самое;
`rollback` без согласия человека — молчаливая потеря всего, что случилось
после обновления. Скрипт настоящий целиком (обвязка — tests/unit/test_update_guard.py),
время не ждём: срок проверяется правкой отметки в meta.
"""
from __future__ import annotations

import hashlib
import io
import os
import pty
import re
import subprocess
import tarfile
import time
from pathlib import Path

import pytest

from tests5.kit.shell import flat, put_core_env
from tests5.scripts.update.test_update_guard import _Host, _exe, _tree

pytestmark = pytest.mark.unit

OLD, NEW = "5.0.0", "5.1.0"
OLD_UNIT = "[Unit]\nDescription=DUMMY old unit\n"
SKIP = (".venvs", ".prev-data", ".prev-code", ".hold-code", ".release", "venv")


def _files(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*"))
            if p.is_file() and not p.is_symlink()}


class _Cross(_Host):
    """Установка после первой половины обновления 5.0.0 → 5.1.0 (версия
    совместимости нового кода — 5.1.0): база с хвостами -wal/-shm, секреты в env,
    юнит прежней версии. Шаги новой версии переписывают юнит бота, ставят юнит
    core, которого у прежней не было, и досеивают настройки."""

    def __init__(self, tmp: Path, *, new: str = NEW, prev: str = OLD, floor: str = NEW):
        super().__init__(tmp, new=new, prev=prev, floor=floor)
        _tree(self.inst / ".prev-code", prev, "4.0.0", "old")       # у прежнего кода своя, более низкая граница
        # юнит core — вне каталога настроек: тот уходит в снимок целиком
        self.units = tmp / "units"; self.units.mkdir()
        self.unit, self.core_unit = tmp / "awg-bot.service", self.units / "awg-core.service"
        src, n = re.subn(r'^CORE_UNIT_PATH="[^"]*"', f'CORE_UNIT_PATH="{self.core_unit}"',
                         self.script.read_text(encoding="utf-8"), count=1, flags=re.M)
        assert n == 1
        self.script.write_text(src, encoding="utf-8")
        for stray in sorted((self.etc / "systemd").rglob("*"), reverse=True):
            stray.rmdir()
        (self.etc / "systemd").rmdir()
        (self.data / "bot.db").write_bytes(b"DUMMY old database")
        (self.data / "bot.db-wal").write_bytes(b"DUMMY old wal")
        (self.data / "bot.db-shm").write_bytes(b"DUMMY old shm")
        env = self.etc / "core" / "bot.env"; env.write_text("DUMMY=token\n", encoding="utf-8"); env.chmod(0o600)
        (self.etc / "awg.state").write_text("AWG_GENERATION_APPLIED=2\n", encoding="utf-8")
        self.unit.write_text(OLD_UNIT, encoding="utf-8")
        (self.env_new / "bin").mkdir()
        _exe(self.env_new / "bin" / "python", "#!/bin/sh\nexit 1\n")   # есть, но ничего не умеет: и письмо в чат, и проверка подписи — мимо
        _exe(self.bin / "chown", "#!/bin/sh\nexit 0\n")
        with (tmp / "hook.sh").open("a", encoding="utf-8") as f:
            f.write('install_unit() { echo "DUMMY new unit" > "$UNIT_PATH"; echo "DUMMY core unit" > "$CORE_UNIT_PATH"; '
                    'echo "install_unit" >> "$CALLS"; }\n'
                    'seed_conf() { echo "seeded: by new" > "$AGENT_CONF/new.yaml"; }\n')
        self.before = self.state(self.inst / ".prev-code", self.env_old)
        self.snap = self.inst / ".prev-data"

    def run(self, *args: str, hold: bool | str = False, typed: str | None = None,
            env: dict | None = None, pass_fds: tuple[int, ...] = (), **kw) -> subprocess.CompletedProcess:
        """Как у обвязки сторожа, плюс свои переменные и ввод человека: `typed` —
        строка, набранная в терминале (stdin — псевдотерминал); без неё терминала нет."""
        full = {"PATH": f"{self.bin}:/usr/bin:/bin:/usr/sbin:/sbin", "CALLS": str(self.calls),
                "RUN_RC": str(kw.get("run_rc", 0)), "TIMER_RC": str(kw.get("timer_rc", 3)),
                "CORE_RC": str(kw.get("core_rc", 3)), "AWG_UPDATE_PREV": str(self.inst / ".prev-code"),
                "HOME": str(self.tmp), **(env or {})}
        if hold:
            full["AWG_UPDATE_HOLD"] = hold if isinstance(hold, str) else "1"
        cmd = ["bash", str(self.script), *args]
        if typed is None:
            return subprocess.run(cmd, capture_output=True, text=True, timeout=60, env=full, stdin=subprocess.DEVNULL,
                                  pass_fds=pass_fds)
        master, slave = pty.openpty()
        try:
            os.write(master, (typed + "\n").encode())           # ввод ждёт в терминале до запуска
            return subprocess.run(cmd, capture_output=True, text=True, timeout=60, env=full, stdin=slave, pass_fds=pass_fds)
        finally:
            os.close(master); os.close(slave)

    def state(self, code: Path | None = None, venv: Path | None = None) -> dict:
        """Всё, что откат обязан вернуть байт в байт: код, окружение, настройки, база, юниты."""
        code = code or self.inst
        return {
            "code": {k: v for k, v in _files(code).items() if not k.startswith(SKIP)},
            "venv": venv or self.venv(),
            "etc": _files(self.etc),
            "etc_modes": {str(p.relative_to(self.etc)): p.stat().st_mode & 0o777 for p in sorted(self.etc.rglob("*"))},
            "db": {p.name: p.read_bytes() for p in sorted(self.data.glob("*.db*"))},
            "unit": self.unit.read_bytes() if self.unit.exists() else None,
            "core_unit": self.core_unit.read_bytes() if self.core_unit.exists() else None,
        }

    def live(self) -> None:
        """Новая версия поработала: база переписана, настройки и секреты изменены."""
        (self.data / "bot.db").write_bytes(b"DUMMY migrated database")
        (self.data / "bot.db-wal").write_bytes(b"DUMMY new wal, longer")
        (self.data / "bot.db-journal").write_bytes(b"DUMMY")
        (self.etc / "core" / "bot.env").write_text("DUMMY=token\nNEW_KEY=DUMMY\n", encoding="utf-8")
        self.app.write_text('format: 3\n', encoding="utf-8")

    def meta(self) -> dict:
        out: dict = {"SHA": {}}
        for ln in (self.snap / "meta").read_text(encoding="utf-8").splitlines():
            key, _, val = ln.partition("=")
            if key == "SHA":
                digest, _, name = val.partition(" ")
                out["SHA"][name] = digest
            else:
                out[key] = val
        return out

    def sealed(self) -> "_Cross":
        """Обновление прошло и зафиксировано отметкой жизни; новая версия поработала."""
        self.post_update()
        self.mark(self.new)
        self.guard("--alive")
        self.live()
        return self

    def age(self, days: float) -> None:
        """Фиксация была `days` суток назад."""
        path = self.snap / "meta"
        text = re.sub(r"^DONE=\d+$", f"DONE={int(time.time() - days * 86400)}", path.read_text(encoding="utf-8"), flags=re.M)
        path.write_text(text, encoding="utf-8")


# ── снимок ──────────────────────────────────────────────────────────────────

def test_crossing_the_floor_takes_the_snapshot_before_anything_is_rewritten(tmp_path):
    host = _Cross(tmp_path)
    r = host.post_update()
    snap = host.snap
    assert snap.stat().st_mode & 0o777 == 0o700 and (snap / "meta").stat().st_mode & 0o777 == 0o600
    assert {p.name: p.read_bytes() for p in (snap / "db").iterdir()} == host.before["db"]
    assert _files(snap / "etc") == host.before["etc"], "настройки в снимке — уже с досевом новой версии"
    assert (snap / "etc" / "core" / "bot.env").stat().st_mode & 0o777 == 0o600
    # юнит бота — прежний (снят до install_unit); юнита core у прежней версии не было
    assert {p.name: p.read_text(encoding="utf-8") for p in (snap / "units").iterdir()} == {"awg-bot.service": OLD_UNIT}
    meta = host.meta()
    assert (meta["PREV"], meta["VERSION"]) == (OLD, NEW) and abs(int(meta["AT"]) - time.time()) < 3600
    assert "DONE" not in meta and not (snap / "code").exists(), "снимок запечатан до фиксации обновления"
    listed = {str(p.relative_to(snap)) for p in snap.rglob("*") if p.is_file()} - {"meta"}
    assert set(meta["SHA"]) == listed, "sha256 записан не для каждого файла снимка"
    for name, digest in meta["SHA"].items():
        assert hashlib.sha256((snap / name).read_bytes()).hexdigest() == digest, name
    # новая версия после снимка сделала своё
    assert host.unit.read_text(encoding="utf-8") == "DUMMY new unit\n" and (host.conf / "new.yaml").exists()
    assert (f"v{NEW} несовместима назад с v{OLD}: сохраняю снимок данных в {snap} — откат только командой "
            "awg-bot rollback, изменения после обновления при откате теряются") in r.stderr
    assert f"снимок данных v{OLD} сохранён: {snap}" in r.stdout


def test_with_the_snapshot_the_guard_is_armed_and_the_old_code_waits(tmp_path):
    host = _Cross(tmp_path)
    r = host.post_update()
    run = [c for c in host.log() if c.startswith("systemd-run")]
    assert len(run) == 1 and run[0].endswith("__update_guard"), host.log()
    assert host.log().index(run[0]) < host.log().index("systemctl start awg-bot")
    assert (host.data / "update-guard").exists() and (host.inst / ".prev-code" / "whose").read_text() == "old"
    assert host.env_old.is_dir() and "сторож посмотрит через 10 минут" in r.stdout


def test_an_update_inside_the_line_takes_no_snapshot(tmp_path):
    host = _Cross(tmp_path, new="5.0.1", prev="5.0.0", floor="5.0.0")
    r = host.post_update()
    assert not host.snap.exists() and "снимок данных" not in r.stdout + r.stderr


def test_a_wipe_takes_no_snapshot_of_the_data_it_deletes(tmp_path):
    host = _Cross(tmp_path)
    r = host.run("__post_update", "1")
    assert r.returncode == 1 and "запусти: sudo awg-bot reconfigure" in r.stderr
    assert not host.snap.exists() and not (host.data / "bot.db").exists()


@pytest.mark.parametrize("how", ["space", "copy"])
def test_a_refused_snapshot_cancels_the_update_before_anything_is_rewritten(tmp_path, how):
    """Нет места или копирование отказало: прежние код и окружение на месте,
    сервис поднят, юниты и настройки новой версией не тронуты."""
    host = _Cross(tmp_path)
    if how == "space":
        _exe(host.bin / "df", "#!/bin/sh\necho 'Filesystem 1024-blocks Used Available Capacity Mounted on'\n"
                              "echo '/dev/DUMMY 100000 99000 1000 99% /'\n")
        words = f"для снимка данных не хватает места в {host.inst}: нужно"
    else:
        _exe(host.bin / "cp", '#!/bin/sh\nfor a in "$@"; do case "$a" in *.prev-data*) exit 1 ;; esac; done\nexec /bin/cp "$@"\n')
        words = "снимок данных не снят (копирование отказало) — обновление отменено, возвращаю прежнюю версию"
    r = host.run("__post_update", "0")
    assert r.returncode == 1 and words in r.stderr, r.stdout + r.stderr
    if how == "space":
        assert "свободно 0 МБ — обновление отменено, возвращаю прежнюю версию" in r.stderr
    assert not host.snap.exists(), "недоснятый снимок остался"
    assert "install_unit" not in host.log(), "шаги новой версии начались без снимка"
    assert host.state() == host.before
    assert host.log()[-2:] == ["systemctl start awg-agent", "systemctl start awg-bot"] and not (host.data / "update-guard").exists()


def test_a_failure_after_the_snapshot_brings_back_units_and_settings_too(tmp_path):
    """Отказ шага после снимка (проверка конфигурации): юнит уже переписан,
    настройки досеяны — ловушка возвращает и их, снимок больше не нужен."""
    host = _Cross(tmp_path)
    with (tmp_path / "hook.sh").open("a", encoding="utf-8") as f:
        f.write('ensure_host_autostart() { echo "DUMMY: broken" >> "$AGENT_CONF/network.yaml"; die "DUMMY: шаг отказал"; }\n')
    r = host.run("__post_update", "0")
    assert r.returncode == 1 and "install_unit" in host.log()
    assert host.state() == host.before
    assert not host.snap.exists()
    log = host.log()
    assert "systemctl disable awg-core.service" in log and "systemctl daemon-reload" in log
    assert log[-1] == "systemctl start awg-bot"


# ── сторож ──────────────────────────────────────────────────────────────────

def test_without_a_mark_the_guard_brings_back_the_data_too(tmp_path):
    host = _Cross(tmp_path)
    host.post_update()
    host.live()
    r = host.guard()
    assert host.state() == host.before, "откат сторожем вернул не всё"
    assert not host.snap.exists() and not (host.inst / ".prev-code").exists() and not host.env_new.exists()
    log = host.log()
    assert log.index("systemctl stop awg-bot") < log.index("systemctl daemon-reload") < log.index("systemctl start awg-bot")
    assert "systemctl disable awg-core.service" in log
    assert (host.data / "update-rolled-back").exists()
    assert f"данные и юниты v{OLD} возвращены из снимка" in r.stdout


def test_a_spoiled_snapshot_keeps_the_new_version_in_place(tmp_path):
    """Прежний код без своих данных не возвращается: снимок не сошёлся с meta —
    сервис не останавливается, новая версия остаётся."""
    host = _Cross(tmp_path)
    host.post_update()
    (host.snap / "db" / "bot.db").write_bytes(b"DUMMY spoiled")
    host.calls.write_text("", encoding="utf-8")
    r = host.run("__update_guard")
    assert r.returncode == 1 and "db/bot.db) — откат невозможен, новая версия оставлена" in r.stderr, r.stderr
    assert host.whose() == "new" and host.venv() == host.env_new and host.log() == []


def test_the_mark_seals_the_snapshot_with_the_old_code_and_env(tmp_path):
    host = _Cross(tmp_path)
    host.sealed()
    assert (host.snap / "code" / "whose").read_text(encoding="utf-8") == "old"
    assert not (host.inst / ".prev-code").exists()
    meta = host.meta()
    assert meta["ENV"] == str(host.env_old) and abs(int(meta["DONE"]) - time.time()) < 3600
    assert host.env_old.is_dir(), "прежнее окружение снято — возвращаться было бы не на что"
    assert host.whose() == "new" and not (host.data / "update-guard").exists()


def test_without_systemd_run_the_snapshot_is_sealed_at_once(tmp_path):
    host = _Cross(tmp_path)
    host.post_update(run_rc=1)
    assert (host.snap / "code" / "whose").read_text(encoding="utf-8") == "old" and host.env_old.is_dir()


# ── удержание и откат набора ────────────────────────────────────────────────

def _held(tmp_path) -> _Cross:
    host = _Cross(tmp_path)
    host.post_update(hold=True)
    host.mark(host.new)
    host.guard("--alive")
    host.live()
    return host


def test_the_hold_of_a_set_keeps_the_snapshot(tmp_path):
    host = _held(tmp_path)
    assert (host.inst / ".hold-code" / "whose").read_text(encoding="utf-8") == "old"
    assert (host.snap / "meta").exists() and not (host.snap / "code").exists()
    assert host.run("__update_revert", "--check").returncode == 0, "откат набора через версию совместимости отказан при снимке"


def test_reverting_the_set_brings_back_the_data_too(tmp_path):
    host = _held(tmp_path)
    host.calls.write_text("", encoding="utf-8")
    r = host.run("__update_revert")
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.state() == host.before
    assert not host.snap.exists() and not (host.inst / ".hold-code").exists() and not (host.rootdir / "update-hold").exists()
    assert host.log()[-2:] == ["systemctl start awg-agent", "systemctl start awg-bot"]


def test_reverting_a_step_not_yet_alive_brings_back_the_data_too(tmp_path):
    host = _Cross(tmp_path)
    host.post_update(hold=True)
    host.live()
    assert host.run("__update_revert").returncode == 0
    assert host.state() == host.before and not host.snap.exists()


def test_without_the_snapshot_the_set_cannot_go_below_the_floor(tmp_path):
    host = _held(tmp_path)
    import shutil
    shutil.rmtree(host.snap)
    assert host.run("__update_revert", "--check").returncode == 2
    assert host.run("__update_revert").returncode == 2 and host.whose() == "new"


def test_a_spoiled_snapshot_refuses_the_revert_of_the_set(tmp_path):
    host = _held(tmp_path)
    (host.snap / "etc" / "core" / "bot.env").write_text("DUMMY spoiled\n", encoding="utf-8")
    r = host.run("__update_revert")
    assert r.returncode == 1 and "etc/core/bot.env) — откат набора не выполнен" in r.stderr
    assert host.whose() == "new" and (host.inst / ".hold-code").is_dir()


def test_committing_the_set_seals_the_snapshot_with_the_held_code(tmp_path):
    host = _held(tmp_path)
    assert host.run("__update_commit").returncode == 0
    assert (host.snap / "code" / "whose").read_text(encoding="utf-8") == "old"
    assert not (host.inst / ".hold-code").exists() and not (host.rootdir / "update-hold").exists()
    assert host.meta()["ENV"] == str(host.env_old) and host.env_old.is_dir()


def _next(host: _Cross, version: str) -> None:
    """Первая половина следующего обновления: нынешний код — в .prev-code, на его месте — поставка `version`."""
    import shutil
    shutil.rmtree(host.inst / ".prev-code", ignore_errors=True)
    _tree(host.inst / ".prev-code", host.new, host.floor, "new")
    _tree(host.inst, version, host.floor, "third")
    env3 = host.inst / ".venvs" / "C"; env3.mkdir()
    (host.inst / "venv").unlink(); (host.inst / "venv").symlink_to(env3)
    (host.inst / ".venvs" / ".prev").write_text(f"{host.env_new}\n", encoding="utf-8")


def test_the_next_step_of_the_same_set_keeps_the_snapshot_of_the_first_old_one(tmp_path):
    host = _held(tmp_path)
    _next(host, "5.1.1")
    r = host.run("__post_update", "0", hold=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.meta()["PREV"] == OLD and (host.inst / ".hold-code" / "whose").read_text(encoding="utf-8") == "old"
    assert f"снимок данных v{OLD} остаётся при удержании набора" in r.stdout
    host.mark("5.1.1")
    host.guard("--alive")
    assert host.run("__update_revert").returncode == 0
    assert host.state() == host.before, "откат набора из второй ступени вернул не первое прежнее"


# ── rollback ────────────────────────────────────────────────────────────────

def test_rollback_with_the_typed_word_brings_everything_back(tmp_path):
    host = _Cross(tmp_path).sealed()
    host.calls.write_text("", encoding="utf-8")
    r = host.run("rollback", typed="rollback")
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.state() == host.before, "после rollback состояние не прежнее"
    assert not host.snap.exists() and not host.env_new.exists() and not (host.inst / ".prev-code").exists()
    assert re.search(rf"возвращаю v{re.escape(OLD)} и данные на момент обновления \(\d\d\.\d\d(?:\.\d\d)? \d\d:\d\d\) — всё, что "
                     r"изменилось после \(новые профили, сроки, трафик, настройки\), пропадёт", r.stderr), r.stderr
    assert f"готово: службы прежней версии v{OLD} запущены" in r.stdout
    log = host.log()
    assert log.index("systemctl stop awg-bot") < log.index("systemctl daemon-reload") < log.index("systemctl start awg-bot")
    assert not (host.rootdir / "update-running").exists()


def test_rollback_before_the_update_is_committed_uses_the_guarded_code(tmp_path):
    host = _Cross(tmp_path)
    host.post_update()
    host.live()
    r = host.run("rollback", typed="rollback")
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.state() == host.before and not (host.data / "update-guard").exists()


@pytest.mark.parametrize("typed, words", [
    ("yes", "слово не совпало — откат отменён, ничего не менялось"),
    ("", "слово не совпало — откат отменён, ничего не менялось"),
    (None, "откат — только из терминала: подтвердить некому (stdin не терминал). Ничего не менялось"),
], ids=["wrong-word", "enter", "no-terminal"])
def test_rollback_without_the_word_of_a_human_changes_nothing(tmp_path, typed, words):
    host = _Cross(tmp_path).sealed()
    was = host.state()
    host.calls.write_text("", encoding="utf-8")
    r = host.run("rollback", typed=typed)
    assert r.returncode == 1 and words in r.stderr, r.stdout + r.stderr
    assert host.state() == was and host.log() == [] and (host.snap / "code").is_dir()


def test_rollback_takes_no_flag_instead_of_the_word(tmp_path):
    host = _Cross(tmp_path).sealed()
    r = host.run("rollback", "--yes", typed="rollback")
    assert r.returncode == 1 and "usage: awg-bot rollback | awg-bot rollback --forget" in r.stderr and host.whose() == "new"


def test_rollback_without_a_snapshot_says_so(tmp_path):
    host = _Cross(tmp_path, new="5.0.1", prev="5.0.0", floor="5.0.0")
    host.post_update()
    r = host.run("rollback", typed="rollback")
    assert r.returncode == 1 and host.whose() == "new"
    assert ("снимка данных прежней версии нет — возвращаться некуда. Снимок делает обновление через версию "
            "совместимости или с переделкой базы данных; хранится он 7 дней после обновления или до следующего "
            "обновления") in r.stderr


def test_rollback_refuses_a_spoiled_snapshot_before_touching_the_service(tmp_path):
    host = _Cross(tmp_path).sealed()
    (host.snap / "db" / "bot.db-wal").unlink()
    host.calls.write_text("", encoding="utf-8")
    r = host.run("rollback", typed="rollback")
    assert r.returncode == 1 and "db/bot.db-wal) — откат отменён, ничего не менялось" in r.stderr
    assert host.whose() == "new" and host.log() == []


def test_forget_removes_the_snapshot_and_the_way_back(tmp_path):
    host = _Cross(tmp_path).sealed()
    r = host.run("rollback", "--forget", typed="forget")
    assert r.returncode == 0 and f"снимок данных v{OLD} убран — вернуться на v{OLD} больше нельзя" in r.stdout
    assert not host.snap.exists() and not host.env_old.exists(), "прежнее окружение осталось без снимка"
    assert host.whose() == "new" and host.venv() == host.env_new
    assert host.run("rollback", typed="rollback").returncode == 1
    r = host.run("rollback", "--forget")
    assert r.returncode == 1 and "снимка данных прежней версии нет — убирать нечего" in r.stderr


def test_forget_is_refused_while_the_update_is_not_committed(tmp_path):
    host = _Cross(tmp_path)
    host.post_update()
    r = host.run("rollback", "--forget")
    assert r.returncode == 1 and "обновление ещё не зафиксировано" in r.stderr and (host.snap / "meta").exists()


# ── срок ────────────────────────────────────────────────────────────────────

def test_the_sweep_drops_the_snapshot_after_seven_days_only(tmp_path):
    host = _Cross(tmp_path)
    assert host.run("__prev_data_sweep").stdout == "none\n"
    host.post_update()
    assert host.run("__prev_data_sweep").stdout == f"pending {OLD}\n" and host.snap.exists()
    host.mark(host.new); host.guard("--alive")
    host.age(6.9)
    until = int(host.meta()["DONE"]) + 7 * 86400
    r = host.run("__prev_data_sweep")
    assert (r.returncode, r.stdout) == (0, f"kept {OLD} {until}\n") and (host.snap / "code").is_dir()
    host.age(7.1)
    r = host.run("__prev_data_sweep")
    assert (r.returncode, r.stdout) == (0, f"dropped {OLD}\n"), r.stdout + r.stderr
    assert not host.snap.exists() and not host.env_old.exists() and host.whose() == "new"
    assert not (host.rootdir / "update-running").exists()
    assert host.run("__prev_data_sweep").stdout == "none\n"


def test_rollback_checks_the_term_itself(tmp_path):
    """Такт мог не дойти до уборки: снимок старше срока rollback не применяет."""
    host = _Cross(tmp_path).sealed()
    host.age(8)
    host.calls.write_text("", encoding="utf-8")
    r = host.run("rollback", typed="rollback")
    assert r.returncode == 1 and f"снимок данных v{OLD} старше 7 дней — убран, вернуться на v{OLD} больше нельзя" in r.stderr
    assert not host.snap.exists() and host.whose() == "new" and host.log() == []


def test_the_next_update_drops_the_snapshot(tmp_path):
    host = _Cross(tmp_path).sealed()
    _next(host, "5.1.1")
    r = host.run("__post_update", "0")
    assert r.returncode == 0, r.stdout + r.stderr
    assert not host.snap.exists() and f"снимок данных v{OLD} убран: новое обновление" in r.stdout
    # окружение прежней версии держал только снимок: уходит с фиксацией этого обновления
    host.mark("5.1.1")
    host.guard("--alive")
    assert not host.env_old.exists() and host.venv().name == "C"


# ── ручное понижение ────────────────────────────────────────────────────────

def _archive(path: Path, version: str) -> Path:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, raw in (("awg-bot/awgbot/__main__.py", b""),
                          ("awg-bot/awgbot/__version__.py", f'__version__ = "{version}"\n'.encode())):
            ti = tarfile.TarInfo(name); ti.size = len(raw); tar.addfile(ti, io.BytesIO(raw))
    path.write_bytes(buf.getvalue())
    return path


@pytest.mark.parametrize("snapshot", [True, False])
def test_an_archive_below_the_floor_points_to_rollback(tmp_path, snapshot):
    host = _Cross(tmp_path).sealed()
    if not snapshot:
        assert host.run("rollback", "--forget", typed="forget").returncode == 0
    host.calls.write_text("", encoding="utf-8")
    r = host.run("update", str(_archive(tmp_path / "old.tgz", OLD)), env={"AWG_UPDATE_KEEP": "1", "TMPDIR": str(tmp_path)})
    assert r.returncode == 1, r.stdout + r.stderr
    if snapshot:
        assert re.search(rf"откат ниже {re.escape(NEW)} невозможен: путь назад — awg-bot rollback "
                         rf"\(снимок данных v{re.escape(OLD)} от \d\d\.\d\d(?:\.\d\d)? \d\d:\d\d\)", r.stderr), r.stderr
    else:
        assert (f"откат ниже {NEW} невозможен: путь назад — awg-bot rollback, а снимка данных прежней версии здесь "
                "нет — остаётся чистая установка") in r.stderr, r.stderr
    assert host.whose() == "new" and not [c for c in host.log() if c.startswith("systemctl stop")]


# ── архив выпуска для набора шлюза ──────────────────────────────────────────

def _pair(folder: Path, body: bytes = b"DUMMY archive", sig: bytes | None = b"DUMMY signature") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    tgz = folder / "awg-bot.tgz"; tgz.write_bytes(body)
    if sig is not None:
        (folder / "awg-bot.tgz.sig").write_bytes(sig)
    return tgz


def test_the_second_half_keeps_the_archive_and_its_accepted_signature(tmp_path):
    host = _Cross(tmp_path, new="5.0.1", prev="5.0.0", floor="5.0.0")
    tgz = _pair(tmp_path / "dl")
    r = host.run("__post_update", "0", env={"AWG_UPDATE_TGZ": str(tgz), "AWG_UPDATE_SIG": "1"})
    assert r.returncode == 0, r.stdout + r.stderr
    rel = host.inst / ".release"
    assert rel.stat().st_mode & 0o777 == 0o700
    assert {p.name: p.read_bytes() for p in rel.iterdir()} == {
        "awg-bot.tgz": b"DUMMY archive", "awg-bot.tgz.sig": b"DUMMY signature", "version": b"5.0.1\n"}
    assert all(p.stat().st_mode & 0o077 == 0 for p in rel.iterdir())
    assert f"архив выпуска с подписью сохранён для набора шлюза: {rel}" in r.stdout
    # следующее обновление без принятой подписи: пара заменяется, прежняя подпись не остаётся
    _next(host, "5.0.2")
    tgz = _pair(tmp_path / "dl2", b"DUMMY next archive")
    r = host.run("__post_update", "0", env={"AWG_UPDATE_TGZ": str(tgz), "AWG_UPDATE_SIG": "0"})
    assert r.returncode == 0, r.stdout + r.stderr
    assert {p.name: p.read_bytes() for p in rel.iterdir()} == {"awg-bot.tgz": b"DUMMY next archive", "version": b"5.0.2\n"}


def test_without_the_archive_the_old_pair_is_dropped_and_a_gateway_keeps_none(tmp_path):
    host = _Cross(tmp_path, new="5.0.1", prev="5.0.0", floor="5.0.0")
    _pair(host.inst / ".release")
    assert host.run("__post_update", "0").returncode == 0
    assert not (host.inst / ".release").exists(), "пара прежней версии осталась"
    put_core_env(host.etc, "gateway")
    tgz = _pair(tmp_path / "dl")
    assert host.run("__post_update", "0", env={"AWG_UPDATE_TGZ": str(tgz), "AWG_UPDATE_SIG": "1"}).returncode == 0
    assert not (host.inst / ".release").exists()


def test_a_rollback_of_the_code_drops_the_pair_of_the_version_it_removed(tmp_path):
    host = _Cross(tmp_path, new="5.0.1", prev="5.0.0", floor="5.0.0")
    tgz = _pair(tmp_path / "dl")
    assert host.run("__post_update", "0", env={"AWG_UPDATE_TGZ": str(tgz), "AWG_UPDATE_SIG": "1"}).returncode == 0
    host.guard()                                           # отметки нет — откат на 5.0.0
    assert host.whose() == "old" and not (host.inst / ".release").exists()


def test_the_first_half_hands_the_archive_and_the_signature_mark_over():
    src = flat()
    body = src[src.index("cmd_update() {"):src.index("INSTALLED_DIGEST_FILE=")]
    assert 'export AWG_UPDATE_TGZ="$tgz" AWG_UPDATE_SIG="${SIG_KEPT:-0}"' in body
    assert body.index("export AWG_UPDATE_TGZ") < body.index('exec "$INSTALL_DIR/awg-bot.sh" __post_update')
    gate = src[src.index("update_signature_gate() {"):src.index("cmd_update() {")]
    assert gate.count("SIG_KEPT=1") == 2 and gate.index("update_stdin_tty ||") > gate.rindex("SIG_KEPT=1"), \
        "подпись помечается принятой и на пути без подписи"


@pytest.mark.parametrize("name", [".prev-data", ".release"])
def test_code_swaps_leave_the_snapshot_and_the_pair_alone(name):
    """Подмена и возврат кода двигают всё содержимое каталога установки, кроме
    перечисленного: снимок и пара выпуска — не код."""
    src = flat()
    moves = re.findall(r'find "\$INSTALL_DIR" -mindepth 1 -maxdepth 1 [^\n]*\\\n[^\n]*', src)
    assert len(moves) == 1, moves                           # update
    assert f"! -name {name}" in moves[0], moves[0]
    # возврат кода — переименованиями по шагам: перечень хранимых имён у ухода нынешнего и прихода прежнего
    body = src[src.index("restore_prev_code() {"):src.index("sbin_copies() {")]
    kept = re.findall(r'case "\$n" in ([^)]*)\) continue', body)
    assert len(kept) == 2, kept
    for names in kept:
        assert name in names.split("|"), names


# ── отметка работающего установщика ─────────────────────────────────────────

@pytest.mark.parametrize("args, source", [
    (("__update_revert", "--check"), True), (("__update_revert", "--check"), False),
    (("__prev_data_sweep",), True), (("__prev_data_sweep",), False),
    # запуск службы хоста отметку при свободном замке снимает: её pid — от установщика, оборванного вместе с
    # хостом (test_update_plan.py)
    (("__update_guard",), False), (("__update_guard", "--alive"), False),
    (("__update_commit",), False),
], ids=lambda v: " ".join(v) if isinstance(v, tuple) else ("with-source" if v else "nothing-to-do"))
def test_asking_commands_leave_the_mark_of_a_running_updater(tmp_path, args, source):
    """`__update_revert --check` только спрашивает (и когда откатываться есть на
    что), сторож без состояния и фиксация без удержания ничего не делают: замка
    они не брали — pid работающего установщика в update-running не их, и снимать
    его нельзя."""
    host = _Cross(tmp_path)
    if source:
        host.post_update(hold=True)
    mark = host.rootdir / "update-running"
    mark.write_text("4242\n", encoding="utf-8")
    r = host.run(*args)
    assert r.returncode in (0, 2), r.stdout + r.stderr
    assert mark.exists() and mark.read_text(encoding="utf-8") == "4242\n", "отметка чужого установщика снята"


def test_a_revert_that_did_the_work_clears_its_own_mark(tmp_path):
    host = _Cross(tmp_path)
    host.post_update(hold=True)
    assert host.run("__update_revert").returncode == 0
    assert not (host.rootdir / "update-running").exists()

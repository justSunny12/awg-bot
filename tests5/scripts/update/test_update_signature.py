"""
`awg-bot update <архив>` и подпись выпуска: архив принимает код УСТАНОВЛЕННОЙ
поставки (`awgbot/core/verify.py`, ключи `awgbot/core/keys/*.pub`) — до
распаковки и до остановки сервиса. Ключей или модуля проверки в установке нет —
отказ, как у непроверенной подписи; иначе — подпись рядом с архивом (`<архив>.sig`),
отметка службы хоста (`AWG_BOT_SIGNED` + `AWG_BOT_VERIFIED_SHA256`) или явное
`--unsigned` с набранным номером версии в терминале.

Прогоняется настоящая cmd_update из awg-bot.sh до остановки сервиса: подставной
systemctl на `stop` завершает прогон. Проверяет подпись настоящий verify.py,
скопированный в подставную установку; ключи теста — на лету, подписывает
`tools/release_sign.py` (семя — окружением AWG_RELEASE_SEED). Терминал у
`--unsigned` — настоящий псевдотерминал: ввод лежит в нём до запуска, таймеров нет.
"""
from __future__ import annotations

import base64
import hashlib
import io
import os
import pty
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest
from nacl.signing import SigningKey

from tests5.kit.shell import flat
from tests5.kit.shell import tmp_env
from tests5.scripts.update.test_cli_script import _extract_func
from tools import release_sign

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[3]
FUNCS = ("locate_tgz", "compat_floor", "tree_version", "version_lt",
         "update_stdin_tty", "release_verify_run", "release_describe", "release_key_note",
         "update_signature_gate", "journal_line", "update_first_exit", "update_work_drop", "agent_mark_put", "parts_stop", "cmd_update")
VERSION = "5.0.1"


def _release(path: Path, version: str = VERSION, salt: bytes = b"") -> str:
    """Архив поставки (состав — как у выпуска: корень `./`); ответ — его sha256."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, raw in (("./awgbot/__main__.py", salt), ("./awg-bot.sh", b"#!/bin/bash\n"),
                          ("./awgbot/__version__.py", f'__version__ = "{version}"\n'.encode())):
            ti = tarfile.TarInfo(name); ti.size = len(raw); tar.addfile(ti, io.BytesIO(raw))
    path.write_bytes(buf.getvalue())
    return hashlib.sha256(buf.getvalue()).hexdigest()


class Stage:
    """Подставная установка: каталог кода, verify.py, ключи и окружение Python."""

    def __init__(self, tmp_path: Path, *, keys: bool = True, module: bool = True, venv: bool = True) -> None:
        self.tmp = tmp_path
        self.inst = tmp_path / "opt"
        self.core = self.inst / "awgbot" / "core"
        self.core.mkdir(parents=True)
        (self.core / "compat.py").write_text('COMPAT_FLOOR = "3.4.0"\n', encoding="utf-8")
        (self.inst / "awgbot" / "__version__.py").write_text('__version__ = "5.0.0"\n', encoding="utf-8")
        self.main, self.spare = SigningKey.generate(), SigningKey.generate()
        if module:
            shutil.copy(ROOT / "awgbot" / "core" / "verify.py", self.core / "verify.py")
        if keys:
            self.write_keys(self.core / "keys")
        if venv:
            py = self.inst / "venv" / "bin" / "python"
            py.parent.mkdir(parents=True)
            py.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n', encoding="utf-8")
            py.chmod(0o755)
        self.tgz = tmp_path / "awg-bot.tgz"
        self.sha = _release(self.tgz)
        self.sig = tmp_path / "awg-bot.tgz.sig"
        self.calls = tmp_path / "calls"
        # системный журнал — подставной: строка о снятой подписи уходит сюда, а не в журнал машины теста
        self.logbin = tmp_path / "logbin"
        self.logbin.mkdir()
        self.journal = tmp_path / "journal"
        (self.logbin / "logger").write_text(f'#!/bin/sh\nprintf "%s\\n" "$*" >> "{self.journal}"\n', encoding="utf-8")
        (self.logbin / "logger").chmod(0o755)

    def write_keys(self, folder: Path) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        for role, key in (("main", self.main), ("spare", self.spare)):
            (folder / f"{role}.pub").write_text(base64.b64encode(bytes(key.verify_key)).decode() + "\n", encoding="ascii")

    def sign(self, monkeypatch, *, role: str = "main", archive: Path | None = None,
             key: SigningKey | None = None) -> None:
        """Подпись `archive` (по умолчанию — архива установки) ключом роли — в `<архив теста>.sig`.
        `key` — чужой ключ: подписывается против своего каталога ключей, установка его не знает."""
        folder = self.core / "keys"
        if key is not None:
            folder = self.tmp / "stranger-keys"; folder.mkdir()
            (folder / "main.pub").write_text(base64.b64encode(bytes(key.verify_key)).decode() + "\n", encoding="ascii")
        else:
            key = self.main if role == "main" else self.spare
        monkeypatch.setenv(release_sign.SEED_ENV, base64.b64encode(bytes(key)).decode())
        self.sig.write_bytes(release_sign.sign(archive or self.tgz, role, folder))

    def run(self, *args: str, env: dict | None = None, typed: str | None = None,
            gateway: bool = False) -> subprocess.CompletedProcess:
        """cmd_update с аргументами `args` + архив. `typed` — строка, набранная в терминале
        (stdin — псевдотерминал); None — терминала нет (stdin — /dev/null)."""
        script = flat()
        quoted = " ".join(f'"{a}"' for a in (*args, str(self.tgz)))
        prog = "\n".join([
            f'INSTALL_DIR="{self.inst}"; DATA_DIR="{self.tmp}/data"; SERVICE=awg-bot; AGENT_SERVICE=awg-agent; AWG_UPDATE_KEEP=1; AGENT_USER=awg-agent',
            f'SELF_DIR="{self.tmp}"',
            'log() { echo "LOG $*"; }; die() { echo "DIE $*" >&2; exit 1; }; warn() { echo "WARN $*" >&2; }',
            "require_root() { :; }; require_installed() { :; }; ensure_python() { :; }; chown() { :; }",
            "update_lock() { :; }; update_mark_clear() { :; }; jobs_probe() { :; }; note_installed_digest() { :; }; ensure_resolver_sets() { :; }; ensure_fw_tools() { :; }",
            "update_guard_disarm() { :; }",
            "prev_return_exec_put() { :; }; prev_return_head_put() { :; }",   # план возврата — до останова: его проверяют другие тесты
            f"is_gateway_role() {{ return {0 if gateway else 1}; }}",
            f'systemctl() {{ [[ "$1" == is-active ]] && return 1; echo "systemctl $*" >> "{self.calls}"; '
            f'[[ "$1" == stop ]] && exit 0; }}',
            *(_extract_func(script, f) for f in FUNCS),
            f"cmd_update {quoted}",
        ])
        full = {**tmp_env(self.tmp, path=f"{self.logbin}:/usr/bin:/bin"), **(env or {})}
        if typed is None:
            return subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=120,
                                  env=full, stdin=subprocess.DEVNULL)
        master, slave = pty.openpty()
        try:
            os.write(master, (typed + "\n").encode())       # ввод ждёт в терминале до запуска
            return subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=120,
                                  env=full, stdin=slave)
        finally:
            os.close(master); os.close(slave)

    def went_on(self, r: subprocess.CompletedProcess) -> None:
        assert r.returncode == 0, r.stdout + r.stderr
        assert self.stopped() == ["systemctl stop awg-bot"]

    def untouched(self, r: subprocess.CompletedProcess) -> None:
        """Отказ: сервис не останавливался, код не подменялся, архив не распаковывался."""
        assert r.returncode == 1, r.stdout + r.stderr
        assert self.stopped() == [], "сервис тронут до отказа"
        assert not (self.inst / ".prev-code").exists(), "код отодвинут до отказа"
        assert (self.inst / "awgbot" / "__version__.py").read_text(encoding="utf-8") == '__version__ = "5.0.0"\n'
        assert not list((self.tmp / "tmpdir").iterdir()), "архив распакован до отказа"
        assert "распаковываю" not in r.stdout

    def stopped(self) -> list[str]:
        return self.calls.read_text(encoding="utf-8").splitlines() if self.calls.exists() else []


# ── подпись рядом с архивом ──────────────────────────────────────────────────

def test_a_valid_signature_of_the_main_key_is_accepted(tmp_path, monkeypatch):
    st = Stage(tmp_path)
    st.sign(monkeypatch)
    r = st.run()
    st.went_on(r)
    lines = r.stdout.splitlines()
    assert f"LOG подпись выпуска v{VERSION} верна: ключ основной" in lines, r.stdout + r.stderr
    assert lines.index(f"LOG подпись выпуска v{VERSION} верна: ключ основной") < lines.index("LOG распаковываю новый код…")
    assert "WARN" not in r.stderr


def test_a_spare_key_signature_is_accepted_with_a_loud_warning(tmp_path, monkeypatch):
    st = Stage(tmp_path)
    st.sign(monkeypatch, role="spare")
    r = st.run()
    st.went_on(r)
    assert f"LOG подпись выпуска v{VERSION} верна: ключ запасной" in r.stdout.splitlines(), r.stdout + r.stderr
    assert "WARN ВНИМАНИЕ: выпуск подписан ЗАПАСНЫМ ключом" in r.stderr, r.stderr


def test_a_signature_of_another_archive_is_refused_before_the_service_stops(tmp_path, monkeypatch):
    st = Stage(tmp_path)
    other = tmp_path / "other.tgz"
    _release(other, salt=b"DUMMY-other")
    st.sign(monkeypatch, archive=other)
    r = st.run()
    st.untouched(r)
    assert "DIE подпись выпуска не принята: подпись — от другого архива — код НЕ подменён, сервис не трогали" in r.stderr, r.stderr
    assert "awg-bot.tgz.sig одного выпуска" in r.stderr


def test_a_signature_of_an_unknown_key_is_refused(tmp_path, monkeypatch):
    st = Stage(tmp_path)
    st.sign(monkeypatch, key=SigningKey.generate())
    r = st.run()
    st.untouched(r)
    assert "DIE подпись выпуска не принята: подпись сделана неизвестным ключом" in r.stderr, r.stderr


def test_a_signature_file_that_is_not_one_is_refused(tmp_path):
    st = Stage(tmp_path)
    st.sig.write_text("DUMMY\n", encoding="ascii")
    r = st.run()
    st.untouched(r)
    assert "DIE подпись выпуска не принята: файл подписи не по форме" in r.stderr, r.stderr


def test_the_unsigned_flag_does_not_bypass_a_bad_signature(tmp_path, monkeypatch):
    """Подпись рядом лежит — она и проверяется: `--unsigned` снимает только её отсутствие."""
    st = Stage(tmp_path)
    other = tmp_path / "other.tgz"
    _release(other, salt=b"DUMMY-other")
    st.sign(monkeypatch, archive=other)
    r = st.run("--unsigned", typed=VERSION)
    st.untouched(r)
    assert "подпись — от другого архива" in r.stderr and "Набери номер версии" not in r.stderr, r.stderr


def test_the_unsigned_flag_with_a_valid_signature_asks_nothing(tmp_path, monkeypatch):
    st = Stage(tmp_path)
    st.sign(monkeypatch)
    r = st.run("--unsigned")                       # терминала нет — и не нужен
    st.went_on(r)
    assert f"LOG подпись выпуска v{VERSION} верна: ключ основной" in r.stdout.splitlines()
    assert "без подписи" not in r.stdout


# ── подписи нет ──────────────────────────────────────────────────────────────

def test_no_signature_is_refused_before_the_service_stops_with_a_hint(tmp_path):
    st = Stage(tmp_path)
    r = st.run()
    st.untouched(r)
    assert (f"DIE у архива нет подписи — код НЕ подменён, сервис не трогали. Положи рядом {st.tgz}.sig из выпуска "
            f"или запусти с --unsigned: awg-bot update --unsigned {st.tgz}") in r.stderr, r.stderr


def test_no_signature_on_a_gateway_names_the_set_and_not_its_refused_command(tmp_path):
    """У шлюза `update` человека отказывает по роли: отказ без подписи не советует его."""
    st = Stage(tmp_path)
    r = st.run(gateway=True)
    st.untouched(r)
    assert "awg-bot update" not in r.stderr and "сервер" in r.stderr and str(st.tgz) + ".sig" in r.stderr, r.stderr


def test_unsigned_without_a_terminal_is_refused(tmp_path):
    st = Stage(tmp_path)
    r = st.run("--unsigned")
    st.untouched(r)
    assert "DIE обновление без подписи — только из терминала" in r.stderr, r.stderr
    assert "без подписи, root" not in r.stdout


def test_yes_is_not_a_way_around_the_terminal(tmp_path):
    """Обхода нет: `--yes` — не флаг update; первым непризнанным словом он становится
    путём архива, и настоящий архив уже не берётся."""
    st = Stage(tmp_path)
    r = st.run("--unsigned", "--yes")
    assert r.returncode == 1 and "DIE архив не найден: --yes" in r.stderr and st.stopped() == [], r.stderr


@pytest.mark.parametrize("order", ["flag-first", "flag-last"])
def test_unsigned_with_the_version_typed_right_goes_on_and_leaves_a_journal_line(tmp_path, order):
    st = Stage(tmp_path)
    if order == "flag-last":                       # `update <архив> --unsigned` — то же
        tgz, st.tgz = st.tgz, Path(f"{st.tgz}\" \"--unsigned")
        r = st.run(typed=VERSION)
        st.tgz = tgz
    else:
        r = st.run("--unsigned", typed=VERSION)
    st.went_on(r)
    assert f"LOG update: без подписи, root, {VERSION} {st.sha}" in r.stdout.splitlines(), r.stdout + r.stderr
    assert f"версия: {VERSION}" in r.stderr and f"sha256: {st.sha}" in r.stderr, r.stderr
    assert "WARN у архива нет подписи выпуска" in r.stderr


def test_the_unsigned_journal_line_goes_to_the_system_journal(tmp_path):
    """Строку о снятой подписи вывод из терминала в журнал не донёс бы: она уходит
    и в системный журнал (`logger -t awg-bot`) — дословно той же."""
    st = Stage(tmp_path)
    r = st.run("--unsigned", typed=VERSION)
    st.went_on(r)
    assert st.journal.read_text(encoding="utf-8").splitlines() == [
        f"-t awg-bot update: без подписи, root, {VERSION} {st.sha}"], "строки о снятой подписи нет в журнале"


@pytest.mark.parametrize("args, typed", [((), None), (("--unsigned",), None), (("--unsigned",), "5.0.2")],
                         ids=["no-signature", "no-terminal", "wrong-version"])
def test_a_refused_unsigned_update_writes_nothing_to_the_journal(tmp_path, args, typed):
    st = Stage(tmp_path)
    r = st.run(*args, typed=typed)
    st.untouched(r)
    assert not st.journal.exists(), "в журнале строка о подписи, которую не снимали"


@pytest.mark.parametrize("logger", [None, "#!/bin/sh\nexit 1\n"], ids=["absent", "failing"])
def test_without_a_working_logger_the_line_stays_on_the_screen_only(tmp_path, logger):
    """Нет `logger` (минимальный образ) или он отказал — строка остаётся на экране,
    обновление не отказывает."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    if logger is not None:
        (bin_dir / "logger").write_text(logger, encoding="utf-8")
        (bin_dir / "logger").chmod(0o755)
    prog = "\n".join(["set -euo pipefail", 'log() { echo "LOG $*"; }', _extract_func(flat(), "journal_line"),
                      'journal_line "update: без подписи, root, 5.0.1 DUMMY"', 'echo "дальше"'])
    r = subprocess.run(["/bin/bash", "-c", prog], capture_output=True, text=True, timeout=30,
                       env={"PATH": str(bin_dir)}, stdin=subprocess.DEVNULL)
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.splitlines() == ["LOG update: без подписи, root, 5.0.1 DUMMY", "дальше"], r.stdout + r.stderr


@pytest.mark.parametrize("typed", ["5.0.2", "", "y", "v" + VERSION], ids=["other", "enter", "yes", "with-v"])
def test_unsigned_with_the_version_typed_wrong_is_refused(tmp_path, typed):
    st = Stage(tmp_path)
    r = st.run("--unsigned", typed=typed)
    st.untouched(r)
    assert "DIE номер версии не совпал — обновление отменено" in r.stderr, r.stderr
    assert "без подписи, root" not in r.stdout


def test_unsigned_with_an_unreadable_archive_is_refused_in_the_words_of_the_module(tmp_path):
    st = Stage(tmp_path)
    st.tgz.write_bytes(b"DUMMY-not-an-archive")
    r = st.run("--unsigned", typed=VERSION)
    st.untouched(r)
    assert "DIE подпись выпуска не принята: архив не читается" in r.stderr, r.stderr


# ── отметка службы хоста (самообновление из чата) ────────────────────────────

@pytest.mark.parametrize("role, word", [("main", "основной"), ("spare", "запасной")])
def test_the_mark_of_the_host_service_with_the_right_sha_is_accepted(tmp_path, role, word):
    st = Stage(tmp_path)
    r = st.run(env={"AWG_BOT_SIGNED": role, "AWG_BOT_VERIFIED_SHA256": st.sha})
    st.went_on(r)
    assert f"LOG подпись выпуска v{VERSION} проверена службой хоста: ключ {word}" in r.stdout.splitlines(), r.stdout + r.stderr
    assert ("ЗАПАСНЫМ" in r.stderr) == (role == "spare"), r.stderr


def test_the_mark_of_the_host_service_with_another_sha_is_not_believed(tmp_path):
    st = Stage(tmp_path)
    r = st.run(env={"AWG_BOT_SIGNED": "main", "AWG_BOT_VERIFIED_SHA256": "c" * 64})
    st.untouched(r)
    assert "WARN отметка службы хоста о подписи — не от этого архива" in r.stderr, r.stderr
    assert "DIE у архива нет подписи" in r.stderr and "проверена службой хоста" not in r.stdout


def test_a_wrong_mark_falls_back_to_the_signature_next_to_the_archive(tmp_path, monkeypatch):
    st = Stage(tmp_path)
    st.sign(monkeypatch)
    r = st.run(env={"AWG_BOT_SIGNED": "main", "AWG_BOT_VERIFIED_SHA256": "c" * 64})
    st.went_on(r)
    assert f"LOG подпись выпуска v{VERSION} верна: ключ основной" in r.stdout.splitlines(), r.stdout + r.stderr


@pytest.mark.parametrize("env", [{"AWG_BOT_SIGNED": "yes"}, {"AWG_BOT_SIGNED": ""}, {}],
                         ids=["unknown-role", "empty-role", "sha-only"])
def test_the_sha_alone_or_an_unknown_role_is_not_a_signature(tmp_path, env):
    """Один совпавший AWG_BOT_VERIFIED_SHA256 — это сверка с GitHub установщика из
    трубы, не подпись; роль ключа — только main или spare."""
    st = Stage(tmp_path)
    r = st.run(env={**env, "AWG_BOT_VERIFIED_SHA256": st.sha})
    st.untouched(r)
    assert "DIE у архива нет подписи" in r.stderr, r.stderr


# ── проверить нечем — отказ, а не пропуск ────────────────────────────────────

def test_without_keys_in_the_installation_a_signed_update_is_refused(tmp_path, monkeypatch):
    """Ключей подписи в установленной поставке нет: подпись проверить нечем — отказ
    словами модуля, а не пропуск проверки. Подпись — ключом, которого установка не знает."""
    st = Stage(tmp_path, keys=False)
    st.sign(monkeypatch, key=st.main)
    r = st.run()
    st.untouched(r)
    assert "DIE подпись выпуска не принята: в установленной поставке нет ключей подписи" in r.stderr, r.stderr


def test_without_keys_the_unsigned_path_keeps_its_own_rule(tmp_path):
    """`--unsigned` без файла подписи ключей не касается: как и с ключами — только
    набранным номером версии, строкой в журнал."""
    st = Stage(tmp_path, keys=False)
    r = st.run("--unsigned", typed=VERSION)
    st.went_on(r)
    assert f"update: без подписи, root, {VERSION} {st.sha}" in st.journal.read_text(encoding="utf-8")


def test_without_the_module_in_the_installation_the_update_is_refused(tmp_path, monkeypatch):
    st = Stage(tmp_path, module=False)
    st.sign(monkeypatch)
    r = st.run()
    st.untouched(r)
    assert "DIE подпись не проверить: модуль проверки установленной поставки не запустился" in r.stderr, r.stderr


def test_keys_without_the_environment_refuse(tmp_path, monkeypatch):
    st = Stage(tmp_path, venv=False)
    st.sign(monkeypatch)
    r = st.run()
    st.untouched(r)
    assert "DIE подпись не проверить: нет окружения Python установленной поставки" in r.stderr, r.stderr


@pytest.mark.parametrize("args, env", [((), {}), (("--unsigned",), {}), ((), {"AWG_BOT_SIGNED": "main"})],
                         ids=["signature", "unsigned", "host-mark"])
def test_a_module_that_does_not_run_refuses(tmp_path, monkeypatch, args, env):
    st = Stage(tmp_path)
    if not args and not env:
        st.sign(monkeypatch)
    (st.core / "verify.py").write_text("import DUMMY_no_such_module\n", encoding="utf-8")
    r = st.run(*args, env={**env, "AWG_BOT_VERIFIED_SHA256": st.sha} if env else None,
               typed=VERSION if args else None)
    st.untouched(r)
    assert "DIE подпись не проверить: модуль проверки установленной поставки не запустился" in r.stderr, r.stderr


def test_the_check_runs_the_installed_module_isolated_not_the_archive(tmp_path, monkeypatch):
    """Проверяет код установки: запуск файлом с -I (PYTHONPATH и текущий каталог
    в поиск модулей не попадают)."""
    body = _extract_func(flat(), "release_verify_run")
    assert 'cd "$INSTALL_DIR" && "$INSTALL_DIR/venv/bin/python" -I "$INSTALL_DIR/awgbot/core/verify.py" "$@"' in body
    st = Stage(tmp_path)
    st.sign(monkeypatch)
    trap = tmp_path / "trap"; trap.mkdir()
    (trap / "nacl.py").write_text("raise SystemExit('DUMMY-hijack')\n", encoding="utf-8")
    r = st.run(env={"PYTHONPATH": str(trap)})
    st.went_on(r)
    assert "DUMMY-hijack" not in r.stdout + r.stderr


def test_a_relative_archive_path_is_checked_all_the_same(tmp_path, monkeypatch):
    """Модуль запускается из каталога установки — относительный путь архива
    до запуска становится абсолютным."""
    st = Stage(tmp_path)
    st.sign(monkeypatch)
    tgz, st.tgz = st.tgz, Path("awg-bot.tgz")
    prog_dir = f'cd "{tmp_path}"'
    script = flat()
    prog = "\n".join([
        f'INSTALL_DIR="{st.inst}"; {prog_dir}',
        'log() { echo "LOG $*"; }; die() { echo "DIE $*" >&2; exit 1; }; warn() { echo "WARN $*" >&2; }',
        *(_extract_func(script, f) for f in FUNCS if f.startswith(("release_", "update_s"))),
        'update_signature_gate "awg-bot.tgz" 0',
    ])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=120,
                       env=tmp_env(tmp_path), stdin=subprocess.DEVNULL)
    st.tgz = tgz
    assert r.returncode == 0 and f"LOG подпись выпуска v{VERSION} верна: ключ основной" in r.stdout, r.stdout + r.stderr


# ── справка и разбор аргументов ──────────────────────────────────────────────

def test_the_verb_passes_all_arguments_and_the_help_names_the_flag():
    sh = flat()
    assert '    __update)    then_join_hold; cmd_update "$@" ;;' in sh
    assert '    update)      cmd_update_human "$@" ;;' in sh
    human = _extract_func(sh, "cmd_update_human")
    assert "then_join_hold" in human and 'cmd_update "$@"' in human
    usage = _extract_func(sh, "usage")
    assert "update --unsigned <tgz>" in usage and "<tgz>.sig рядом с архивом" in usage
    assert "#   update [--unsigned] [<tgz>]" in sh

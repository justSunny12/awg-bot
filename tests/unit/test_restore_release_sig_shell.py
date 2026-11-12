"""
`awg-bot restore` с переходом на выпуск копии: подпись выпуска и шаг схемы — до остановки.

Выпуск копии, кроме sha256 с digest метки, проверяет установленный скрипт: подпись рядом с
архивом (`<архив>.sig`) — настоящим verify.py и ключами подставной установленной поставки
(так же, как `awg-bot update`), затем номер схемы базы выпуска против установленного кода.
Чужой ключ, нет подписи, подпись другого архива или другой версии, выпуск с меньшим номером
схемы — отказ до остановки службы, живое и код не тронуты, причина — в маркере для бота.
Ключей в установленной поставке нет — переходное состояние: принят по sha256, как у update.

Вторая половина (скрипт выпуска копии) получает прежнее окружение — и у выпуска без службы
хоста (выпуски до неё), и у выпуска с ней: договор между версиями не растёт.

Прогоняются настоящие cmd_restore, restore_release_signed, release_verify_run,
restore_release_tree и вторая половина (как в test_restore_release_shell); подписывает
`tools/release_sign.py` ключами теста (семя — окружением AWG_RELEASE_SEED). Окружение Python
установки — прокладка к интерпретатору теста, которая отмечает каждый запуск проверки.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import re
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest
from nacl.signing import SigningKey

from awgbot.core import verify
from tests.botscript import core_value, flat
from tests.conftest import tmp_env
from tests.unit.test_restore_release_shell import FUNCS, NEW_VER, OLD_VER, _stubs
from tests.unit.test_restore_safety import NEW, OLD, Host, _tgz, prelude
from tools import release_sign

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
# договор второй половины через окружение — каким он был до проверки подписи: ни одного нового имени
CONTRACT = {"AWG_RESTORE_YES", "AWG_RESTORE_TMP", "AWG_RESTORE_PENDING", "AWG_RESTORE_PLAN_FILE",
            "RESTORE_TO", "RESTORE_FROM", "RESTORE_DIGEST", "RESTORE_COPY", "RESTORE_EXPECT", "RESTORE_BK_AT",
            "RESTORE_AWGDIR", "RESTORE_TZ_HAD", "RESTORE_SRC", "RESTORE_RELEASE", "RESTORE_VENV", "AWG_UPDATE_PREV"}


@pytest.fixture(scope="module")
def script() -> str:
    return flat()


def _pub(key: SigningKey) -> str:
    return base64.b64encode(bytes(key.verify_key)).decode() + "\n"


class Signed:
    """Установленная поставка vC с модулем проверки, ключами и окружением Python в opt/ и
    выпуск копии vV (корень архива `./`, как у выпуска) со скриптом второй половины."""

    def __init__(self, script: str, h: Host, *, keys: bool = True, module: bool = True, venv: bool = True,
                 here_step: int = 1, rel_step: int = 1, core: bool = False, version: str = NEW_VER):
        self.h = h
        self.main, self.spare = SigningKey.generate(), SigningKey.generate()
        self.opt = h.tmp / "opt"
        code = self.opt / "awgbot" / "core"
        code.mkdir(parents=True)
        (self.opt / "awgbot" / "__version__.py").write_text(f'__version__ = "{OLD_VER}"\n', encoding="utf-8")
        (self.opt / "awgbot" / "__main__.py").write_text("# old\n", encoding="utf-8")
        (self.opt / "awg-bot.sh").write_text("# old script\n", encoding="utf-8")
        (code / "compat.py").write_text(f"SCHEMA_STEP = {here_step}\n", encoding="utf-8")
        if module:
            shutil.copy(ROOT / "awgbot" / "core" / "verify.py", code / "verify.py")
        self.keys = code / "keys"
        if keys:
            self.keys.mkdir()
            (self.keys / "main.pub").write_text(_pub(self.main), encoding="ascii")
            (self.keys / "spare.pub").write_text(_pub(self.spare), encoding="ascii")
        if venv:
            py = self.opt / "venv" / "bin" / "python"
            py.parent.mkdir(parents=True)
            py.write_text(f'#!/bin/sh\necho "verify-run" >> "{h.log}"\nexec "{sys.executable}" "$@"\n',
                          encoding="utf-8")
            py.chmod(0o755)
        else:
            (self.opt / "venv").mkdir()
        self.bin = h.tmp / "bin"; self.bin.mkdir()
        shim = self.bin / "mv"                                 # mv -t — через прокладку (у BSD mv его нет)
        shim.write_text('#!/bin/sh\nif [ "$1" = "-t" ]; then d="$2"; shift 2; exec /bin/mv "$@" "$d"; fi\n'
                        'exec /bin/mv "$@"\n', encoding="utf-8")
        shim.chmod(0o755)
        self.blob = self._archive(script, version, rel_step, core)
        self.hex = hashlib.sha256(self.blob).hexdigest()
        self.asset = h.backups / "restore-pending.release.tgz"
        self.asset.write_bytes(self.blob)
        self.sig = Path(str(self.asset) + ".sig")
        plain = h.tmp / "plain-release.tgz"
        with tarfile.open(h.plain) as tar:
            files = {m.name: tar.extractfile(m).read() for m in tar.getmembers()}
        meta = json.loads(files["state/backup-meta.json"])
        meta.update(version=NEW_VER, digest=f"sha256:{self.hex}")
        files["state/backup-meta.json"] = json.dumps(meta).encode()
        plain.write_bytes(_tgz(files))
        self.plain = plain

    def _archive(self, script: str, version: str, step: int, core: bool) -> bytes:
        h = self.h
        # первым делом вторая половина пишет, какие имена договора ей пришли окружением
        probe = f'compgen -e | grep -E "^(AWG_RESTORE_|RESTORE_|AWG_UPDATE_)" | sort | tr "\\n" " " ' \
                f'| sed "s/^/env: /" >> "{h.log}"; echo >> "{h.log}"'
        new_script = "\n".join(["#!/usr/bin/env bash", f'echo "new-script $*" >> "{h.log}"', probe,
                                *prelude(script, h, funcs=FUNCS), *_stubs(h.log),
                                'case "${1:-}" in __restore_after_update) cmd_restore_after_update ;; esac'])
        files = [("./awgbot/__version__.py", f'__version__ = "{version}"\n'.encode(), 0o644),
                 ("./awgbot/__main__.py", b"# new\n", 0o644),
                 ("./awg-bot.sh", new_script.encode(), 0o755),
                 ("./awgbot/core/compat.py", f"SCHEMA_STEP = {step}\n".encode(), 0o644)]
        if core:                                               # выпуск со службой хоста и её группой update
            files += [(f"./{core_value('CORE_MARK')}", b"# core\n", 0o644),
                      ("./awgbot/core/update/api.py", b"# update\n", 0o644)]
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            for name, raw, mode in files:
                ti = tarfile.TarInfo(name); ti.size = len(raw); ti.mode = mode
                tar.addfile(ti, io.BytesIO(raw))
        return buf.getvalue()

    # ── подписи ──────────────────────────────────────────────────────────────
    def sign(self, monkeypatch, *, role: str = "main", key: SigningKey | None = None,
             archive: Path | None = None) -> None:
        """Подпись архива выпуска (или `archive`) ключом роли — в файл подписи рядом с архивом
        бота. `key` — чужой ключ: подписывается против своего каталога, установка его не знает."""
        folder = self.keys
        if key is not None:
            folder = self.h.tmp / "stranger-keys"; folder.mkdir(exist_ok=True)
            (folder / "main.pub").write_text(_pub(key), encoding="ascii")
        else:
            key = self.main if role == "main" else self.spare
        monkeypatch.setenv(release_sign.SEED_ENV, base64.b64encode(bytes(key)).decode())
        target = archive or self.asset
        self.sig.write_bytes(release_sign.sign(target, role, folder))

    def sign_as(self, version: str) -> None:
        """Подпись своим ключом над sha256 этого архива, но с другой версией."""
        msg = verify.message(version, self.hex)
        doc = {"v": 1, "key": verify.key_id(bytes(self.main.verify_key)), "version": version, "sha256": self.hex,
               "sig": base64.b64encode(self.main.sign(msg).signature).decode()}
        self.sig.write_text(json.dumps(doc, separators=(",", ":")) + "\n", encoding="ascii")

    # ── прогон ───────────────────────────────────────────────────────────────
    def run(self, script: str, *, release: bool = True) -> subprocess.CompletedProcess:
        """release — выпуск и подпись уже скачаны ботом (--release <архив>); False — терминал
        «качает» их сам (tools.restore_release кладёт оба в --out)."""
        h = self.h
        github = h.tmp / "github-asset.tgz"
        github.write_bytes(self.blob)
        if self.sig.exists():
            Path(str(github) + ".sig").write_bytes(self.sig.read_bytes())
        tool = ['    tools.restore_release)',
                '      local out="" arch=""; while [[ $# -gt 0 ]]; do case "$1" in --out) out="$2" ;; '
                '--archive) arch="$2" ;; esac; shift; done',
                f'      [[ -n "$arch" ]] || arch="{github}"',
                '      cp "$arch" "$out"; rm -f "$out.sig"; [[ -f "$arch.sig" ]] && cp "$arch.sig" "$out.sig"',
                f'      echo "{NEW_VER}" ;;']
        prog = "\n".join([*prelude(script, h, plain=self.plain, extra=tool, funcs=FUNCS), *_stubs(h.log),
                          'cmd_restore "$@"'])
        pending = h.backups / "restore-pending.tgz.enc"
        pending.write_bytes(h.src.read_bytes())
        args = ["--yes", *(["--release", str(self.asset)] if release else []), str(pending)]
        return subprocess.run(["bash", "-c", prog, "x", *args], capture_output=True, text=True, timeout=120,
                              env=tmp_env(h.tmp, self.bin))

    # ── итог ─────────────────────────────────────────────────────────────────
    def code(self) -> str:
        return (self.opt / "awgbot" / "__version__.py").read_text(encoding="utf-8")

    def went_over(self, r: subprocess.CompletedProcess) -> None:
        assert r.returncode == 0, r.stdout + r.stderr
        assert self.h.live() == NEW and NEW_VER in self.code(), "переход не доведён"
        assert not self.asset.exists() and not self.sig.exists(), "выпуск или подпись остались в каталоге копий"

    def refused(self, r: subprocess.CompletedProcess) -> str:
        """Отказ до остановки: служба не останавливалась, код и живое прежние, маркер для бота
        с версией выпуска; ответ — причина из маркера."""
        assert r.returncode != 0, r.stdout + r.stderr
        c = self.h.calls()
        assert "systemctl stop awg-bot" not in c and "new-script __restore_after_update" not in c, c
        assert OLD_VER in self.code() and self.h.live() == OLD
        assert not (self.opt / ".prev-code").exists()
        assert "systemctl restart awg-bot" in c, "бот не узнает об отказе"
        assert not self.asset.exists() and not self.sig.exists(), "выпуск или подпись пережили отказ"
        failed = json.loads((self.h.data / "restore-failed.json").read_text(encoding="utf-8"))
        assert failed["release"] == NEW_VER and failed["from"] == OLD_VER, failed
        return str(failed["failed"])

    def verified(self) -> bool:
        return "verify-run" in self.h.calls()


def _no_verify_words(text: str) -> bool:
    return not any(words in text for words in verify.WORDS.values())


# ── своя подпись ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("role", ["main", "spare"])
def test_a_release_of_our_own_signature_is_taken_over(script, tmp_path, monkeypatch, role):
    h = Host(tmp_path)
    rel = Signed(script, h)
    rel.sign(monkeypatch, role=role)
    r = rel.run(script)
    rel.went_over(r)
    assert rel.verified(), "подпись не проверялась модулем установленной поставки"
    c = h.calls()
    assert c.index("verify-run") < c.index("systemctl stop awg-bot")


def test_the_terminal_checks_the_signature_it_fetched_itself(script, tmp_path, monkeypatch):
    """Без --release выпуск и подпись кладёт в каталог операции сам инструмент — проверка та же."""
    h = Host(tmp_path)
    rel = Signed(script, h)
    rel.sign(monkeypatch)
    sig = rel.sig.read_bytes()
    rel.sig.unlink()
    (h.tmp / "github-asset.tgz.sig").write_bytes(sig)
    r = rel.run(script, release=False)
    assert r.returncode == 0, r.stdout + r.stderr
    assert rel.verified() and h.live() == NEW


# ── чужой ключ, нет подписи, подпись другого архива или другой версии ────────

def test_a_stranger_key_is_refused_before_the_stop(script, tmp_path, monkeypatch):
    h = Host(tmp_path)
    rel = Signed(script, h)
    rel.sign(monkeypatch, key=SigningKey.generate())
    why = rel.refused(rel.run(script))
    assert verify.WORDS["unknown_key"] in why and rel.verified()


def test_no_signature_is_refused_before_the_stop_and_without_a_bypass(script, tmp_path):
    """Подписи нет — отказ, модуль проверки даже не запускается; обхода (флага, вопроса) у
    восстановления нет."""
    h = Host(tmp_path)
    rel = Signed(script, h)
    why = rel.refused(rel.run(script))
    assert not rel.verified() and f"v{NEW_VER}" in why and _no_verify_words(why)


def test_a_signature_of_another_releases_archive_is_refused(script, tmp_path, monkeypatch):
    """Подпись выпуска другой версии (другого архива) рядом с этим — не его подпись."""
    h = Host(tmp_path)
    rel = Signed(script, h)
    other = h.tmp / "other.tgz"
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        raw = b'__version__ = "3.4.3"\n'
        ti = tarfile.TarInfo("./awgbot/__version__.py"); ti.size = len(raw); tar.addfile(ti, io.BytesIO(raw))
    other.write_bytes(buf.getvalue())
    rel.sign(monkeypatch, archive=other)
    why = rel.refused(rel.run(script))
    assert verify.WORDS["sha_mismatch"] in why


def test_a_signature_naming_another_version_is_refused(script, tmp_path):
    h = Host(tmp_path)
    rel = Signed(script, h)
    rel.sign_as("3.4.3")
    why = rel.refused(rel.run(script))
    assert verify.WORDS["version_mismatch"] in why


def test_a_signed_release_of_another_version_than_the_copy_is_refused(script, tmp_path, monkeypatch):
    """Архив подписан и цел, но это не выпуск, на котором снята копия."""
    h = Host(tmp_path)
    rel = Signed(script, h, version="3.4.3")
    rel.sign(monkeypatch)
    why = rel.refused(rel.run(script))
    assert rel.verified() and f"v{NEW_VER}" in why and _no_verify_words(why)


def test_without_the_python_of_the_installation_the_signature_is_not_taken_on_faith(script, tmp_path, monkeypatch):
    h = Host(tmp_path)
    rel = Signed(script, h, venv=False)
    rel.sign(monkeypatch)
    rel.refused(rel.run(script))


def test_a_broken_key_file_of_the_installation_refuses(script, tmp_path, monkeypatch):
    h = Host(tmp_path)
    rel = Signed(script, h)
    rel.sign(monkeypatch)
    (rel.keys / "spare.pub").write_text("DUMMY\n", encoding="ascii")
    why = rel.refused(rel.run(script))
    assert verify.WORDS["keys"] in why


# ── переходное состояние: ключей в установленной поставке нет ────────────────

def _no_keys_line(script: str) -> str:
    """Строка о пропущенной проверке: постоянная строка журнала, общая у restore и update —
    одно состояние, один текст."""
    from tests.unit.test_cli_script import _extract_func

    def said(func: str) -> set[str]:
        return set(re.findall(r'^\s*log "([^"$]*)"\s*$', _extract_func(script, func), re.M))
    common = said("restore_release_signed") & said("cmd_update")
    assert len(common) == 1, common
    return common.pop()


@pytest.mark.parametrize("keys, module", [(False, True), (True, False)], ids=["no-keys", "no-module"])
def test_without_keys_the_release_is_taken_by_sha256_as_in_update(script, tmp_path, keys, module):
    h = Host(tmp_path)
    rel = Signed(script, h, keys=keys, module=module)
    r = rel.run(script)
    rel.went_over(r)
    assert not rel.verified()
    assert f"LOG {_no_keys_line(script)}" in r.stdout.splitlines(), r.stdout


def test_only_the_spare_key_file_is_still_the_transition_state(script, tmp_path):
    h = Host(tmp_path)
    rel = Signed(script, h)
    (rel.keys / "main.pub").unlink()
    r = rel.run(script)
    rel.went_over(r)
    assert not rel.verified() and f"LOG {_no_keys_line(script)}" in r.stdout.splitlines()


# ── шаг схемы базы ───────────────────────────────────────────────────────────

def test_a_release_with_a_lower_schema_step_is_refused_before_the_stop(script, tmp_path, monkeypatch):
    """Шаги схемы односторонние: код выпуска с меньшим номером базу этой версии не прочтёт."""
    h = Host(tmp_path)
    rel = Signed(script, h, here_step=7, rel_step=3)
    rel.sign(monkeypatch)
    why = rel.refused(rel.run(script))
    assert rel.verified() and re.search(r"\b7\b", why) and re.search(r"\b3\b", why), why
    assert f"v{NEW_VER}" in why and _no_verify_words(why)


@pytest.mark.parametrize("rel_step", [7, 8])
def test_the_same_or_a_higher_schema_step_goes_on(script, tmp_path, monkeypatch, rel_step):
    h = Host(tmp_path)
    rel = Signed(script, h, here_step=7, rel_step=rel_step)
    rel.sign(monkeypatch)
    rel.went_over(rel.run(script))


def test_a_release_without_a_schema_step_line_is_step_zero(script, tmp_path, monkeypatch):
    """Поставка без строки номера схемы — до первого шага: ниже кода с шагом — отказ."""
    h = Host(tmp_path)
    rel = Signed(script, h, here_step=1, rel_step=0)
    rel.sign(monkeypatch)
    rel.refused(rel.run(script))


# ── вторая половина — прежним путём ──────────────────────────────────────────

def _contract(h: Host) -> set[str]:
    line = next(c for c in h.calls() if c.startswith("env: "))
    return set(line[len("env: "):].split())


@pytest.mark.parametrize("core", [False, True], ids=["release-without-host-service", "release-with-host-service"])
def test_the_second_half_gets_the_former_environment_whatever_the_release(script, tmp_path, monkeypatch, core):
    """Выпуск копии без службы хоста (и без её группы update) и выпуск с ней получают
    вторую половину одним путём: exec в его скрипт с прежним окружением — подпись ему не
    передаётся и рядом с архивом бота не остаётся."""
    h = Host(tmp_path)
    rel = Signed(script, h, core=core)
    rel.sign(monkeypatch)
    rel.went_over(rel.run(script))
    c = h.calls()
    assert c.index("verify-run") < c.index("systemctl stop awg-bot") < c.index("new-script __restore_after_update")
    assert _contract(h) == CONTRACT, _contract(h) ^ CONTRACT

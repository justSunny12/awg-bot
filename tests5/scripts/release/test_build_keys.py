"""Сборка поставки без ключей подписи в дереве — отказ, а не архив.

Установщик любой 5.x требует ключи и модуль проверки внутри поставки: архив, собранный из дерева без
`awgbot/core/keys/main.pub`, не примет ни одна установка.

Цена ошибки: сборка молча выпускает архив, который ни один хост не поставит, — узнаётся это уже на хосте, при
обновлении.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import sh_func

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[3]
TEXT = (ROOT / "build_release.sh").read_text(encoding="utf-8")


def _build_sig(tmp_path: Path, *, keys: bool, unsigned: str) -> tuple[subprocess.CompletedProcess[str], Path]:
    tree, out = tmp_path / "tree", tmp_path / "out"
    (tree / "awgbot" / "core" / "keys").mkdir(parents=True)
    out.mkdir()
    if keys:
        (tree / "awgbot" / "core" / "keys" / "main.pub").write_text("DUMMY\n", encoding="utf-8")
    (out / "awg-bot.tgz").write_bytes(b"DUMMY")              # архив уже собран шагом build_bot
    script = "\n".join(["set -euo pipefail", f'ROOT="{tree}"', f'OUT="{out}"', "log() { printf '%s\\n' \"$*\"; }",
                        sh_func(TEXT, "build_sig"), "build_sig"])
    got = subprocess.run(["bash", "-c", script], env={"PATH": "/usr/bin:/bin", "AWG_BUILD_UNSIGNED": unsigned},
                         capture_output=True, text=True, timeout=10)
    return got, out


@pytest.mark.parametrize("unsigned", ["0", "1"])
def test_a_tree_without_signing_keys_refuses_the_build_and_leaves_no_archive(tmp_path, unsigned):
    got, out = _build_sig(tmp_path, keys=False, unsigned=unsigned)
    assert got.returncode != 0, "сборка без ключей прошла"
    assert got.stderr.strip(), "отказ без слова"
    assert not (out / "awg-bot.tgz").exists(), "архив без ключей остался в каталоге сборки"


def test_a_tree_with_keys_builds_unsigned_by_the_explicit_word(tmp_path):
    got, out = _build_sig(tmp_path, keys=True, unsigned="1")
    assert got.returncode == 0, got.stderr
    assert (out / "awg-bot.tgz").exists()

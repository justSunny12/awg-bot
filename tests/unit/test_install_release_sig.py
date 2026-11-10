"""
Установщик и подпись выпуска (`awg-bot.tgz.sig`): из трубы он качает её рядом с
архивом (ассета нет или не скачался — без неё), сам не проверяет (при первой
установке ключей на хосте ещё нет) и, отдавая архив `awg-bot update` стоящей
установки, везёт подпись рядом с ним.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tests.conftest import fake_cmd, tmp_env

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
SRC = (ROOT / "install" / "awg-bot-install.sh").read_text(encoding="utf-8")


def _func(name: str) -> str:
    head = f"{name}() {{"
    assert head in SRC, f"нет функции {name}() — тест устарел"
    return head + SRC.split(head, 1)[1].split("\n}\n", 1)[0] + "\n}\n"


@pytest.mark.parametrize("signed", [True, False])
def test_the_archive_leaves_the_delivery_folder_with_its_signature(tmp_path, signed):
    src = tmp_path / "src"; src.mkdir()
    (src / "awg-bot.tgz").write_bytes(b"DUMMY-archive")
    if signed:
        (src / "awg-bot.tgz.sig").write_bytes(b"DUMMY-sig")
    prog = "set -euo pipefail\n" + _func("tgz_out_of_src") + f'TGZ="{src}/awg-bot.tgz"\ntgz_out_of_src\necho "$TGZ"\n'
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30, env=tmp_env(tmp_path))
    assert r.returncode == 0, r.stderr
    out = Path(r.stdout.strip())
    assert out.parent != src and out.name == "awg-bot.tgz" and out.read_bytes() == b"DUMMY-archive"
    sig = Path(str(out) + ".sig")
    assert sig.exists() == signed and (not signed or sig.read_bytes() == b"DUMMY-sig")


def test_both_handoffs_to_update_take_the_signature_along():
    assert SRC.count('case "$TGZ" in "$SRC_ROOT"/*) tgz_out_of_src ;; esac') == 2


def _pipe_block() -> str:
    start = "    # Подпись выпуска (ассет awg-bot.tgz.sig)"
    assert start in SRC, "нет блока подписи в режиме трубы — тест устарел"
    body = SRC[SRC.index(start):]
    return body[:body.index("\n    fi\n") + len("\n    fi\n")]


@pytest.mark.parametrize("asset", ["there", "absent", "empty"])
def test_the_piped_installer_fetches_the_signature_if_the_release_has_one(tmp_path, asset):
    bin_dir = tmp_path / "bin"; bin_dir.mkdir()
    body = {"there": 'printf DUMMY-sig > "$out"', "absent": 'printf partial > "$out"; exit 22',
            "empty": ': > "$out"'}[asset]
    fake_cmd(bin_dir / "curl", 'echo "$*" >> "$CALLS"\nout=""\n'
             'while [ $# -gt 0 ]; do [ "$1" = "-o" ] && out="$2"; shift; done\n' + body + "\n")
    tgz = tmp_path / "awg-bot.tgz"
    prog = ("set -euo pipefail\nlog() { echo \"LOG $*\"; }\n"
            f'TGZ="{tgz}"; TGZ_URL="https://example.invalid/awg-bot.tgz"\n' + _pipe_block() + "echo DONE\n")
    env = {**tmp_env(tmp_path), "CALLS": str(tmp_path / "calls")}
    env["PATH"] = f"{bin_dir}:{env['PATH']}"
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30, env=env)
    assert r.returncode == 0 and "DONE" in r.stdout, r.stdout + r.stderr        # нет подписи — не отказ
    call = (tmp_path / "calls").read_text(encoding="utf-8")
    assert call.rstrip().endswith("https://example.invalid/awg-bot.tgz.sig")
    assert "--connect-timeout 5" in call and "--max-time 10" in call
    sig = Path(str(tgz) + ".sig")
    if asset == "there":
        assert sig.read_bytes() == b"DUMMY-sig" and "LOG подпись выпуска: скачана" in r.stdout
    else:
        assert not sig.exists(), "недокачанная или пустая подпись осталась рядом с архивом"
        assert "LOG подпись выпуска: у выпуска её нет или она не скачалась" in r.stdout


def test_the_installer_itself_does_not_check_the_signature():
    """Первая установка: ключей на хосте ещё нет — модуль проверки установщик не зовёт."""
    assert "verify.py" not in SRC and "core/keys" not in SRC

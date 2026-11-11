"""Скрипты поставки под `set -euo pipefail`: конвейер с читателем, который выходит
раньше писателя (`… | grep -q`, `… | head -n1`), и вопросы без терминала.

Читатель, вышедший на первой строке, роняет писателя SIGPIPE, и под pipefail конвейер
«падает» кодом 141 — ровно тогда, когда строк больше одной. Так повторная установка
падала на хосте, где модуль DKMS собран под двумя ядрами: `dkms status … | grep -q .`
давало 141, «модуль уже добавлен» читалось как «нет», `dkms add` отказывал «DKMS tree
already contains…», и установка AmneziaWG срывалась. Повтор кита после прерванной
установки без терминала падал на «/dev/tty: No such device» вместо слов.

Цена ошибки: повторная установка и смена роли на любом хосте, где dkms печатает
больше строки, — отказ; повтор кита без терминала — отказ без объяснения.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from tests.conftest import fake_cmd
from tests.unit.test_install_existing import _HOST_PATHS, _HOST_RE, _Host, _existing_install_fragment, _lower_compat

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
KERNEL = ROOT / "install" / "awg-kernel-install.sh"
INSTALLER = ROOT / "install" / "awg-bot-install.sh"
# части awg-bot.sh (их он читает строками `. "$SELF_DIR/install/lib/…"`) — под его pipefail
LIBS = sorted((ROOT / "install" / "lib").glob("*.sh"))
# Ещё не переведены: их правит другая порция ветки (откат, прежний хост, обновление). Перечень
# закрыт в обе стороны: файл, где таких конвейеров не осталось, отсюда снимается.
PENDING = {"install/lib/rollback.sh", "install/lib/prevhost.sh", "install/lib/update.sh"}
EARLY_READER = re.compile(r"\|\s*(head\b|grep\s+-[A-Za-z]*q)")


def _pipefail_scripts() -> list[Path]:
    own = [p for p in sorted((ROOT / "install").glob("*.sh")) + [ROOT / "awg-bot.sh"]
           if re.search(r"^set -[a-z]*e[a-z]*u?o pipefail", p.read_text(encoding="utf-8"), re.M)]
    return own + LIBS


def _early_readers(path: Path) -> list[str]:
    out = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        code = line.split(" #", 1)[0] if not line.lstrip().startswith("#") else ""
        if EARLY_READER.search(code):
            out.append(f"{path.relative_to(ROOT)}:{n}: {line.strip()}")
    return out


def test_the_pipefail_scripts_are_the_expected_ones():
    names = {str(p.relative_to(ROOT)) for p in _pipefail_scripts()}
    assert {"install/awg-kernel-install.sh", "install/awg-bot-install.sh", "awg-bot.sh"} <= names, names


def test_no_pipeline_under_pipefail_ends_in_an_early_reader():
    found = [hit for p in _pipefail_scripts() if str(p.relative_to(ROOT)) not in PENDING for hit in _early_readers(p)]
    assert found == [], "конвейер в head/grep -q под pipefail:\n" + "\n".join(found)


def test_the_pending_list_is_closed_both_ways():
    clean = sorted(f for f in PENDING if not _early_readers(ROOT / f))
    assert clean == [], f"конвейеров не осталось — сними из PENDING: {clean}"


# ── dkms: модуль под двумя ядрами ───────────────────────────────────────────
def _dkms_check(tmp_path: Path, status: str) -> list[str]:
    """Проверка «модуль уже добавлен» из awg-kernel-install.sh под pipefail: dkms печатает
    строки по одной (как его скрипт), `run` пишет журнал команд."""
    src = KERNEL.read_text(encoding="utf-8")
    start = src.index('    if [[ -z "$(dkms status')
    block = src[start:src.index("\n    fi\n", start) + 8]
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    log = tmp_path / "calls.log"
    lines = "".join(f'echo "{ln}"; sleep 0.05\n' for ln in status.splitlines())
    fake_cmd(bin_ / "dkms", f'[ "$1" = status ] || {{ echo "dkms $*" >> "{log}"; exit 0; }}\n{lines}exit 0\n')
    prog = ("set -euo pipefail\nMODULE=amneziawg; mtag=3.1.20260906\n"
            f'run() {{ echo "$*" >> "{log}"; "$@"; }}\n' + block + "echo DONE\n")
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                       env={"PATH": f"{bin_}:/usr/bin:/bin"})
    assert r.returncode == 0 and r.stdout.strip() == "DONE", r.stdout + r.stderr
    return log.read_text().splitlines() if log.exists() else []


def test_a_module_built_for_two_kernels_is_not_added_again(tmp_path):
    two = ("amneziawg/3.1.20260906, 6.12.47-amd64, x86_64: installed\n"
           "amneziawg/3.1.20260906, 6.12.48-amd64, x86_64: installed\n")
    assert _dkms_check(tmp_path, two) == [], "модуль уже в дереве dkms, а его добавляют снова"


def test_a_module_not_in_the_tree_is_added(tmp_path):
    assert _dkms_check(tmp_path, "") == ["dkms add -m amneziawg -v 3.1.20260906", "dkms add -m amneziawg -v 3.1.20260906"]


def _kernel_funcs(tmp_path: Path, body: str) -> subprocess.CompletedProcess:
    src = KERNEL.read_text(encoding="utf-8")
    funcs = []
    for name in ("first_line", "state_get"):
        start = src.index(f"{name}() {{")
        end = src.index("}\n", start) + 2
        funcs.append(src[start:end])
    state = tmp_path / "awg.state"
    state.write_text("AWG_MODULE_TAG_BUILT=v1\n" * 3000 + "AWG_MODULE_TAG_BUILT=v2\n", encoding="utf-8")
    prog = f'set -euo pipefail\nAWG_STATE="{state}"\n' + "\n".join(funcs) + "\n" + body
    return subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30, env={"PATH": "/usr/bin:/bin"})


def test_the_first_of_many_matches_is_read_without_a_broken_pipe(tmp_path):
    """Совпадений больше буфера трубы: прежний `sed | head -n1` под pipefail ронял
    присваивание кодом 141; первая строка читается без конвейера."""
    r = _kernel_funcs(tmp_path, 'v="$(state_get AWG_MODULE_TAG_BUILT)"; echo "[$v]"\n')
    assert r.returncode == 0 and r.stdout == "[v1]\n", r.stdout + r.stderr


def test_no_match_is_empty_and_not_a_line(tmp_path):
    r = _kernel_funcs(tmp_path, 'v="$(state_get NOPE)"; echo "[$v]"; first_line "" | wc -c\n')
    assert r.returncode == 0 and r.stdout.split() == ["[]", "0"], r.stdout + r.stderr


# ── установщик без терминала ────────────────────────────────────────────────
def _remnant(tmp_path: Path, *, tty: str | None, yes: bool = False) -> tuple[subprocess.CompletedProcess, Path]:
    """Раздел «остаток прерванной установки»: каталог кода есть, рабочего venv нет.
    `tty` — что ответит терминал (None — терминала нет)."""
    src = INSTALLER.read_text(encoding="utf-8")
    frag = src[src.index("# Полу-остаток"):src.index('log "создаю каталоги')]
    tty_path = tmp_path / "tty"
    if tty is not None:
        tty_path.write_text(tty + "\n", encoding="utf-8")
    assert "/dev/tty" in frag
    frag = _lower_compat(frag.replace("/dev/tty", str(tty_path) if tty is not None else str(tmp_path / "нет" / "tty")),
                         "__a")
    inst = tmp_path / "opt" / "awg-bot"
    (inst / "awgbot").mkdir(parents=True)
    link = tmp_path / "awg-bot.link"
    prog = ("set -euo pipefail\n"
            f'INSTALL_DIR="{inst}"; SELF_LINK="{link}"; ASSUME_YES={1 if yes else 0}\n'
            "c_info=''; c_err=''; c_off=''\n"
            "log() { printf '[install] %s\\n' \"$*\"; }\n"
            "die() { printf '[install:ОШИБКА] %s\\n' \"$*\" >&2; exit 1; }\n" + frag + "echo CONTINUE_FRESH_INSTALL\n")
    return subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                          env={"PATH": "/usr/bin:/bin"}), inst


def test_a_remnant_without_a_terminal_is_cleaned_without_a_question(tmp_path):
    r, inst = _remnant(tmp_path, tty=None)
    assert r.returncode == 0 and "CONTINUE_FRESH_INSTALL" in r.stdout, r.stdout + r.stderr
    assert "/dev/tty" not in r.stderr and "No such" not in r.stderr, r.stderr
    assert f"[install] терминала нет — остаток прошлой установки в {inst} убираю и ставлю с нуля" in r.stdout
    assert not inst.exists()


def test_a_remnant_with_yes_is_cleaned_without_a_question(tmp_path):
    r, inst = _remnant(tmp_path, tty="n", yes=True)
    assert r.returncode == 0 and "(--yes)" in r.stdout and not inst.exists(), r.stdout + r.stderr


def test_a_remnant_with_a_terminal_still_asks(tmp_path):
    r, inst = _remnant(tmp_path, tty="n")
    assert r.returncode == 1 and "прервано" in r.stderr and inst.exists(), r.stdout + r.stderr
    (tmp_path / "y").mkdir()
    r, inst = _remnant(tmp_path / "y", tty="")
    assert r.returncode == 0 and not inst.exists(), "ответ по умолчанию — «да»"


def test_the_menu_over_a_working_install_without_a_terminal_refuses_in_words(tmp_path):
    host = _Host(tmp_path)
    host.installed("3.0.0", "client")
    frag = _existing_install_fragment()
    for p in _HOST_PATHS:
        assert p in frag
    frag = _HOST_RE.sub(lambda m: f"{host.root}{m.group(0)}", frag)
    frag = _lower_compat(frag.replace("/dev/tty", str(tmp_path / "нет" / "tty")), "__a")
    prog = ("set -euo pipefail\n"
            f'INSTALL_DIR="{host.install}"; ETC_DIR="{host.etc}"; DATA_DIR="{host.data}"; SELF_LINK="{host.link}"\n'
            "c_info=''; c_err=''; c_off=''\n"
            "log() { printf '[install] %s\\n' \"$*\"; }\n"
            "die() { printf '[install:ОШИБКА] %s\\n' \"$*\" >&2; exit 1; }\n"
            f'ROLE="client"; EXTRA=(); TGZ="{host.archive("3.1.0")}"; SRC_ROOT=""\n' + frag)
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                       env={"PATH": f"{host.bin}:/usr/bin:/bin", "CALLS": str(host.log), "TAR_VERSION": host.tar_version,
                            "TAR_FROM": "", "TMPDIR": str(host.tmpdir)})
    assert r.returncode == 1, r.stdout + r.stderr
    assert (f"[install:ОШИБКА] спросить негде (нет терминала): awg-bot уже установлен в {host.install} — обновить: "
            "sudo awg-bot update; снести и поставить заново — этот же установщик в терминале") in r.stderr, r.stderr
    assert host.updates() == [] and host.install.exists(), "без выбора что-то сделано"

"""Возврат на прежнюю версию без «Broken pipe» в журнале: списки, которые цикл
может бросить на полпути (перечень файлов хоста в install/lib/prevetc.sh,
значения meta снимка в rollback.sh, имя интерфейса юнита в prevhost.sh),
читаются целиком до разбора, а не процесс-подстановкой или конвейером в head.

Прогон — как в юните systemd: сигнал обрыва канала игнорируется (`trap '' PIPE`
здесь, IgnoreSIGPIPE=yes там), и писатель, чей читатель ушёл, не умирает тихо, а
печатает «write error: Broken pipe». Писателю дан вывод больше буфера канала:
так он заведомо пишет после ухода читателя.

Цена ошибки: «prevetc.sh: line 38: printf: write error: Broken pipe» четырежды в
журнале отката на загрузке (стенд) — шум, который выглядит ошибкой возврата.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tests.botscript import flat
from tests.unit.test_reserve_uninstall import _func

pytestmark = pytest.mark.unit

LONG = "a" * 96
MANY = 3000          # строк по ~100 байт — в несколько раз больше буфера канала


def _run(body: str) -> subprocess.CompletedProcess:
    prog = "set -euo pipefail\ntrap '' PIPE\n" + body
    return subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=60,
                          env={"PATH": "/usr/bin:/bin"})


def test_the_host_list_entry_is_found_without_a_broken_pipe():
    writer = ('prev_host_files() { printf "%s\\n" "dnsmasq /etc/dnsmasq.d awgbot-*.conf"; local i; '
              f'for ((i = 0; i < {MANY}; i++)); do printf "%s\\n" "k$i /{LONG} *"; done; }}\n')
    r = _run(writer + _func(flat(), "ph_entry") + '\ne="$(ph_entry dnsmasq)"; echo "entry=[$e]"\n'
             'if ph_entry nope >/dev/null; then echo nope=found; else echo nope=none; fi\n')
    assert r.returncode == 0, r.stdout + r.stderr
    assert "entry=[dnsmasq /etc/dnsmasq.d awgbot-*.conf]" in r.stdout and "nope=none" in r.stdout, r.stdout
    assert "Broken pipe" not in r.stderr and r.stderr == "", r.stderr


def test_an_empty_host_list_has_no_entries():
    """У шлюза перечня нет: пустая строка «<<<» не должна стать записью с пустым ключом."""
    r = _run("prev_host_files() { return 0; }\n" + _func(flat(), "ph_entry")
             + '\nif ph_entry "" >/dev/null; then echo found; else echo none; fi\n')
    assert r.stdout.strip() == "none", r.stdout + r.stderr


def test_a_value_of_the_snapshot_meta_is_read_without_a_broken_pipe(tmp_path):
    (tmp_path / "meta").write_text("PREV=4.2.0\n" + f"PREV={LONG}\n" * MANY, encoding="utf-8")
    r = _run(f'PREV_DATA="{tmp_path}"\n' + _func(flat(), "prev_data_get")
             + '\nv="$(prev_data_get PREV)"; echo "v=[$v]"; w="$(prev_data_get NOPE)"; echo "w=[$w]"\n')
    assert r.returncode == 0 and "v=[4.2.0]" in r.stdout and "w=[]" in r.stdout, r.stdout + r.stderr
    assert r.stderr == "", r.stderr


def test_a_value_of_a_missing_meta_is_empty(tmp_path):
    r = _run(f'PREV_DATA="{tmp_path}/none"\n' + _func(flat(), "prev_data_get")
             + '\nv="$(prev_data_get PREV)"; echo "v=[$v]"\n')
    assert r.returncode == 0 and "v=[]" in r.stdout, r.stdout + r.stderr


def test_the_interface_of_a_unit_is_read_without_a_broken_pipe(tmp_path):
    unit = tmp_path / "awg-bot-routing.service"
    unit.write_text("[Service]\n" + "Environment=LINK_IF=awglink\n" * (MANY * 4), encoding="utf-8")
    r = _run(f'UNIT_PATH="{tmp_path}/awg-bot.service"\n' + _func(flat(), "iface_of_unit")
             + '\nn="$(iface_of_unit awg-bot-routing.service)"; echo "n=[$n]"\n')
    assert r.returncode == 0 and "n=[awglink]" in r.stdout, r.stdout + r.stderr
    assert r.stderr == "", r.stderr


def test_the_snapshot_copy_loops_do_not_read_a_list_they_may_leave():
    """Циклы, которые выходят раньше конца (`return 1` на отказе копирования),
    читают свой список из переменной, а не из процесс-подстановки."""
    src = flat()
    for name in ("ph_entry", "prev_host_copy", "prev_host_stage"):
        body = _func(src, name)
        assert "< <(" not in body, f"{name}: список читается процесс-подстановкой, а цикл может уйти раньше"
    copy = _func(src, "prev_data_copy")
    assert "prev_data_db_files |" not in copy and "| while" not in copy, copy

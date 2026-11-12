"""Срез расширений awg-quick в скрипте зоны (install/reserve-zone-setup.sh: `clone_setconf`,
`write_setconf`, `link_sides_up` — помощник `quick_strip`) — то же правило, что у
гостевого экземпляра (`awgbot/infra/awg/quickstrip.py::strip_quick`): Address, MTU, DNS,
Table, хуки Pre*/Post* и SaveConfig — только в `[Interface]`, без учёта регистра; строки
— без пробелов по краям.

На образцах конфигов клона (те же, что у среза гостевого экземпляра) вывод скрипта
совпадает со `strip_quick` байт в байт; конфиг для `awg setconf` в хранилище — тот же
срез (перевод строки в конце — один, как печатает `printf`); стороны линков шлюзов —
тем же срезом. Конфиг не по форме, не UTF-8 или без python — отказ, как прежде.

Цена ошибки: два разных среза одного конфига — клон, поднятый скриптом при переезде, и
он же, перезапущенный гостем, получают разные конфиги; хук или SaveConfig в конфиге
основы — `awg setconf` в зоне отвергает файл, клон не поднимается, пользователи основы
на резерве без VPN.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from awgbot.infra.awg.quickstrip import strip_quick
from tests.unit.test_awg_guest_setconf_strip import HOOKED, SAMPLES
from tests.unit.test_reserve_zone_review import _Zone
from tests.zoneuser import fake_guest_user

pytestmark = pytest.mark.unit

SCRIPT = Path(__file__).resolve().parents[2] / "install" / "reserve-zone-setup.sh"
TEXT = SCRIPT.read_text(encoding="utf-8")
LIB = TEXT[:TEXT.rindex('\ncase "${1:-}" in')]
ALL = {**SAMPLES, **HOOKED}


def _clone_setconf(tmp: Path, raw: bytes, *, py: bool = True) -> subprocess.CompletedProcess:
    """`clone_setconf awg0` по конфигу `raw` в хранилище; вывод — байтами."""
    bin_dir = tmp / "bin"
    bin_dir.mkdir(exist_ok=True)
    fake_guest_user(bin_dir)
    awg = tmp / "run" / "awg"
    awg.mkdir(parents=True, exist_ok=True)
    (awg / "awg0.conf").write_bytes(raw)
    driver = LIB + "\n" + ('' if py else 'PY=""\n') + "clone_setconf awg0\n"
    env = {"PATH": f"{bin_dir}:{os.path.dirname(sys.executable)}:/usr/bin:/bin", "RSV_ZONE": "awgtst-none",
           "RSV_RUN": str(tmp / "run"), "RSV_VAR": str(tmp / "var"), "RSV_STATE_DIR": str(tmp / "state"),
           "INSTALL_DIR": str(tmp / "opt")}
    return subprocess.run(["bash", "-c", driver], capture_output=True, timeout=30, env=env)


@pytest.mark.parametrize("name", sorted(ALL))
def test_the_clone_strip_of_the_script_is_the_strip_of_the_guest(tmp_path, name):
    text = ALL[name]
    r = _clone_setconf(tmp_path, text.encode("utf-8"))
    assert r.returncode == 0, r.stderr.decode()
    assert r.stdout == strip_quick(text).encode("utf-8")


@pytest.mark.parametrize("name", sorted(ALL))
def test_the_setconf_file_in_the_store_is_the_same_strip(tmp_path, name):
    zone = _Zone(tmp_path)
    awg = zone.run_dir / "awg"
    awg.mkdir(parents=True)
    (awg / "awg0.conf").write_bytes(ALL[name].encode("utf-8"))
    r = zone.run("write_setconf awg0", INSTALL_DIR=str(tmp_path / "opt"))
    assert r.returncode == 0, r.stderr
    assert (awg / "awg0.setconf").read_bytes() == strip_quick(ALL[name]).rstrip("\n").encode("utf-8") + b"\n"


@pytest.mark.parametrize("name", sorted(ALL))
def test_a_link_side_gets_the_same_strip(tmp_path, name):
    zone = _Zone(tmp_path)
    zone.links.mkdir()
    (zone.links / "awglink1.conf").write_bytes(ALL[name].encode("utf-8"))
    r = zone.run("link_sides_up")
    assert r.returncode == 0 and "ВНИМАНИЕ" not in r.stdout, r.stdout + r.stderr
    assert (zone.setconfs / "last.conf").read_bytes() == strip_quick(ALL[name]).encode("utf-8")


@pytest.mark.parametrize("raw", [b"[Interface]\nAddress = 10.8.1.1/24\n",            # без закрытого ключа
                                 b"[Interface]\nPrivateKey = DUMMY\n$(id)\n",          # строка не по форме
                                 b"[Interface]\nPrivateKey = DUMMY\n# \xff\n"])         # не UTF-8
def test_a_clone_config_out_of_form_is_refused_as_before(tmp_path, raw):
    r = _clone_setconf(tmp_path, raw)
    assert r.returncode != 0 and r.stdout == b""


def test_without_python_the_clone_strip_refuses(tmp_path):
    r = _clone_setconf(tmp_path, SAMPLES["plain"].encode("utf-8"), py=False)
    assert r.returncode != 0 and r.stdout == b""

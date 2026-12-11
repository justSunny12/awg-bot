"""Пометка «вручную» пакета с программой резолвера шлюза (install/routing-gw-setup.sh, `dns_pkg_manual`).

Владельца программы спрашивают у dpkg (`dpkg-query -S` читает его базу целиком) только тогда, когда файл состояния
apt говорит, что пакет программы (dnsmasq-base) стоит с флагом «авто»; путь программы — настоящий (`readlink -f`): при merged-/usr
`/sbin/dnsmasq` — ссылка на `/usr/sbin/dnsmasq`, и по ссылке владельца не найти.

Прогон — фрагмент скрипта под bash с подставными dpkg-query и apt-mark.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[3]
AUTO = "Package: dnsmasq-base\nArchitecture: amd64\nAuto-Installed: 1\n"


def _fn(name: str) -> str:
    src = (ROOT / "install" / "routing-gw-setup.sh").read_text(encoding="utf-8")
    start = src.index(f"{name}() {{")
    return src[start:src.index("\n}\n", start) + 3]


def _run(tmp_path: Path, states: str | None) -> tuple[subprocess.CompletedProcess, list[str]]:
    real = tmp_path / "usr" / "sbin"
    real.mkdir(parents=True)
    (real / "dnsmasq").write_text("#!/bin/sh\n", encoding="utf-8")
    (real / "dnsmasq").chmod(0o755)
    (tmp_path / "sbin").symlink_to(real)               # merged-/usr: /sbin → usr/sbin
    fake = tmp_path / "fake"
    fake.mkdir()
    log = tmp_path / "calls"
    for prog, out in (("dpkg-query", "dnsmasq-base: /usr/sbin/dnsmasq"), ("apt-mark", "")):
        (fake / prog).write_text(f'#!/bin/sh\necho "{prog} $*" >> "{log}"\n'
                                 + (f'echo "{out}"\n' if out else ""), encoding="utf-8")
        (fake / prog).chmod(0o755)
    st = tmp_path / "extended_states"
    if states is not None:
        st.write_text(states, encoding="utf-8")
    prog = ('set -euo pipefail\nsay() { printf "%s\\n" "$*"; }\nrun_t() { shift; "$@"; }\n'
            f'APT_STATES="{st}"\n' + _fn("dns_pkg_manual") + "dns_pkg_manual\n")
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                       env={"PATH": f"{tmp_path / 'sbin'}:{fake}:/usr/bin:/bin"})
    calls = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    return r, calls


def test_an_auto_installed_owner_is_asked_by_the_real_path_and_marked(tmp_path):
    r, calls = _run(tmp_path, AUTO)
    assert r.returncode == 0, r.stderr
    real = (tmp_path / "usr" / "sbin" / "dnsmasq").resolve()
    assert calls == [f"dpkg-query -S {real}", "apt-mark manual dnsmasq-base"], calls


@pytest.mark.parametrize("states", ["Package: dnsmasq-base\nArchitecture: amd64\nAuto-Installed: 0\n",
                                    "Package: dnsutils\nAuto-Installed: 1\n\nPackage: dnsmasq-base\n",
                                    "Package: dnsmasq\nAuto-Installed: 1\n\nPackage: dnsmasq-base\nAuto-Installed: 0\n",
                                    None],
                         ids=["flag-0", "other-auto", "service-package-auto", "no-file"])
def test_without_an_auto_flag_dpkg_is_not_asked(tmp_path, states):
    r, calls = _run(tmp_path, states)
    assert r.returncode == 0, r.stderr
    assert calls == [], calls

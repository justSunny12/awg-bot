"""
install/reserve-gw-setup.sh (линк шлюза к резерву) и quorum-probe-setup.sh
(ответчики кворума на шлюзе): данные, которые могли бы стать текстом таблицы
nftables или чужим конфигом.

- `ipv4_list`: в элементы наборов `rsv_open4`/`rsv_admin4` идут только адреса
  и подсети IPv4 — из состояния, окружения и аргумента; `0.0.0.0/0;`, `x}`,
  имена отбрасываются;
- `--open`: в состояние и в набор — только цифры, точки, «/» и запятые;
- `--up`: конфиг берётся копией в `RSV_CONF_DIR/.conf-in.*` — проверяется и
  ставится копия, подмена файла по названному пути после взятия копии на
  установленное не влияет, копия убирается при любом выходе;
- `resp_set` (quorum-probe-setup.sh): в набор `resp4` — только адрес/длина из
  `AllowedIPs` конфигов зондов.

Цена ошибки: «;» или «}» в тексте таблицы — правило, которое никто не писал
(пересылка с линка резерва в локальную сеть шлюза), или отказ `nft -f` всей
таблицы — шлюз без защиты входа с линка резерва. Конфиг, подменённый после
проверки, — `PostUp` от root при подъёме линка.

Скрипт идёт целиком под sh с подставными программами (`tests/unit/
test_reserve_gw_script.py`: `_Gw`); всё — во временном каталоге теста.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from tests.conftest import SH, fake_cmd
from tests.unit.test_reserve_gw_script import CONF, _Gw, _set

pytestmark = pytest.mark.unit

QUORUM = Path(__file__).resolve().parents[2] / "install" / "quorum-probe-setup.sh"


@pytest.fixture()
def gw(tmp_path):
    return _Gw(tmp_path)


def _elements(prog: str, name: str) -> list[str]:
    m = re.search(r"elements = \{ (.*?) \}", _set(prog, name))
    return [e.strip() for e in m.group(1).split(",")] if m else []


def _state(gw) -> dict:
    return dict(line.split("=", 1) for line in gw.state.read_text(encoding="utf-8").splitlines() if "=" in line)


# ── ipv4_list: элементы наборов ──────────────────────────────────────────────
def test_the_open_set_from_the_state_takes_only_ipv4_addresses_and_nets(gw):
    """Состояние правили мимо скрипта: в наборе — только адреса и подсети."""
    assert gw.up_with().returncode == 0
    gw.state.write_text("open=1\nsrc=10.1.0.0/16,0.0.0.0/0;,x},vps.example.org,192.0.2.5,}flush ruleset\n"
                        "admins=\ntg=0\n", encoding="utf-8")
    gw.up.unlink()
    r = gw.run("--reassert")
    assert r.returncode == 0, r.stdout + r.stderr
    prog = gw.prog()
    assert _elements(prog, "rsv_open4") == ["10.1.0.0/16", "192.0.2.5"], _set(prog, "rsv_open4")
    assert "flush ruleset" not in prog and "vps.example" not in prog and ";" not in _set(prog, "rsv_open4")


def test_the_admin_set_takes_only_ipv4_addresses_and_nets(gw):
    r = gw.up_with(ADMIN_IPS="10.9.1.2,10.9.1.3/32;,evil},admin.example.org")
    assert r.returncode == 0, r.stdout + r.stderr
    prog = gw.prog()
    assert _elements(prog, "rsv_admin4") == ["10.9.1.2"], _set(prog, "rsv_admin4")
    assert "evil" not in prog and "admin.example" not in prog


def test_lawful_open_and_admin_sets_are_as_before(gw):
    gw.up_with(ADMIN_IPS="10.9.1.2,10.9.1.3")
    gw.run("--open", "10.9.1.0/24,192.168.68.0/24")
    gw.up.unlink()
    assert gw.run("--reassert").returncode == 0
    prog = gw.prog()
    assert _elements(prog, "rsv_open4") == ["10.9.1.0/24", "192.168.68.0/24"]
    assert _elements(prog, "rsv_admin4") == ["10.9.1.2", "10.9.1.3"]


# ── --open ───────────────────────────────────────────────────────────────────
def test_open_cleans_its_argument_before_the_state_and_the_set(gw):
    gw.up_with()
    r = gw.run("--open", "10.9.1.0/24;touch pwn},x")
    assert r.returncode == 0, r.stdout + r.stderr
    src = _state(gw)["src"]
    assert set(src) <= set("0123456789./,"), f"в состоянии чужие знаки: {src!r}"
    assert "nft add element inet awg_rsv_guard rsv_open4 { 10.9.1.0/24 }" in gw.calls(), gw.calls()
    assert not list(gw.tmp.glob("pwn*"))


def test_open_with_nothing_lawful_is_refused_and_the_state_is_kept(gw):
    gw.up_with()
    gw.run("--open", "10.9.1.0/24")
    before = gw.state.read_text(encoding="utf-8")
    r = gw.run("--open", "x};flush ruleset")
    assert r.returncode != 0 and "нет подсетей" in r.stdout + r.stderr, r.stdout + r.stderr
    assert gw.state.read_text(encoding="utf-8") == before
    assert not any(c.startswith("nft add element") for c in gw.calls()), gw.calls()


# ── --up: одна копия ─────────────────────────────────────────────────────────
def _swapping_install(gw, src: Path) -> None:
    """`install` подставной: при SWAP сначала подменяет файл по названному пути
    (подмена после проверки), потом копирует, как настоящий."""
    fake_cmd(gw.bin / "install",
             f'echo "install $*" >> {gw.log}\n'
             f'[ -z "${{SWAP:-}}" ] || printf "%s" "$SWAP" > "{src}"\n'
             'for last; do :; done\n'
             's=""; prev=""; for a; do [ "$a" = "$last" ] && s="$prev"; prev="$a"; done\n'
             'mkdir -p "$(dirname "$last")" && cp "$s" "$last"\nexit 0\n')


def test_up_installs_the_checked_copy_even_if_the_path_is_swapped(gw):
    src = gw.tmp / "in.conf"
    _swapping_install(gw, src)
    evil = CONF.replace("Table = off\n", "Table = off\nPostUp = touch pwn\n")
    r = gw.up_with(SWAP=evil)
    assert r.returncode == 0, r.stdout + r.stderr
    assert src.read_text(encoding="utf-8") == evil, "сценарий не тот: подмены не было"
    installed = (gw.etc / "awgrsv.conf").read_text(encoding="utf-8")
    assert installed == CONF and "PostUp" not in installed, "поставлен не проверенный текст"
    assert str(src) not in " ".join(c for c in gw.calls() if c.startswith("install")), "ставился названный путь"


@pytest.mark.parametrize("good", [True, False], ids=["installed", "refused"])
def test_up_leaves_no_copy_behind(gw, good):
    """Внутри копии — закрытый ключ и PSK линка: прочь после установки и после
    отказа проверки."""
    r = gw.up_with(CONF if good else CONF.replace("Table = off\n", "Table = off\nPostUp = id\n"))
    assert (r.returncode == 0) is good, r.stdout + r.stderr
    left = [p.name for p in gw.etc.glob(".conf-in.*")]
    assert left == [], f"копия конфига линка осталась: {left}"
    assert ((gw.etc / "awgrsv.conf").exists()) is good


def test_up_with_a_nasty_file_name_installs_it_and_runs_nothing(gw):
    src = gw.tmp / "x';touch pwn;'.conf"
    src.write_text(CONF, encoding="utf-8")
    r = gw.run("--up", str(src))
    assert r.returncode == 0, r.stdout + r.stderr
    assert not list(gw.tmp.glob("pwn*"))
    assert (gw.etc / "awgrsv.conf").read_text(encoding="utf-8") == CONF


# ── quorum-probe-setup.sh: resp_set ──────────────────────────────────────────
def _resp_set(tmp_path: Path, confs: dict[str, str]) -> str:
    text = QUORUM.read_text(encoding="utf-8")
    fns = []
    for name in ("conf_val", "resp_set"):
        m = re.search(rf"^{name}\(\) \{{.*?^\}}$", text, re.S | re.M)
        assert m, f"в quorum-probe-setup.sh нет функции {name}()"
        fns.append(m.group(0))
    d = tmp_path / "conf"; d.mkdir()
    for name, body in confs.items():
        (d / name).write_text(body, encoding="utf-8")
    r = subprocess.run([SH, "-c", f'CONF_DIR="{d}"\n' + "\n".join(fns) + "\nresp_set\n"],
                       capture_output=True, text=True, timeout=20, env={"PATH": "/usr/bin:/bin"}, cwd=tmp_path)
    assert r.returncode == 0, r.stderr
    return r.stdout


def test_resp_set_takes_only_address_and_length(tmp_path):
    out = _resp_set(tmp_path, {
        "a.conf": "[Peer]\nAllowedIPs = 169.254.88.1/32\n",
        "b.conf": "[Peer]\nAllowedIPs = 169.254.88.2/32; flush ruleset\n",
        "c.conf": "[Peer]\nAllowedIPs = 169.254.88.3/32 }\n",
        "d.conf": "[Peer]\nAllowedIPs = probe.example.org\n",
        "e.conf": "[Peer]\nAllowedIPs = 169.254.88.65\n",
    })
    assert out.split() == ["169.254.88.1/32", "169.254.88.65"], out
    assert "flush" not in out and "}" not in out

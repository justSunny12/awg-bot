"""`sshd_ports_fact` (install/lib/prevhost.sh) — по правилу службы хоста: сокеты настоящего sshd; их нет, а
ssh.socket запущен или включён — порты юнита сокета, которые держит процесс 1; и их нет — `sshd -T` (перед ним —
каталог /run/sshd, как его завёл бы юнит службы).

Цена ошибки: на Ubuntu 24.04 с сокетом systemd `sshd -T` без /run/sshd падает, и откат говорит «порт sshd по факту
не узнан» — фильтр SSH-доступа строится по порту из настроек, который мог смениться: вход закрыт. Порт, который
только назван в юните сокета (не перезапущен), или сокет процесса, назвавшегося sshd, — откат запишет порт, на
котором никто не слушает. Каталог, который уже есть, — чужой: его права не трогаются.
"""
from __future__ import annotations

import stat
import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import ROOT, fake_cmd, sh_func, tmp_env

SSHD_PID = "4242"


def held_by_init(*ports: int) -> str:
    """Сокеты `ss`, которые держит systemd (процесс 1) — так выглядят порты запущенного юнита сокета."""
    return "".join(f'LISTEN 0 4096 0.0.0.0:{p} 0.0.0.0:* users:(("systemd",pid=1,fd=50))\n' for p in ports)


SS_SYSTEMD = held_by_init(22)
SS_SSHD = f'LISTEN 0 128 0.0.0.0:2222 0.0.0.0:* users:(("sshd",pid={SSHD_PID},fd=3))\n'


def _run(tmp_path: Path, listen: str, *, sshd_t: str = "", sshd_rc: int = 255, ss: str = SS_SYSTEMD,
         active: int = 1, enabled: int = 0, privsep: bool = False, uid: int = 0,
         show_rc: int = 0) -> tuple[int, list[str], list[str]]:
    """`listen` — адреса юнита сокета (`Listen` в `systemctl show`), `active`/`enabled` — 0, если юнит сокета
    запущен / включён (коды `is-active`/`is-enabled`), `show_rc` — код `systemctl show`, `ss` — сокеты на прослушке (`SSHD_PID` — sshd по /proc, его действующий uid —
    `uid`); `privsep` — `sshd -T` без каталога `run/sshd` (под `tmp_path`) отказывает, как настоящий. Каталог
    /run/sshd хоста прогон не трогает: путь — под `tmp_path`. Ответ — код, порты и вызовы `systemctl`."""
    text = (ROOT / "install/lib/prevhost.sh").read_text(encoding="utf-8")
    run = tmp_path / "run" / "sshd"
    run.parent.mkdir(parents=True, exist_ok=True)
    bin_dir = tmp_path / "bin"
    env = tmp_env(tmp_path, bin_dir)
    out_file = tmp_path / "listen.txt"
    state = (f"ActiveState={'active' if active == 0 else 'inactive'}\n"
             f"UnitFileState={'enabled' if enabled == 0 else 'disabled'}\n")
    out_file.write_text(state + "".join(f"Listen={ln}\n" for ln in listen.splitlines()), encoding="utf-8")
    calls = tmp_path / "systemctl.calls"
    calls.write_text("", encoding="utf-8")
    proc = tmp_path / "proc" / SSHD_PID
    proc.mkdir(parents=True)
    (proc / "exe").symlink_to("/usr/sbin/sshd")
    (proc / "status").write_text(f"Name:\tsshd\nUid:\t0\t{uid}\t{uid}\t{uid}\n", encoding="utf-8")
    fake_cmd(bin_dir / "ss", f"printf '%s' '{ss}'\n")
    fake_cmd(bin_dir / "systemctl", f"""echo "$*" >> '{calls}'
case "$1" in
  is-active) exit {active} ;;
  is-enabled) exit {enabled} ;;
  show) cat '{out_file}'; exit {show_rc} ;;
  *) exit 1 ;;
esac
""")
    guard = f"[ -d '{run}' ] || {{ echo 'Missing privilege separation directory' >&2; exit 255; }}\n" if privsep else ""
    fake_cmd(bin_dir / "sshd", f"{guard}printf '%s' '{sshd_t}'\nexit {sshd_rc}\n")
    script = "\n".join(["set -euo pipefail", f"PROC_DIR='{tmp_path}/proc'", f"SSHD_RUN_DIR='{run}'",
                        *(sh_func(text, f) for f in ("sshd_is_real", "sshd_socket_ports", "sshd_unit_up", "sshd_unit_ports",
                                                     "sshd_ports_fact")),
                        "rc=0; sshd_ports_fact || rc=$?; echo \"rc=$rc\""])
    done = subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True, timeout=30)
    lines = done.stdout.split()
    assert lines, done.stderr
    return int(lines[-1].removeprefix("rc=")), lines[:-1], calls.read_text(encoding="utf-8").splitlines()


def _ports(tmp_path: Path, listen: str, **kw) -> tuple[int, list[str]]:
    rc, ports, _ = _run(tmp_path, listen, **kw)
    return rc, ports


@pytest.mark.parametrize("listen, ss, ports", [
    ("[::]:22 (Stream)\n", SS_SYSTEMD, ["22"]),
    ("0.0.0.0:2222 (Stream)\n[::]:2222 (Stream)\n", held_by_init(2222), ["2222"]),
    ("[::]:22 (Stream)\n0.0.0.0:2222 (Stream)\n", held_by_init(22, 2222), ["22", "2222"]),
    ("0.0.0.0:2222%eth0 (Stream)\n", held_by_init(2222), ["2222"]),
])
def test_the_ports_come_from_the_socket_unit_even_when_sshd_t_fails(tmp_path, listen, ss, ports):
    assert _ports(tmp_path, listen, ss=ss) == (0, ports)


def test_an_empty_socket_unit_falls_back_to_sshd_t(tmp_path):
    assert _ports(tmp_path, "", sshd_t="port 2200\n", sshd_rc=0) == (0, ["2200"])


def test_nothing_from_the_unit_and_a_failing_sshd_t_is_unknown(tmp_path):
    assert _ports(tmp_path, "") == (1, [])


def test_with_sockets_of_the_real_sshd_the_socket_unit_is_not_asked(tmp_path):
    """Служба хоста берёт порты юнита сокета, только когда сокетов sshd нет, — не объединением."""
    rc, ports, calls = _run(tmp_path, "[::]:22 (Stream)\n", ss=SS_SYSTEMD + SS_SSHD)
    assert (rc, ports) == (0, ["2222"])
    assert calls == [], calls


@pytest.mark.parametrize("ss", [
    "",                                                                          # порт юнита никто не держит
    'LISTEN 0 4096 0.0.0.0:2200 0.0.0.0:* users:(("systemd",pid=4243,fd=50))\n',  # держит не процесс 1
    held_by_init(631),                                                           # процесс 1 держит другой порт
])
def test_a_port_named_by_the_unit_but_not_held_by_init_is_not_a_fact(tmp_path, ss):
    assert _ports(tmp_path, "0.0.0.0:2200 (Stream)\n", ss=ss, sshd_t="port 2201\n", sshd_rc=0) == (0, ["2201"])


def test_a_refusing_systemctl_show_is_unknown_without_sshd_t(tmp_path):
    """Отказ `systemctl show` — «не узнать», как у службы хоста, а не запасной `sshd -T`."""
    assert _ports(tmp_path, "", sshd_t="port 2200\n", sshd_rc=0, active=0, show_rc=1) == (1, [])


def test_a_sshd_process_without_effective_uid_0_is_not_sshd(tmp_path):
    assert _ports(tmp_path, "", ss=SS_SSHD, uid=1000, active=1, enabled=1) == (1, [])
    assert _ports(tmp_path / "root", "", ss=SS_SSHD, uid=0, active=1, enabled=1) == (0, ["2222"])


def test_a_holder_named_sshd_among_others_counts_when_it_is_real(tmp_path):
    line = (f'LISTEN 0 128 0.0.0.0:2222 0.0.0.0:* users:(("sshd",pid=999,fd=3),'
            f'("sshd",pid={SSHD_PID},fd=3))\n')
    assert _ports(tmp_path, "", ss=line, active=1, enabled=1) == (0, ["2222"])


def test_a_running_socket_unit_that_is_not_enabled_still_names_its_ports(tmp_path):
    assert _ports(tmp_path, "0.0.0.0:2200 (Stream)\n", ss=held_by_init(2200), active=0, enabled=1) == (0, ["2200"])


@pytest.mark.parametrize("ss, got", [(held_by_init(2200), (1, [])), (held_by_init(2200) + SS_SSHD, (0, ["2222"]))])
def test_a_socket_unit_neither_running_nor_enabled_is_not_asked(tmp_path, ss, got):
    assert _ports(tmp_path, "0.0.0.0:2200 (Stream)\n", ss=ss, active=1, enabled=1) == got


# ── каталог /run/sshd перед запасным `sshd -T` ───────────────────────────────
def test_without_the_directory_it_is_made_before_the_fallback_and_the_port_is_known(tmp_path):
    assert _ports(tmp_path, "", sshd_t="port 2200\n", sshd_rc=0, privsep=True) == (0, ["2200"])
    assert stat.S_IMODE((tmp_path / "run" / "sshd").stat().st_mode) == 0o755


def test_an_existing_directory_is_not_touched(tmp_path):
    run = tmp_path / "run" / "sshd"
    run.mkdir(parents=True)
    run.chmod(0o711)
    assert _ports(tmp_path, "", sshd_t="port 2200\n", sshd_rc=0, privsep=True) == (0, ["2200"])
    assert stat.S_IMODE(run.stat().st_mode) == 0o711, "права чужого каталога изменены"


def test_a_directory_that_cannot_be_made_leaves_the_port_unknown(tmp_path):
    (tmp_path / "run").mkdir()
    (tmp_path / "run" / "sshd").write_text("не каталог\n", encoding="utf-8")
    assert _ports(tmp_path, "", sshd_t="port 2200\n", sshd_rc=0, privsep=True) == (1, [])


def test_the_directory_is_not_made_when_the_socket_unit_names_its_ports(tmp_path):
    assert _ports(tmp_path, "0.0.0.0:2222 (Stream)\n", ss=held_by_init(2222), privsep=True) == (0, ["2222"])
    assert not (tmp_path / "run" / "sshd").exists(), "каталог заведён без нужды в `sshd -T`"

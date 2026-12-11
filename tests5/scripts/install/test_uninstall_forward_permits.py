"""Удаление установки сервера снимает все наши разрешения пересылки в чужой цепочке FORWARD — по
метке и форме (`-s|-d <сеть> -m comment --comment awg-bot -j ACCEPT`), спецификацией, с VPN-транзитом
и без. `awg-bot uninstall` (хвост после остановки службы хоста) — вместе с таблицей защиты: её сняли
или её нет — сняты и строки, администратор её оставил — строки остаются (интерфейсы с пользователями
и маскарад работают дальше). Установщик со сносом прошлой установки снимает их всегда. Чужие строки,
в том числе той же формы без метки и помеченные другой формы, остаются.

Цена ошибки: разрешение пользователей VPN переживает удаление установки в чужой цепочке (а после
сохранения правил соседом — и перезагрузку); снятие без метки — чужое правило AmneziaWG.
"""
from __future__ import annotations

import subprocess

import pytest

from tests5.kit.shell import core_globals
from tests5.scripts import _parts
from tests5.scripts._parts import CLI, _func, _Host, _rooted, _wipe, tail_part

pytestmark = pytest.mark.unit

LISTING = "\n".join([
    "-P FORWARD DROP",
    "-A FORWARD -s 10.8.1.0/24 -m comment --comment awg-bot -j ACCEPT",
    '-A FORWARD -d 10.8.1.0/24 -m comment --comment "awg-bot" -j ACCEPT',
    "-A FORWARD -s 10.9.0.0/24 -m comment --comment awg-bot -j ACCEPT",
    "-A FORWARD -s 10.8.1.0/24 -j ACCEPT",
    "-A FORWARD -i awglink0 -m comment --comment awg-bot -j ACCEPT",
    "-A FORWARD -s 10.8.1.0/24 -m comment --comment other -j ACCEPT",
    "-A FORWARD -j ufw-before-forward",
]) + "\n"
WANT = ["iptables -w 5 -t filter -D FORWARD -s 10.8.1.0/24 -m comment --comment awg-bot -j ACCEPT",
        "iptables -w 5 -t filter -D FORWARD -d 10.8.1.0/24 -m comment --comment awg-bot -j ACCEPT",
        "iptables -w 5 -t filter -D FORWARD -s 10.9.0.0/24 -m comment --comment awg-bot -j ACCEPT"]


GUARD_FILE = "/etc/nftables.d/awg-bot-guard.nft"


class _IptHost(_Host):
    """Хост с программой iptables: `-S FORWARD` печатает цепочку, остальное — в журнал; `yes` —
    ответ на вопросы снятия."""
    yes = False

    def stubs(self) -> str:
        listing = self.tmp / "forward.txt"
        listing.write_text(LISTING, encoding="utf-8")
        return super().stubs() + "\n" + (
            f'iptables() {{ _j "iptables $*"; case "$*" in *"-S FORWARD") cat "{listing}" ;; esac; return 0; }}'
            + ("\nconfirm() { return 0; }" if self.yes else ""))


def _deletes(h: _Host) -> list[str]:
    return [c for c in h.calls() if c.startswith("iptables") and " -D " in c]


def test_uninstall_without_the_transit_and_the_guard_table_removes_every_marked_permit(tmp_path):
    """Ни обвязки транзита (юнита, скрипта, линков), ни таблицы защиты — строки всё равно сняты."""
    h = _IptHost(tmp_path)
    r = _parts._post(h, zone=None)
    assert r.returncode == 0, r.stdout + r.stderr
    assert _deletes(h) == WANT, h.calls()


@pytest.mark.parametrize("yes", [True, False], ids=["table-removed", "table-kept"])
def test_uninstall_removes_the_permits_together_with_the_guard_table(tmp_path, yes):
    h = _IptHost(tmp_path)
    h.yes = yes
    h.put(GUARD_FILE, "table inet awg_bot_guard {}\n")
    r = _parts._post(h, zone=None)
    assert r.returncode == 0, r.stdout + r.stderr
    assert _deletes(h) == (WANT if yes else []), h.calls()


def test_the_wiping_installer_removes_them_too(tmp_path):
    h = _IptHost(tmp_path)
    r = _wipe(h)
    assert r.returncode == 0, r.stdout + r.stderr
    assert _deletes(h) == WANT, h.calls()


def test_a_failing_read_does_not_stop_the_uninstall(tmp_path):
    class _Broken(_Host):
        def stubs(self) -> str:
            return super().stubs() + '\niptables() { _j "iptables $*"; return 4; }'
    h = _Broken(tmp_path)
    # как у awg-bot.sh: под `set -e` упавшее чтение цепочки не должно обрывать удаление
    prog = "\n".join(["set -euo pipefail", h.stubs(), core_globals("$R"),
                      f'DATA_DIR="{h.tmp}/data"; ETC_DIR="{h.tmp}/etc-awg-bot"', f'SELF_PATH="{h.tmp}/self"',
                      "AWG_ROLE=server", "unset AWG_ZONE_SCRIPT",
                      tail_part(), _rooted(_func(CLI, "cmd_post_uninstall")), "cmd_post_uninstall", 'echo "TAIL-DONE"'])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30, env={"PATH": "/usr/bin:/bin"})
    assert "TAIL-DONE" in r.stdout, r.stdout + r.stderr
    assert _deletes(h) == [] and any("-S FORWARD" in c for c in h.calls()), h.calls()

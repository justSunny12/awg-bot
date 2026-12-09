"""awg-bot.sh: возврат на прежнюю версию сверяет юниты интерфейсов не только с
systemd, но и с ядром (iface_units_settle и iface_kernel_drop_extra в
install/lib/previfaces.sh).

Финал переезда пользователей на второй интерфейс гасил прежний интерфейс
`awg-quick down` мимо systemd: oneshot-юнит оставался «active» без интерфейса в
ядре, возврат видел «работает» и не запускал его — пользователи без VPN. Теперь
юнит, который по перечню снимка работал, а его интерфейса в ядре нет,
перезапускается (и после запуска интерфейс проверяется); снимок запоминает, какие
интерфейсы стояли в ядре, и интерфейс сервера, поднятый мимо юнита после
снимка, возврат снимает по нынешнему конфигу до замены файлов.

Цена ошибки: не поднятый интерфейс — VPN лежит у всех; поднятый отслуживший
интерфейс (снятый с автозагрузки ещё до обновления) — пустой интерфейс на чужом
порту; снятый линк — шлюз без связи; снятый интерфейс, который на момент снимка
стоял, — снова VPN у всех. Скрипт настоящий целиком; systemctl, ip и awg-quick —
подставные: запуск юнита поднимает его интерфейс, остановка работающего — опускает.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from tests5.scripts.update.test_rollback_host_state import AWG0, LINK, LINK_UNIT, QUICK, _Net
from tests5.kit.shell import put_core_env
from tests5.scripts.update.test_update_guard import _exe

pytestmark = pytest.mark.unit

# systemd ближе к настоящему, чем в соседнем файле: запуск юнита интерфейса поднимает интерфейс
# (кроме названных в $SD/nolink), остановка работающего — опускает (его ExecStop)
SYSTEMCTL = r'''#!/bin/sh
echo "systemctl $*" >> "$CALLS"
u=""
for a in "$@"; do case "$a" in awg-quick@*|awg-link@*) u="$a" ;; esac; done
n="${u#*@}"; n="${n%.service}"
case "$1" in
    is-active)
        case "$3" in *.timer) exit "${TIMER_RC:-3}" ;; awg-core) exit "${CORE_RC:-3}" ;; esac
        if [ -n "$u" ]; then [ -e "$SD/active/$u" ]; exit $?; fi ;;
    is-enabled)
        case "$3" in ssh.socket) exit "${SOCKET_RC:-1}" ;; esac
        if [ -n "$u" ]; then [ -e "$SD/enabled/$u" ]; exit $?; fi ;;
    enable) [ -n "$u" ] && : > "$SD/enabled/$u" ;;
    disable)
        if [ -n "$u" ]; then
            [ -e "$SD/active/$u" ] && rm -f "$SD/links/$n"
            rm -f "$SD/enabled/$u" "$SD/active/$u"
        fi ;;
    start|restart)
        if [ -n "$u" ]; then
            : > "$SD/active/$u"
            [ -e "$SD/nolink/$u" ] || : > "$SD/links/$n"
        fi ;;
    stop) if [ -n "$u" ]; then [ -e "$SD/active/$u" ] && rm -f "$SD/links/$n"; rm -f "$SD/active/$u"; fi ;;
esac
exit 0
'''
# awg-quick down опускает интерфейс и отмечает, был ли его конфиг на месте (хукам PostDown он нужен)
AWG_QUICK = r'''#!/bin/sh
n="$(basename "$2" .conf)"
echo "awg-quick $1 $n.conf" >> "$CALLS"
case "$1" in
    strip) grep -v "^Address" "$2" ;;
    down) if [ -e "$2" ]; then echo "conf-at-down $n yes" >> "$CALLS"; else echo "conf-at-down $n no" >> "$CALLS"; fi
          rm -f "$SD/links/$n" ;;
esac
'''


class _Kernel(_Net):
    def __init__(self, tmp: Path):
        super().__init__(tmp)
        (self.sd / "nolink").mkdir()
        _exe(self.bin / "systemctl", SYSTEMCTL)
        _exe(self.bin / "awg-quick", AWG_QUICK)

    def up(self, iface: str) -> bool:
        return (self.sd / "links" / iface).exists()

    def meta_lines(self) -> list[str]:
        return (self.snap / "meta").read_text(encoding="utf-8").splitlines()

    def meta_set(self, lines: list[str]) -> None:
        (self.snap / "meta").write_text("".join(ln + "\n" for ln in lines), encoding="utf-8")


def _retired_behind_systemd(host: _Kernel, iface: str = "awg0") -> None:
    """Так гасил интерфейс финал переезда: в ядре его нет, юнит «active» и снят с автозагрузки."""
    (host.sd / "links" / iface).unlink()
    (host.sd / "enabled" / f"awg-quick@{iface}.service").unlink()


# ── снимок помнит ядро ───────────────────────────────────────────────────────

def test_the_snapshot_remembers_which_interfaces_stood_in_the_kernel(tmp_path):
    host = _Kernel(tmp_path)
    (host.sd / "links" / "awglink").unlink()
    host.post_update()
    lines = host.meta_lines()
    assert "IFUPS=1" in lines and [ln for ln in lines if ln.startswith("IFUP=")] == ["IFUP=awg0"], lines


# ── юнит работал по снимку, а интерфейса нет ─────────────────────────────────

def test_a_unit_active_without_its_interface_is_restarted_and_the_interface_comes_back(tmp_path):
    host = _Kernel(tmp_path).updated()
    host.live()
    _retired_behind_systemd(host)
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.up("awg0") and host.unit_state(QUICK) == (True, True)
    did = host.did()
    assert did.index(f"systemctl restart {QUICK}") < did.index("systemctl daemon-reload") < did.index("systemctl start awg-bot")
    assert f"юнит {QUICK} перезапущен: на момент снимка он работал, а интерфейса awg0 в ядре нет" in r.stdout, r.stdout
    assert "не поднялся" not in r.stderr, r.stderr
    assert f"systemctl restart {LINK_UNIT}" not in did, "линк в ядре стоит — его не трогаем"


def test_the_guard_brings_the_interface_back_the_same_way(tmp_path):
    host = _Kernel(tmp_path)
    host.post_update()
    host.live()
    _retired_behind_systemd(host)
    host.guard()
    assert host.up("awg0") and f"systemctl restart {QUICK}" in host.did()


def test_a_restart_that_does_not_bring_the_interface_up_says_what_to_do(tmp_path):
    host = _Kernel(tmp_path).updated()
    host.live()
    _retired_behind_systemd(host)
    (host.sd / "nolink" / QUICK).write_text("", encoding="utf-8")
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert (f"интерфейс awg0 не поднялся после запуска {QUICK} — подними его руками: systemctl restart {QUICK}, "
            f"проверка — ip link show awg0, причина — journalctl -u {QUICK} -e -o short-iso") in r.stderr, r.stderr


def test_a_stopped_unit_that_ran_is_started_and_its_interface_checked(tmp_path):
    """Прежний путь — юнит остановлен, по снимку работал: запуск, и тоже с проверкой ядра."""
    host = _Kernel(tmp_path).updated()
    host.live()
    host.unit_set(QUICK, enabled=True, active=False)
    (host.sd / "links" / "awg0").unlink()
    (host.sd / "nolink" / QUICK).write_text("", encoding="utf-8")
    r = host.rollback()
    assert f"systemctl start {QUICK}" in host.did() and f"systemctl restart {QUICK}" not in host.did()
    assert f"интерфейс awg0 не поднялся после запуска {QUICK}" in r.stderr, r.stderr


def test_an_interface_that_was_not_in_the_kernel_at_the_snapshot_is_not_raised(tmp_path):
    """Расхождение было уже на момент снимка (переезд делал прежний выпуск): юнит
    отслужившего интерфейса «active», в ядре его нет — снимок это помнит, поднимать нельзя."""
    host = _Kernel(tmp_path)
    _retired_behind_systemd(host)
    host.updated()
    host.live()
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert not host.up("awg0") and f"systemctl restart {QUICK}" not in host.did(), host.did()


@pytest.mark.parametrize("enabled, restarted", [(True, True), (False, False)], ids=["enabled", "retired"])
def test_a_snapshot_without_the_kernel_list_restarts_only_an_enabled_unit(tmp_path, enabled, restarted):
    """Снимок прежнего состава (ядро не спрошено) — сторона «интерфейс не поднят»
    работает и для него: включённый юнит перезапускается; снятый с автозагрузки —
    отслуживший интерфейс, его не поднимаем."""
    host = _Kernel(tmp_path)
    if not enabled:
        (host.sd / "enabled" / QUICK).unlink()
    host.updated()
    host.live()
    host.meta_set([ln for ln in host.meta_lines() if not ln.startswith(("IFUPS=", "IFUP="))])
    (host.sd / "links" / "awg0").unlink()
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert (f"systemctl restart {QUICK}" in host.did()) is restarted and host.up("awg0") is restarted, host.did()


# ── интерфейс в ядре, а по снимку его быть не должно ─────────────────────────

def _second_iface_outside_its_unit(host: _Kernel) -> None:
    """После обновления продукт завёл awg2 и поднял его мимо юнита: юнит числится остановленным."""
    host.conf_put("awg2", AWG0.replace("192.0.2", "198.51.100"))
    host.model_put("awg2")
    (host.sd / "links" / "awg2").write_text("", encoding="utf-8")


def test_an_interface_up_outside_its_unit_that_the_snapshot_did_not_have_is_taken_down(tmp_path):
    host = _Kernel(tmp_path).updated()
    host.live()
    _second_iface_outside_its_unit(host)
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert not host.up("awg2") and not (host.awg / "awg2.conf").exists()
    did = host.did()
    # вниз — по нынешнему конфигу, до замены файлов (хукам PostDown он нужен) и до запуска бота
    assert "awg-quick down awg2.conf" in did and "conf-at-down awg2 yes" in did, did
    assert did.index("awg-quick down awg2.conf") < did.index("systemctl daemon-reload") < did.index("systemctl start awg-bot")
    assert ("интерфейс awg2 снят: на момент снимка его в ядре не было, а юнит awg-quick@awg2.service не работает"
            in r.stdout), r.stdout
    assert host.up("awg0") and host.up("awglink")


def test_a_refused_down_is_told_with_the_command(tmp_path):
    host = _Kernel(tmp_path).updated()
    host.live()
    _second_iface_outside_its_unit(host)
    _exe(host.bin / "awg-quick", AWG_QUICK.replace("    down)", "    down) exit 1 ;;\n    never)"))
    r = host.rollback()
    assert "интерфейс awg2 не снят — на момент снимка его в ядре не было: awg-quick down awg2" in r.stderr, r.stderr


def test_an_interface_that_stood_at_the_snapshot_is_left_in_the_kernel(tmp_path):
    """Интерфейс стоял в ядре и на момент снимка — откат его не снимает, даже если юнит не работает."""
    host = _Kernel(tmp_path).updated()
    host.live()
    host.unit_set(QUICK, enabled=True, active=False)
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert "awg-quick down awg0.conf" not in host.did() and host.up("awg0")


def test_links_are_left_to_their_units_and_scripts(tmp_path):
    """Линк, поднятый после снимка мимо юнита, — не интерфейс сервера: его снимают свои скрипты."""
    host = _Kernel(tmp_path).updated()
    host.live()
    host.conf_put("awglink2", LINK.replace("198.51.100", "203.0.113"))
    (host.sd / "links" / "awglink2").write_text("", encoding="utf-8")
    host.rollback()
    assert "awg-quick down awglink2.conf" not in host.did(), host.did()


def test_a_snapshot_without_the_kernel_list_takes_nothing_down(tmp_path):
    host = _Kernel(tmp_path).updated()
    host.live()
    host.meta_set([ln for ln in host.meta_lines() if not ln.startswith(("IFUPS=", "IFUP="))])
    _second_iface_outside_its_unit(host)
    host.rollback()
    assert not [c for c in host.did() if c.startswith("awg-quick down")], host.did()


def test_a_gateway_takes_nothing_down_by_the_kernel(tmp_path):
    """Шлюз: аплинк держит обвязка, не юнит awg-quick@ — по ядру возврат его не снимает."""
    host = _Kernel(tmp_path)
    put_core_env(host.etc, "gateway", AWG_CORE_AWG_DIR=str(host.awg))
    host.before = host.state(host.inst / ".prev-code", host.env_old)
    host.updated()
    _second_iface_outside_its_unit(host)
    host.rollback()
    assert not [c for c in host.did() if c.startswith("awg-quick down")], host.did()

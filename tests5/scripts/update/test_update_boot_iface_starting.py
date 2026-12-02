"""awg-bot.sh: возврат прежней версии из запуска службы хоста не ждёт юнит
интерфейса, который уже запускается (iface_units_settle и iface_unit_boot в
install/lib/prevhost.sh), и замена каталога конфигов AWG не оставляет конфиг
без файла ни на миг (prev_data_put в install/lib/rollback.sh).

Служба хоста не стоит за обвязкой шлюза: при загрузке оба запуска идут разом, а
обвязка к тому же ждёт очереди за аплинком. Возврат из ExecStartPre (срок
запуска 90 с) блокирующим `systemctl start` ждал бы чужой запуск и падал по
сроку посреди возврата данных. Теперь идущий запуск не ждётся; вернувшийся
другим конфиг идущему — перезапуск в очередь, ждущему очереди — ничего (он
прочтёт уже вернувшийся). Вне запуска службы хоста — как прежде.

Цена ошибки: возврат, убитый по сроку, оставляет хост посреди снимка; линк на
ключах новой версии без перезапуска — шлюз без связи; конфиг, на миг пропавший
из каталога, — обвязка, прочитавшая пустое место, не поднимает линк.
Скрипт настоящий целиком; systemctl отвечает на `show` состоянием и заданием.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from tests5.kit.shell import put_core_env
from tests5.scripts.update.test_rollback_host_state import LINK, LINK_UNIT, SYSTEMCTL, _Net
from tests5.scripts.update.test_update_guard import _age, _exe
from tests5.scripts.update.test_update_post_reboot import _boot, _reboot_at
from tests5.scripts.update.test_update_prev_data import OLD_UNIT

pytestmark = pytest.mark.unit

GW = "awg-link-gw.service"
# `show -p ActiveState -p Job`: запуск идёт — $SD/activating/<юнит>, задание в очереди — $SD/job/<юнит>;
# прочие вопросы `show` (состояние частей) — без ответа, как у обвязки соседнего файла
SHOW = r'''    show)
        if [ -n "$u" ] && [ "$5" = Job ]; then
            st=inactive; [ -e "$SD/active/$u" ] && st=active; [ -e "$SD/activating/$u" ] && st=activating
            j=""; [ -e "$SD/job/$u" ] && j=4711
            printf 'Job=%s\nActiveState=%s\n' "$j" "$st"
        fi ;;
'''
# перенос в каталог конфигов отказывает на втором файле снимка (awg0.conf, awglink.conf)
MV = '#!/bin/sh\ncase "$2|$3" in */awglink.conf"|$AWGD"*) exit 1 ;; esac\nexec /bin/mv "$@"\n'
SLEEP = '#!/bin/sh\necho "sleep $*" >> "$CALLS"\nexit 0\n'


class _Gw(_Net):
    """Шлюз: линк держит обвязка (юнит с постоянным именем), аплинк — awg-quick@."""

    def __init__(self, tmp: Path):
        super().__init__(tmp)
        _exe(self.bin / "systemctl", SYSTEMCTL.replace("    start|restart)", SHOW + "    start|restart)"))
        for d in ("activating", "job"):
            (self.sd / d).mkdir()
        put_core_env(self.etc, "gateway", AWG_CORE_AWG_DIR=str(self.awg))
        (self.unit.parent / GW).write_text('[Service]\nEnvironment="AWG_LINK_IF=awglink"\n', encoding="utf-8")
        self.unit_set(LINK_UNIT, enabled=False, active=False)
        self.unit_set(GW, enabled=True, active=True)
        self.before = self.state(self.inst / ".prev-code", self.env_old)

    def plumbing(self, *, activating: bool = False, queued: bool = False, link_up: bool = True) -> None:
        """Обвязка после загрузки: не работает, её запуск идёт или ждёт очереди."""
        self.unit_set(GW, enabled=True, active=False)
        for kind, on in (("activating", activating), ("job", queued or activating)):
            mark = self.sd / kind / GW
            mark.write_text("", encoding="utf-8") if on else mark.unlink(missing_ok=True)
        if not link_up:
            (self.sd / "links" / "awglink").unlink(missing_ok=True)

    def rekeyed(self) -> None:
        """Новая версия сменила линк: его конфиг вернётся другим."""
        self.conf_put("awglink", LINK.replace("51821", "51900"))

    def gw_calls(self) -> list[str]:
        return [c for c in self.did() if GW in c and not c.startswith("systemctl show")]


def _from_start(host: _Gw, path: str):
    """Возврат из запуска службы хоста: по отметке второй половины или сторожем, которому нечем взвести таймер."""
    if path == "post":
        return _boot(host)
    _exe(host.bin / "sleep", SLEEP)
    _age(host, 11)
    host.calls.write_text("", encoding="utf-8")
    return host.run("__update_guard", "--start", run_rc=1)


def _prepared(tmp_path: Path, path: str) -> _Gw:
    host = _Gw(tmp_path)
    if path == "post":
        _reboot_at(host, "ensure_host_autostart")
    else:
        host.post_update()
    return host


def _returned(host: _Gw) -> None:
    assert host.whose() == "old" and host.unit.read_text(encoding="utf-8") == OLD_UNIT
    assert not host.snap.exists() and not (host.rootdir / "update-post").exists()


# ── из запуска службы хоста ─────────────────────────────────────────────────

@pytest.mark.parametrize("path", ["post", "guard"])
def test_a_plumbing_already_starting_is_neither_waited_for_nor_started(tmp_path, path):
    host = _prepared(tmp_path, path)
    host.plumbing(activating=True)
    r = _from_start(host, path)
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.gw_calls() == [], host.did()
    assert f"systemctl show -p ActiveState -p Job {GW}" in host.log()
    _returned(host)


@pytest.mark.parametrize("link_up", [True, False], ids=["link-up", "link-not-yet"])
def test_a_changed_config_of_a_starting_plumbing_queues_its_restart(tmp_path, link_up):
    host = _prepared(tmp_path, "post")
    host.rekeyed()
    host.plumbing(activating=True, link_up=link_up)
    r = _from_start(host, "post")
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.gw_calls() == [f"systemctl --no-block restart {GW}"], host.did()
    assert not [ln for ln in r.stderr.splitlines() if "awglink" in ln], r.stderr
    assert (host.awg / "awglink.conf").read_text(encoding="utf-8") == LINK
    _returned(host)


def test_a_plumbing_waiting_in_the_queue_is_left_to_read_the_returned_config(tmp_path):
    host = _prepared(tmp_path, "post")
    host.rekeyed()
    host.plumbing(queued=True)
    r = _from_start(host, "post")
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.gw_calls() == [], host.did()
    assert (host.awg / "awglink.conf").read_text(encoding="utf-8") == LINK
    _returned(host)


def test_a_stopped_plumbing_without_a_job_is_started_as_before(tmp_path):
    host = _prepared(tmp_path, "post")
    host.plumbing()
    r = _from_start(host, "post")
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.gw_calls() == [f"systemctl start {GW}"], host.did()
    _returned(host)


# ── вне запуска службы хоста ────────────────────────────────────────────────

def test_rollback_starts_a_starting_plumbing_as_before_without_asking(tmp_path):
    host = _Gw(tmp_path).updated()
    host.rekeyed()
    host.plumbing(activating=True)
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.gw_calls() == [f"systemctl start {GW}"], host.did()
    assert not [c for c in host.log() if c.startswith("systemctl show") and GW in c], host.log()


# ── замена каталога конфигов AWG ────────────────────────────────────────────

def test_a_refused_move_leaves_the_present_config_in_place(tmp_path):
    host = _Net(tmp_path).updated()
    host.live()
    host.conf_put("awglink", LINK.replace("51821", "51900"))
    host.conf_put("awglink2", LINK.replace("198.51.100", "203.0.113"))
    _exe(host.bin / "mv", MV)
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert (host.awg / "awglink.conf").read_text(encoding="utf-8") == LINK.replace("51821", "51900"), \
        "конфиг, которого снимок не заменил, пропал"
    assert (host.awg / "awg0.conf").read_bytes() == host.before["awg"]["awg0.conf"]
    assert not (host.awg / "awglink2.conf").exists(), "лишний конфиг остался"
    assert host.snap.exists(), "возврат данных счёл себя полным"

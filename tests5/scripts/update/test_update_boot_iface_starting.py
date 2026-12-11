"""awg-bot.sh: возврат прежней версии и юниты интерфейсов, которые запускаются сами
(iface_units_settle, iface_fixed_halt и iface_unit_run в install/lib/previfaces.sh),
и замена каталога конфигов AWG (prev_data_put в install/lib/rollback.sh).

Служба хоста не стоит за обвязкой шлюза: при загрузке оба запуска идут разом, а
обвязка к тому же ждёт очереди за аплинком. Возврат из ExecStartPre (срок
запуска 15 минут) блокирующим `systemctl start` ждал бы чужой запуск и падал по
сроку посреди возврата данных: юнит, который уже запускается, не ждётся, а
прогон обвязки (срок — 15 минут) из запуска службы хоста ставится в очередь.

Юнит обвязки линк к вернувшемуся конфигу сам не приведёт: остановка интерфейс
не снимает, запуск поднятый интерфейс не трогает, а идущий прогон держит копию
нынешнего конфига. Поэтому во всех путях возврата обвязка, чей конфиг вернётся
другим, останавливается и её интерфейс снимается до замены файлов, после —
запускается. Конфиг, чей перенос отказал, вернувшимся не считается; каталог на
месте файла снимка, который не снялся, файл внутрь себя не принимает.

Цена ошибки: возврат, убитый по сроку, оставляет хост посреди снимка; линк на
ключах новой версии при базе прежней — шлюз без связи; конфиг, на миг пропавший
из каталога, — обвязка, прочитавшая пустое место, не поднимает линк.
Скрипт настоящий целиком; systemctl отвечает на `show` состоянием и заданием,
обвязка ведёт себя как настоящая: остановка интерфейс не снимает, запуск
поднимает линк по конфигу на месте, только когда интерфейса нет.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import put_core_env
from tests5.scripts.update.test_rollback_host_state import AWG_QUICK, LINK, LINK_UNIT, SYSTEMCTL, _Net
from tests5.scripts.update.test_update_guard import _age, _exe
from tests5.scripts.update.test_update_post_reboot import _boot, _reboot_at
from tests5.scripts.update.test_update_prev_data import OLD_UNIT

pytestmark = pytest.mark.unit

GW = "awg-link-gw.service"
NEWLINK = LINK.replace("51821", "51900")
# `show -p ActiveState -p Job`: запуск идёт — $SD/activating/<юнит>, задание в очереди — $SD/job/<юнит>;
# прочие вопросы `show` (состояние частей) — без ответа, как у обвязки соседнего файла
SHOW = r'''    show)
        # MainPID — из файла стенда (резолвер шлюза: факт привязки)
        case "$*" in *MainPID*) cat "$SD/mainpid" 2>/dev/null ;; esac
        if [ -n "$u" ] && [ "$5" = Job ]; then
            st=inactive; [ -e "$SD/active/$u" ] && st=active; [ -e "$SD/activating/$u" ] && st=activating
            j=""; [ -e "$SD/job/$u" ] && j=4711
            printf 'Job=%s\nActiveState=%s\n' "$j" "$st"
        fi ;;
'''
# Обвязка как на деле: остановка интерфейс не снимает (ExecStop нет), запуск поднимает линк по конфигу на
# месте, только когда интерфейса нет; остановка обрывает идущий прогон и снимает задание. GW_STOP_RC —
# остановка отказывает, GW_START_RC — запуск; GW_NO_LINK — скрипт линк сознательно не поднимает (шлюз помечен
# другому устройству, аплинк не найден). `--no-block` первым словом — задание в очереди: ничего не исполняется
GW_RUN = r'''    start|restart)
        if [ -n "$u" ]; then
            [ "$u" = awg-link-gw.service ] && [ "${GW_START_RC:-0}" != 0 ] && exit 1
            : > "$SD/active/$u"
            if [ "$u" = awg-link-gw.service ] && [ -z "${GW_NO_LINK:-}" ] && [ ! -e "$SD/links/awglink" ]; then
                : > "$SD/links/awglink"; cp "$AWGD/awglink.conf" "$SD/kernel/awglink"
            fi
        fi ;;
    stop)
        if [ -n "$u" ]; then
            [ "$u" = awg-link-gw.service ] && [ "${GW_STOP_RC:-0}" != 0 ] && exit 1
            rm -f "$SD/active/$u" "$SD/activating/$u" "$SD/job/$u"
        fi ;;
'''
# awg-quick down снимает интерфейс и запоминает конфиг, по которому снимал
QUICK = AWG_QUICK + ('if [ "$1" = down ]; then n="$(basename "$2" .conf)"; rm -f "$SD/links/$n"; '
                     'cp "$2" "$SD/down-conf"; fi\n')
# awg-quick down отказывает: интерфейс остаётся в ядре
QUICK_DOWN_FAILS = QUICK.replace('if [ "$1" = down ]; then', 'if [ "$1" = down ]; then exit 1; fi; if false; then')
# перенос в каталог конфигов отказывает на втором файле снимка (awg0.conf, awglink.conf)
MV = '#!/bin/sh\ncase "$2|$3" in */awglink.conf"|$AWGD"*) exit 1 ;; esac\nexec /bin/mv "$@"\n'
# каталог на месте конфига линка не снимается
RM = '#!/bin/sh\ncase "$*" in *"$AWGD/awglink.conf") exit 1 ;; esac\nexec /bin/rm "$@"\n'
SLEEP = '#!/bin/sh\necho "sleep $*" >> "$CALLS"\nexit 0\n'


class _Gw(_Net):
    """Шлюз: линк держит обвязка (юнит с постоянным именем), аплинк — awg-quick@."""

    def __init__(self, tmp: Path, *, gw_was_running: bool = True):
        super().__init__(tmp)
        text = SYSTEMCTL.replace('    start|restart) [ -n "$u" ] && : > "$SD/active/$u" ;;\n'
                                 '    stop) [ -n "$u" ] && rm -f "$SD/active/$u" ;;\n', SHOW + GW_RUN)
        assert GW_RUN in text
        _exe(self.bin / "systemctl", text)
        _exe(self.bin / "awg-quick", QUICK)
        for d in ("activating", "job"):
            (self.sd / d).mkdir()
        put_core_env(self.etc, "gateway", AWG_CORE_AWG_DIR=str(self.awg))
        (self.unit.parent / GW).write_text('[Service]\nEnvironment="AWG_LINK_IF=awglink"\n', encoding="utf-8")
        self.unit_set(LINK_UNIT, enabled=False, active=False)
        self.unit_set(GW, enabled=True, active=gw_was_running)
        (self.sd / "kernel" / "awglink").write_text(LINK, encoding="utf-8")
        self.before = self.state(self.inst / ".prev-code", self.env_old)

    def rollback(self, **kw) -> subprocess.CompletedProcess:
        """У шлюза человеческого `rollback` нет: возврат со снимком данных — по слову сервера, вслед за ним
        (`__update_revert --to <прежняя>`)."""
        self.calls.write_text("", encoding="utf-8")
        return self.run("__update_revert", "--to", self.prev, **kw)

    def settle(self, **kw) -> subprocess.CompletedProcess:
        """Оборванный возврат шлюза доводит запуск службы хоста."""
        return self.run("__update_guard", "--start", **kw)

    def plumbing(self, *, activating: bool = False, queued: bool = False, link_up: bool = True) -> None:
        """Обвязка после загрузки: не работает, её запуск идёт или ждёт очереди."""
        self.unit_set(GW, enabled=True, active=False)
        for kind, on in (("activating", activating), ("job", queued or activating)):
            mark = self.sd / kind / GW
            mark.write_text("", encoding="utf-8") if on else mark.unlink(missing_ok=True)
        if not link_up:
            (self.sd / "links" / "awglink").unlink(missing_ok=True)

    def rekeyed(self) -> None:
        """Новая версия сменила линк: его конфиг вернётся другим; поднятый линк — на новом."""
        self.conf_put("awglink", NEWLINK)
        if (self.sd / "links" / "awglink").exists():
            (self.sd / "kernel" / "awglink").write_text(NEWLINK, encoding="utf-8")

    def kernel(self) -> str:
        return (self.sd / "kernel" / "awglink").read_text(encoding="utf-8")

    def down_conf(self) -> str:
        return (self.sd / "down-conf").read_text(encoding="utf-8")

    def gw_calls(self) -> list[str]:
        """Что делалось с юнитом обвязки и её интерфейсом, по порядку."""
        return [c for c in self.did() if (GW in c and not c.startswith("systemctl show"))
                or c.startswith(("awg-quick down awglink", "awg-quick up awglink"))]


def _from_start(host: _Gw, path: str, env: dict | None = None):
    """Возврат из запуска службы хоста: по отметке второй половины или сторожем, которому нечем взвести таймер."""
    if path == "post":
        return _boot(host, env=env or {})
    _exe(host.bin / "sleep", SLEEP)
    _age(host, 11)
    host.calls.write_text("", encoding="utf-8")
    return host.run("__update_guard", "--start", run_rc=1, env=env)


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


def _stages(host: _Gw) -> list[Path]:
    """Каталоги раскладки снимка рядом с данными, настройками и конфигами AWG."""
    return [p for d in {host.awg.parent, host.data.parent, host.etc.parent} for p in d.glob(".*prev-data-in*")]


def _iface_lines(r) -> list[str]:
    return [ln for ln in (r.stdout + r.stderr).splitlines() if "awglink" in ln]


def _gw_said(r) -> list[str]:
    """Строки хода (не предупреждения) о юните обвязки и её интерфейсе разом."""
    return [ln for ln in r.stdout.splitlines() if GW in ln and "awglink" in ln]


# ── из запуска службы хоста ─────────────────────────────────────────────────

@pytest.mark.parametrize("path", ["post", "guard"])
def test_a_plumbing_already_starting_is_neither_waited_for_nor_started_and_is_named(tmp_path, path):
    host = _prepared(tmp_path, path)
    host.plumbing(activating=True)
    r = _from_start(host, path)
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.gw_calls() == [], host.did()
    assert f"systemctl show -p ActiveState -p Job {GW}" in host.log()
    assert [ln for ln in r.stdout.splitlines() if GW in ln], "о юните, которого возврат не ждёт, ни слова"
    _returned(host)


@pytest.mark.parametrize("link_up", [True, False], ids=["link-up", "link-not-yet"])
def test_a_starting_plumbing_with_a_changed_config_is_stopped_before_the_swap_and_queued(tmp_path, link_up):
    host = _prepared(tmp_path, "post")
    host.rekeyed()
    host.plumbing(activating=True, link_up=link_up)
    r = _from_start(host, "post")
    assert r.returncode == 0, r.stdout + r.stderr
    down = ["awg-quick down awglink.conf"] if link_up else []
    assert host.gw_calls() == [f"systemctl stop {GW}", *down, f"systemctl --no-block start {GW}"], host.did()
    if link_up:
        assert host.down_conf() == NEWLINK, "интерфейс снят не по конфигу, с которым поднят"
    assert not [ln for ln in r.stderr.splitlines() if "awglink" in ln], r.stderr
    assert (host.awg / "awglink.conf").read_text(encoding="utf-8") == LINK
    assert not (host.sd / "links" / "awglink").exists(), "линк на прежних значениях остался в ядре"
    _returned(host)


def test_a_plumbing_waiting_in_the_queue_with_a_changed_config_is_stopped_and_queued(tmp_path):
    host = _prepared(tmp_path, "post")
    host.rekeyed()
    host.plumbing(queued=True, link_up=False)
    r = _from_start(host, "post")
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.gw_calls() == [f"systemctl stop {GW}", f"systemctl --no-block start {GW}"], host.did()
    assert (host.awg / "awglink.conf").read_text(encoding="utf-8") == LINK
    _returned(host)


def test_a_stopped_plumbing_without_a_job_is_queued_not_waited_for(tmp_path):
    host = _prepared(tmp_path, "post")
    host.plumbing()
    r = _from_start(host, "post")
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.gw_calls() == [f"systemctl --no-block start {GW}"], host.did()
    _returned(host)


def test_a_running_plumbing_without_its_link_is_restarted_in_the_queue_and_said_so(tmp_path):
    started = _prepared(tmp_path / "start", "post")
    started.plumbing()
    r_start = _from_start(started, "post")
    host = _prepared(tmp_path / "restart", "post")
    (host.sd / "links" / "awglink").unlink()
    r = _from_start(host, "post")
    assert r.returncode == 0 and r_start.returncode == 0, r.stdout + r.stderr
    assert host.gw_calls() == [f"systemctl --no-block restart {GW}"], host.did()
    said = [ln for ln in r.stdout.splitlines() if GW in ln]
    assert len(said) == 1 and said[0] not in r_start.stdout.splitlines(), (said, r_start.stdout)


# ── вне запуска службы хоста ────────────────────────────────────────────────

def test_rollback_brings_a_running_plumbing_link_to_the_returned_config(tmp_path):
    host = _Gw(tmp_path).updated()
    host.rekeyed()
    assert host.kernel() == NEWLINK
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.gw_calls() == [f"systemctl stop {GW}", "awg-quick down awglink.conf", f"systemctl start {GW}"], host.did()
    assert host.kernel() == LINK, "линк шлюза остался на значениях новой версии"
    assert host.down_conf() == NEWLINK, "интерфейс снят не по конфигу, с которым поднят"
    assert host.unit_state(GW) == (True, True)
    assert not [ln for ln in r.stderr.splitlines() if "awglink" in ln], r.stderr


def test_rollback_leaves_a_plumbing_with_the_same_config_alone(tmp_path):
    host = _Gw(tmp_path).updated()
    host.live()
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.gw_calls() == [], host.did()
    assert not [c for c in host.log() if c.startswith("systemctl show") and GW in c], host.log()


def test_rollback_stops_a_starting_plumbing_with_a_changed_config_and_starts_it_on_the_returned(tmp_path):
    host = _Gw(tmp_path).updated()
    host.rekeyed()
    host.plumbing(activating=True)
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.gw_calls() == [f"systemctl stop {GW}", "awg-quick down awglink.conf", f"systemctl start {GW}"], host.did()
    assert host.kernel() == LINK


def test_a_plumbing_whose_config_did_not_return_is_started_without_a_false_word(tmp_path):
    ok = _Gw(tmp_path / "ok").updated()
    ok.rekeyed()
    r_ok = ok.rollback()
    assert r_ok.returncode == 0 and _iface_lines(r_ok), r_ok.stdout + r_ok.stderr
    host = _Gw(tmp_path / "refused").updated()
    host.rekeyed()
    _exe(host.bin / "mv", MV)
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert (host.awg / "awglink.conf").read_text(encoding="utf-8") == NEWLINK and host.kernel() == NEWLINK
    assert host.unit_state(GW) == (True, True)
    assert _iface_lines(r) and _iface_lines(r)[-1] != _iface_lines(r_ok)[-1], _iface_lines(r)
    assert not _stages(host), "копия конфигов снимка осталась рядом"
    assert host.snap.exists(), "возврат данных счёл себя полным"


def test_a_plumbing_that_did_not_stop_keeps_its_interface_and_the_rollback_goes_on(tmp_path):
    host = _Gw(tmp_path).updated()
    host.rekeyed()
    r = host.rollback(env={"GW_STOP_RC": "1"})
    assert r.returncode == 0, r.stdout + r.stderr
    assert "awg-quick down awglink.conf" not in host.log(), host.log()
    assert [ln for ln in r.stderr.splitlines() if GW in ln and "awglink" in ln], r.stderr
    assert (host.awg / "awglink.conf").read_text(encoding="utf-8") == LINK
    assert not host.snap.exists(), "возврат не дошёл до конца"


def test_rollback_starts_a_starting_plumbing_with_the_same_config_without_asking(tmp_path):
    # «уже запускается — не ждём» — только из запуска службы хоста: вне его юнит запускается, как всегда
    host = _Gw(tmp_path).updated()
    host.live()
    host.plumbing(activating=True)
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.gw_calls() == [f"systemctl start {GW}"], host.did()
    assert not [c for c in host.log() if c.startswith("systemctl show") and GW in c], host.log()


def test_a_plumbing_stopped_at_the_snapshot_is_halted_only_if_it_runs_now(tmp_path):
    running = _Gw(tmp_path / "running", gw_was_running=False).updated()
    running.unit_set(GW, enabled=True, active=True)
    running.rekeyed()
    assert running.rollback().returncode == 0
    assert running.gw_calls() == [f"systemctl stop {GW}", "awg-quick down awglink.conf", f"systemctl start {GW}"], \
        running.did()
    stopped = _Gw(tmp_path / "stopped", gw_was_running=False).updated()
    stopped.rekeyed()
    r = stopped.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    calls = stopped.gw_calls()
    assert f"systemctl stop {GW}" not in calls and "awg-quick down awglink.conf" not in calls, calls
    assert f"systemctl restart {GW}" not in calls, calls
    # поднятый линк на прежних значениях без работающего юнита — прежнее предупреждение остаётся
    assert [ln for ln in r.stderr.splitlines() if "awglink" in ln], r.stderr


# ── отказы посреди возврата ─────────────────────────────────────────────────

@pytest.mark.parametrize("path,starting", [("rollback", False), ("post", False), ("post", True), ("guard", False)])
def test_a_plumbing_that_did_not_stop_is_left_to_its_warning_on_every_path(tmp_path, path, starting):
    # перезапуск обвязки поднятый линк к вернувшемуся конфигу не приводит, а из запуска службы хоста её прогон
    # не ждётся: после отказа остановки — ни перезапуска, ни слова «приведён», ни вопросов о владельце линка
    stop = {"GW_STOP_RC": "1"}
    if path == "rollback":
        host = _Gw(tmp_path).updated()
        host.rekeyed()
        r = host.rollback(env=stop)
    else:
        host = _prepared(tmp_path, path)
        host.rekeyed()
        if starting:
            host.plumbing(activating=True)
        r = _from_start(host, path, env=stop)
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.gw_calls() == [f"systemctl stop {GW}"], host.did()
    assert not _gw_said(r), r.stdout
    assert [ln for ln in r.stderr.splitlines() if GW in ln and "awglink" in ln], r.stderr
    log = host.log()
    after = log[log.index(f"systemctl stop {GW}") + 1:]
    assert not [c for c in after if "awglink.service" in c], after
    # вопрос о юните обвязки после отказа — только первого прохода: «уже запускается» у запускающейся
    assert len([c for c in after if c.startswith("systemctl show") and GW in c]) == int(starting), after
    assert (host.awg / "awglink.conf").read_text(encoding="utf-8") == LINK


def test_an_interface_that_did_not_go_down_is_not_said_to_be_brought_to_the_returned_config(tmp_path):
    host = _Gw(tmp_path).updated()
    host.rekeyed()
    _exe(host.bin / "awg-quick", QUICK_DOWN_FAILS)
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.gw_calls() == [f"systemctl stop {GW}", "awg-quick down awglink.conf", f"systemctl start {GW}"], \
        host.did()
    assert host.kernel() == NEWLINK
    assert not _gw_said(r), r.stdout
    assert [ln for ln in r.stderr.splitlines() if "awglink" in ln], r.stderr


def test_a_link_the_plumbing_keeps_down_is_neither_said_to_be_taken_down_nor_to_be_raised(tmp_path):
    ok = _Gw(tmp_path / "ok").updated()
    ok.rekeyed()
    r_ok = ok.rollback()
    assert r_ok.returncode == 0, r_ok.stdout + r_ok.stderr
    host = _Gw(tmp_path / "kept-down")
    (host.sd / "links" / "awglink").unlink()
    host.updated()
    (host.sd / "links" / "awglink").unlink(missing_ok=True)
    host.rekeyed()
    r = host.rollback(env={"GW_NO_LINK": "1"})
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.gw_calls() == [f"systemctl stop {GW}", f"systemctl start {GW}"], host.did()
    assert not (host.sd / "links" / "awglink").exists()
    assert not [ln for ln in r.stderr.splitlines() if "awglink" in ln], "совет поднять линк, который скрипт не поднимает"
    said = _gw_said(r)
    assert len(said) == 1 and said[0] not in _gw_said(r_ok), (said, _gw_said(r_ok))


def test_a_halted_plumbing_that_did_not_start_names_the_interface_left_down(tmp_path):
    host = _Gw(tmp_path).updated()
    host.rekeyed()
    r = host.rollback(env={"GW_START_RC": "1"})
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.gw_calls() == [f"systemctl stop {GW}", "awg-quick down awglink.conf", f"systemctl start {GW}"], \
        host.did()
    assert not (host.sd / "links" / "awglink").exists()
    warned = [ln for ln in r.stderr.splitlines() if GW in ln]
    assert len(warned) == 1 and "awglink" in warned[0], r.stderr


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


def test_a_directory_that_did_not_go_takes_no_config_inside(tmp_path):
    host = _Net(tmp_path).updated()
    host.live()
    (host.awg / "awglink.conf").unlink()
    (host.awg / "awglink.conf").mkdir()
    (host.awg / "awglink.conf" / "DUMMY").write_text("DUMMY\n", encoding="utf-8")
    _exe(host.bin / "rm", RM)
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert not (host.awg / "awglink.conf" / "awglink.conf").exists(), "конфиг лёг внутрь каталога"
    assert host.snap.exists(), "возврат данных счёл себя полным"

"""awg-bot.sh: возврат на прежнюю версию приводит хост в согласованное состояние
(install/lib/prevhost.sh, prev_data_copy и prev_data_restore в rollback.sh).

Снимок данных несёт базу и настройки «на момент обновления». Прежняя версия
сверяет их с тем, что лежит на хосте: устройство, заведённое после обновления,
она нашла бы в конфиге как «неизвестный пир», линк шлюза принимала бы на ключах,
которых у шлюза уже нет, фильтр SSH-доступа построила бы по порту, который sshd
не слушает. Поэтому в снимок идут конфиги AWG и выданные стороны шлюзов, снимок
помнит юниты интерфейсов, а возврат приводит к ним хост, пишет в настройки
фактический порт sshd и чистит в базе отметки пары серверов.

Цена ошибки: возврат, который убрал конфиги и не положил прежние, — хост без
VPN; остановленный юнит интерфейса, работавшего на момент снимка, — то же самое;
перезапуск интерфейса с пользователями там, где хватало syncconf, — оборванные
сессии у всех. Скрипт настоящий целиком, systemctl, ip, awg и ss — подставные с
журналом вызовов; ждать нечего — всё синхронно.
"""
from __future__ import annotations

import hashlib
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from tests.botscript import ROOT, host_path
from tests.unit.test_update_guard import _exe
from tests.unit.test_update_prev_data import NEW, OLD, _Cross, _files

pytestmark = pytest.mark.unit

KEY = "DUMMY"
AWG0 = (f"[Interface]\nPrivateKey = {KEY}\nAddress = 192.0.2.1/24\nListenPort = 51820\n\n"
        f"[Peer]\nPublicKey = {KEY}-A\nAllowedIPs = 192.0.2.2/32\n")
AWG0_MORE = AWG0 + f"\n[Peer]\nPublicKey = {KEY}-B\nAllowedIPs = 192.0.2.3/32\n"
LINK = (f"[Interface]\nPrivateKey = {KEY}\nAddress = 198.51.100.1/30\nListenPort = 51821\n\n"
        f"[Peer]\nPublicKey = {KEY}-GW\nAllowedIPs = 198.51.100.2/32, 203.0.113.0/24\n")
SIDE = f"[Interface]\nPrivateKey = {KEY}\n\n[Peer]\nPublicKey = {KEY}-SRV\nEndpoint = 203.0.113.9:51821\n"
QUICK, LINK_UNIT = "awg-quick@awg0.service", "awg-link@awglink.service"

SYSTEMCTL = r'''#!/bin/sh
echo "systemctl $*" >> "$CALLS"
u=""
for a in "$@"; do case "$a" in awg-quick@*|awg-link@*|awg-link-gw*|awg-pair*|awg-rsv-gw*) u="$a" ;; esac; done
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
            n="${u#*@}"; n="${n%.service}"
            # остановке интерфейса нужен его конфиг: был ли он на месте в этот момент
            if [ -e "$AWGD/$n.conf" ]; then echo "conf-at-stop $n yes" >> "$CALLS"; else echo "conf-at-stop $n no" >> "$CALLS"; fi
            rm -f "$SD/enabled/$u" "$SD/active/$u"
        fi ;;
    start|restart) [ -n "$u" ] && : > "$SD/active/$u" ;;
    stop) [ -n "$u" ] && rm -f "$SD/active/$u" ;;
esac
exit 0
'''
IP = '#!/bin/sh\nif [ "$1 $2" = "link show" ]; then [ -e "$SD/links/$3" ]; exit $?; fi\nexit 0\n'
AWG_QUICK = '#!/bin/sh\necho "awg-quick $1 $(basename "$2")" >> "$CALLS"\n[ "$1" = strip ] && grep -v "^Address" "$2"\n'
AWG = ('#!/bin/sh\necho "awg $1 $2" >> "$CALLS"\n'
       'if [ "$1" = syncconf ]; then [ "${SYNC_RC:-0}" = 0 ] || exit 1; cp "$3" "$SD/kernel/$2"; fi\nexit 0\n')
SS = '#!/bin/sh\n[ "${SS_RC:-0}" = 0 ] || exit "$SS_RC"\ncat "$SD/ss.out" 2>/dev/null\nexit 0\n'
# модуль настроек возвращённого кода: вызов тот же, что у прежней версии (init, set_value по ключу с точками)
SETTINGS = '''import os, re
from pathlib import Path
_dir = None
def init(conf_dir):
    global _dir
    _dir = Path(conf_dir)
def set_value(key, value):
    assert key == "app.network.ssh_port" and isinstance(value, int), (key, value)
    if os.environ.get("SET_FAIL"):
        raise RuntimeError("DUMMY")
    path = _dir / "app.yaml"
    path.write_text(re.sub(r"(?m)^  ssh_port:.*$", f"  ssh_port: {value}", path.read_text(encoding="utf-8")), encoding="utf-8")
    with open(os.environ["CALLS"], "a", encoding="utf-8") as f:
        f.write(f"settings.set_value {key} {value}\\n")
'''
STRIP_STUB = '''import os
def _strip_foreign_share(con):
    if os.environ.get("STRIP_FAIL"):
        raise RuntimeError("DUMMY")
    con.execute("DELETE FROM server_state WHERE key LIKE 'rsv_%'")
    con.commit()
'''


class _Net(_Cross):
    """Сервер после первой половины обновления через версию совместимости: в
    каталоге конфигов AWG — интерфейс с пользователями и линк шлюза (оба юнита
    включены и работают), у администратора лежит выданная сторона шлюза. Прежний
    код — с модулем настроек и входом чистки базы, окружение прежней версии — с
    настоящим Python."""

    def __init__(self, tmp: Path, *, port: int = 22):
        # каталоги хоста — до обвязки-родителя: она снимает исходное состояние через state()
        self.awg = Path(host_path(tmp, "AWG_CONF_DEFAULT")); self.awg.mkdir(parents=True)
        self.root = Path(host_path(tmp, "GW_SIDES_DIR")); self.root.mkdir(parents=True, exist_ok=True)
        super().__init__(tmp)
        self.proc = Path(host_path(tmp, "PROC_DIR"))
        self.sd = tmp / "sd"
        for d in ("enabled", "active", "links", "kernel"):
            (self.sd / d).mkdir(parents=True)
        self.conf_put("awg0", AWG0); self.conf_put("awglink", LINK)
        (self.root / "gw-awglink.conf").write_text(SIDE, encoding="utf-8")
        (self.root / "notes.txt").write_text("DUMMY own file of the administrator\n", encoding="utf-8")
        # база — настоящая (её откроет Python прежнего окружения), без пары серверов
        for tail in ("-wal", "-shm"):
            (self.data / f"bot.db{tail}").unlink()
        _database(self.data / "bot.db", pair=False)
        for unit, iface in ((QUICK, "awg0"), (LINK_UNIT, "awglink")):
            self.unit_set(unit, enabled=True, active=True)
            (self.sd / "links" / iface).write_text("", encoding="utf-8")
        self.app.write_text(f'role: "client"\ntimezone: "Europe/Moscow"\nnetwork:\n  ssh_port: {port}\n', encoding="utf-8")
        for name, body in (("systemctl", SYSTEMCTL), ("ip", IP), ("awg-quick", AWG_QUICK), ("awg", AWG), ("ss", SS)):
            _exe(self.bin / name, body)
        self.sshd_listens(port)
        old = self.inst / ".prev-code" / "awgbot"
        (old / "core" / "settings.py").write_text(SETTINGS, encoding="utf-8")
        (old / "domain" / "backup").mkdir(parents=True)
        (old / "domain" / "backup" / "archive.py").write_text(STRIP_STUB, encoding="utf-8")
        (self.env_old / "bin").mkdir()
        _exe(self.env_old / "bin" / "python", f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
        self.before = self.state(self.inst / ".prev-code", self.env_old)

    # ── хост ─────────────────────────────────────────────────────────────────
    def conf_put(self, iface: str, text: str) -> None:
        path = self.awg / f"{iface}.conf"
        path.write_text(text, encoding="utf-8"); path.chmod(0o600)

    def unit_set(self, unit: str, *, enabled: bool, active: bool) -> None:
        for kind, on in (("enabled", enabled), ("active", active)):
            mark = self.sd / kind / unit
            mark.write_text("", encoding="utf-8") if on else mark.unlink(missing_ok=True)

    def unit_state(self, unit: str) -> tuple[bool, bool]:
        return (self.sd / "enabled" / unit).exists(), (self.sd / "active" / unit).exists()

    def sshd_listens(self, *ports: int, fake: int | None = None) -> None:
        """Вывод `ss -Hltnp`: sshd (pid 812, исполняемый файл — sshd) на портах; fake —
        чужой процесс, назвавшийся sshd."""
        lines = [f'LISTEN 0 128 0.0.0.0:{p} 0.0.0.0:* users:(("sshd",pid=812,fd=3))' for p in ports]
        lines.append('LISTEN 0 128 0.0.0.0:8080 0.0.0.0:* users:(("nginx",pid=77,fd=6))')
        if fake is not None:
            lines.insert(0, f'LISTEN 0 128 0.0.0.0:{fake} 0.0.0.0:* users:(("sshd",pid=999,fd=3))')
        (self.sd / "ss.out").write_text("\n".join(lines) + "\n", encoding="utf-8")
        for pid, exe in ((812, "/usr/sbin/sshd"), (999, "/tmp/DUMMY/other"), (77, "/usr/sbin/nginx")):
            (self.proc / str(pid)).mkdir(parents=True, exist_ok=True)
            link = self.proc / str(pid) / "exe"
            if not link.is_symlink():
                link.symlink_to(exe)

    def run(self, *args: str, env: dict | None = None, **kw) -> subprocess.CompletedProcess:
        return super().run(*args, env={"SD": str(self.sd), "AWGD": str(self.awg), "PYTHONDONTWRITEBYTECODE": "1",
                                       **(env or {})}, **kw)

    def state(self, code: Path | None = None, venv: Path | None = None) -> dict:
        out = super().state(code, venv)
        out["awg"] = _files(self.awg)
        out["awg_modes"] = {p.name: p.stat().st_mode & 0o777 for p in sorted(self.awg.iterdir())}
        out["root"] = _files(self.root)
        return out

    # ── ход ──────────────────────────────────────────────────────────────────
    def updated(self) -> "_Net":
        """Обновление прошло и зафиксировано отметкой жизни."""
        self.post_update()
        self.mark(self.new)
        self.guard("--alive")
        return self

    def rollback(self, **kw) -> subprocess.CompletedProcess:
        self.calls.write_text("", encoding="utf-8")
        return self.run("rollback", typed="rollback", **kw)

    def did(self) -> list[str]:
        """Журнал без вопросов systemctl о состоянии: только то, что меняет хост."""
        return [c for c in self.log() if not c.startswith(("systemctl is-active", "systemctl is-enabled"))]


def _after_update(host: _Net) -> None:
    """Новая версия поработала с сетью: пользователю добавили устройство, линк шлюза
    сменил порт и ключи (и его выданная сторона — тоже), подключён второй шлюз."""
    host.live()
    host.conf_put("awg0", AWG0_MORE)
    host.conf_put("awglink", LINK.replace("51821", "51900").replace(f"{KEY}-GW", f"{KEY}-GW2"))
    (host.awg / "awglink.conf.next").write_text("DUMMY half-done rekey\n", encoding="utf-8")
    host.conf_put("awglink2", LINK.replace("198.51.100", "203.0.113"))
    host.unit_set("awg-link@awglink2.service", enabled=True, active=True)
    (host.sd / "links" / "awglink2").write_text("", encoding="utf-8")
    (host.root / "gw-awglink.conf").write_text(SIDE.replace("51821", "51900"), encoding="utf-8")
    (host.root / "gw-awglink2.conf").write_text(SIDE, encoding="utf-8")
    (host.root / "gw-awglink.conf.next").write_text("DUMMY half-done rekey\n", encoding="utf-8")


# ── снимок ───────────────────────────────────────────────────────────────────

def test_the_snapshot_carries_the_awg_configs_the_gateway_sides_and_the_units(tmp_path):
    host = _Net(tmp_path)
    host.unit_set("awg-quick@awglink.service", enabled=False, active=False)
    host.post_update()
    snap = host.snap
    assert _files(snap / "awg") == host.before["awg"] and _files(snap / "gw") == {"gw-awglink.conf": SIDE.encode()}
    assert (snap / "awg" / "awg0.conf").stat().st_mode & 0o777 == 0o600, "ключ интерфейса в снимке читается не только root"
    meta = host.meta()
    listed = {str(p.relative_to(snap)) for p in snap.rglob("*") if p.is_file()} - {"meta"}
    assert set(meta["SHA"]) == listed and {"awg/awg0.conf", "awg/awglink.conf", "gw/gw-awglink.conf"} <= listed
    for name, digest in meta["SHA"].items():
        assert hashlib.sha256((snap / name).read_bytes()).hexdigest() == digest, name
    assert meta["AWGDIR"] == str(host.awg) and meta["GWSIDES"] == "1"
    units = [ln for ln in (snap / "meta").read_text(encoding="utf-8").splitlines() if ln.startswith("UNIT=")]
    assert units == [f"UNIT={QUICK} 1 1", f"UNIT={LINK_UNIT} 1 1"], units


def test_a_unit_only_enabled_or_only_running_is_remembered_as_it_was(tmp_path):
    host = _Net(tmp_path)
    host.unit_set(QUICK, enabled=False, active=True)
    host.unit_set(LINK_UNIT, enabled=True, active=False)
    host.post_update()
    units = [ln for ln in (host.snap / "meta").read_text(encoding="utf-8").splitlines() if ln.startswith("UNIT=")]
    assert units == [f"UNIT={QUICK} 0 1", f"UNIT={LINK_UNIT} 1 0"], units


def test_the_awg_configs_count_towards_the_space_the_snapshot_needs(tmp_path):
    """Места хватает на базу и настройки, но не на каталог конфигов AWG — отказ до копирования."""
    host = _Net(tmp_path)
    _exe(host.bin / "df", "#!/bin/sh\necho 'Filesystem 1024-blocks Used Available Capacity Mounted on'\n"
                          "echo '/dev/DUMMY 100000 50000 50000 50% /'\n")
    _exe(host.bin / "du", f'#!/bin/sh\ncase "$2" in "{host.awg}") echo "40000 $2"; exit 0 ;; esac\nexec /usr/bin/du "$@"\n')
    r = host.run("__post_update", "0")
    assert r.returncode == 1 and f"для снимка данных не хватает места в {host.inst}: нужно" in r.stderr, r.stdout + r.stderr
    assert not host.snap.exists() and host.state() == host.before


def test_a_gateway_takes_no_sides_and_its_configs_come_from_its_own_section(tmp_path):
    """Шлюз: раздела awg в настройках нет — каталог называет gateway.conf_dir; файлы
    gw-*.conf у root шлюза — не выданные стороны, в снимок не идут."""
    host = _Net(tmp_path)
    own = tmp_path / "gwconf"; own.mkdir()
    (own / "awg0.conf").write_text(AWG0, encoding="utf-8")
    host.app.write_text(f'role: "gateway"\ngateway:\n  conf_dir: "{own}"\n', encoding="utf-8")
    host.post_update()
    meta = host.meta()
    assert meta["AWGDIR"] == str(own) and "GWSIDES" not in meta
    assert _files(host.snap / "awg") == {"awg0.conf": AWG0.encode()} and _files(host.snap / "gw") == {}


def test_a_config_dir_out_of_shape_refuses_the_snapshot(tmp_path):
    host = _Net(tmp_path)
    host.app.write_text('role: "client"\nawg:\n  conf_dir: "/etc/../DUMMY dir"\n', encoding="utf-8")
    r = host.run("__post_update", "0")
    assert r.returncode == 1 and ("снимок данных не снять: awg.conf_dir в " in r.stderr
                                  and "не по форме — обновление отменено, возвращаю прежнюю версию" in r.stderr), r.stderr
    assert not host.snap.exists()


# ── возврат: файлы, юниты, ядро ──────────────────────────────────────────────

def test_rollback_brings_the_configs_the_sides_and_the_units_back(tmp_path):
    host = _Net(tmp_path).updated()
    _after_update(host)
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.state() == host.before, "конфиги AWG, стороны шлюзов или данные после rollback не прежние"
    assert not host.snap.exists() and not list(host.awg.parent.glob(".*prev-data-in*")) \
        and not list(host.root.glob(".gw-prev-data-in*")), "временные каталоги возврата остались"
    did = host.did()
    # юнит второго шлюза на момент снимка не существовал: стоп и с автозагрузки — пока его конфиг на месте
    assert "systemctl disable --now awg-link@awglink2.service" in did and "conf-at-stop awglink2 yes" in did, did
    assert host.unit_state("awg-link@awglink2.service") == (False, False)
    assert did.index("systemctl disable --now awg-link@awglink2.service") < did.index("systemctl daemon-reload")
    # интерфейс с пользователями: изменились только пиры — syncconf среза, без перезапуска
    assert "awg-quick strip awg0.conf" in did and "awg syncconf awg0" in did, did
    assert (host.sd / "kernel" / "awg0").read_text(encoding="utf-8") == AWG0.replace("Address = 192.0.2.1/24\n", "")
    assert not [c for c in did if c.startswith(("systemctl restart awg-quick@", "systemctl stop awg-quick@"))], did
    # линк: изменился раздел [Interface] — перезапуск его юнита, после замены файлов и до запуска бота
    # (юниты приложения и daemon-reload — последним шагом возврата, уже после него)
    assert did.index("systemctl disable --now awg-link@awglink2.service") < did.index(f"systemctl restart {LINK_UNIT}") \
        < did.index("systemctl daemon-reload") < did.index("systemctl start awg-bot")
    assert "awg syncconf awglink" not in did
    assert host.unit_state(QUICK) == (True, True) and host.unit_state(LINK_UNIT) == (True, True)
    assert not list(host.awg.glob(".strip.*")), "срез конфига с ключом остался на диске"
    for words in ("юнит awg-link@awglink2.service остановлен и снят с автозагрузки: на момент снимка его не было",
                  "интерфейс awg0 приведён к вернувшемуся конфигу без перезапуска (awg syncconf)",
                  f"интерфейс awglink приведён к вернувшемуся конфигу перезапуском {LINK_UNIT}"):
        assert words in r.stdout, r.stdout


def test_configs_that_did_not_change_leave_the_kernel_and_the_units_alone(tmp_path):
    host = _Net(tmp_path).updated()
    host.live()
    r = host.rollback()
    assert r.returncode == 0 and host.state() == host.before, r.stdout + r.stderr
    touched = [c for c in host.did() if c.startswith(("awg ", "awg-quick ")) or
               (c.startswith("systemctl ") and ("awg-quick@" in c or "awg-link@" in c))]
    assert touched == [], touched


def test_a_unit_that_ran_at_the_snapshot_is_enabled_and_started_again(tmp_path):
    """Линк шлюза после обновления сняли вместе с конфигом: возврат кладёт конфиг,
    включает и запускает юнит — и не перезапускает его следом ещё раз."""
    host = _Net(tmp_path).updated()
    host.live()
    (host.awg / "awglink.conf").unlink(); (host.root / "gw-awglink.conf").unlink()
    host.unit_set(LINK_UNIT, enabled=False, active=False)
    (host.sd / "links" / "awglink").unlink()
    r = host.rollback()
    assert r.returncode == 0 and host.state() == host.before, r.stdout + r.stderr
    did = host.did()
    assert did.index(f"systemctl enable {LINK_UNIT}") < did.index(f"systemctl start {LINK_UNIT}") \
        < did.index("systemctl daemon-reload") < did.index("systemctl start awg-bot"), did
    assert host.unit_state(LINK_UNIT) == (True, True) and f"systemctl restart {LINK_UNIT}" not in did
    assert f"юнит {LINK_UNIT} запущен: на момент снимка он работал" in r.stdout


def test_new_networks_in_the_peers_restart_the_unit_instead_of_syncconf(tmp_path):
    """Сети AllowedIPs сменились: маршруты awg-quick ставит только при подъёме — syncconf мало."""
    host = _Net(tmp_path).updated()
    host.live()
    host.conf_put("awg0", AWG0.replace("192.0.2.2/32", "192.0.2.2/32, 203.0.113.0/24"))
    r = host.rollback()
    assert r.returncode == 0 and host.state() == host.before, r.stdout + r.stderr
    assert f"systemctl restart {QUICK}" in host.did() and "awg syncconf awg0" not in host.did(), host.did()


def test_a_refused_syncconf_falls_back_to_the_restart_of_the_unit(tmp_path):
    host = _Net(tmp_path).updated()
    host.live()
    host.conf_put("awg0", AWG0_MORE)
    r = host.rollback(env={"SYNC_RC": "1"})
    assert r.returncode == 0 and host.state() == host.before, r.stdout + r.stderr
    did = host.did()
    assert did.index("awg syncconf awg0") < did.index(f"systemctl restart {QUICK}"), did
    assert f"интерфейс awg0 приведён к вернувшемуся конфигу перезапуском {QUICK}" in r.stdout


def test_an_interface_that_is_down_under_a_running_unit_is_brought_up_by_its_restart(tmp_path):
    """Юнит «active», а интерфейса в ядре нет (опущен мимо юнита): syncconf ставить
    некуда — перезапуск юнита поднимает интерфейс уже с вернувшимся конфигом."""
    host = _Net(tmp_path).updated()
    host.live()
    host.conf_put("awg0", AWG0_MORE)
    (host.sd / "links" / "awg0").unlink()
    r = host.rollback()
    assert r.returncode == 0 and host.state() == host.before, r.stdout + r.stderr
    did = host.did()
    assert [c for c in did if c.startswith(("awg ", "systemctl restart awg-quick@"))] == [f"systemctl restart {QUICK}"], did


def test_the_guard_brings_the_configs_back_the_same_way(tmp_path):
    """Новая версия не вышла на связь: сторож возвращает тот же снимок тем же приёмом."""
    host = _Net(tmp_path)
    host.post_update()
    _after_update(host)
    r = host.guard()
    assert host.state() == host.before, r.stdout + r.stderr
    did = host.did()
    assert "systemctl disable --now awg-link@awglink2.service" in did and "awg syncconf awg0" in did \
        and f"systemctl restart {LINK_UNIT}" in did, did


def test_a_copy_that_fails_leaves_the_host_with_its_present_configs(tmp_path):
    """Снимок сошёлся с sha256, а положить его копию рядом не вышло (нет места):
    нынешние конфиги, стороны, база и настройки не тронуты, юниты не останавливались."""
    host = _Net(tmp_path).updated()
    _after_update(host)
    was = host.state()
    _exe(host.bin / "cp", '#!/bin/sh\ncase "$*" in *"/.prev-data/awg/. "*) exit 1 ;; esac\nexec /bin/cp "$@"\n')
    r = host.rollback()
    assert r.returncode == 1 and "данные снимка не легли рядом с нынешними" in r.stderr, r.stdout + r.stderr
    assert host.whose() == "new", "прежний код поставлен, а его данные не легли"
    now = host.state()
    for part in ("awg", "awg_modes", "root", "db", "etc"):
        assert now[part] == was[part], f"{part}: тронуто при отказе копирования"
    assert (host.snap / "awg" / "awg0.conf").read_text(encoding="utf-8") == AWG0, "снимок потерян"
    assert not [c for c in host.did() if c.startswith(("systemctl disable --now awg-", "awg ", "systemctl restart awg-"))]
    assert host.unit_state("awg-link@awglink2.service") == (True, True)
    assert not list(host.awg.parent.glob(".*prev-data-in*")) and not list(host.data.glob(".prev-data-in*"))


def test_a_snapshot_that_lost_its_configs_is_refused_before_anything_is_touched(tmp_path):
    host = _Net(tmp_path).updated()
    _after_update(host)
    was = host.state()
    meta = host.snap / "meta"
    meta.write_text("".join(ln + "\n" for ln in meta.read_text(encoding="utf-8").splitlines()
                            if not ln.startswith("SHA=") or " awg/" not in ln), encoding="utf-8")
    shutil.rmtree(host.snap / "awg")
    r = host.rollback()
    assert r.returncode == 1 and "снимок данных повреждён (не сошёлся с записанным sha256: awg)" in r.stderr, r.stderr
    assert host.state() == was and host.did() == []


def test_a_snapshot_taken_before_these_rules_leaves_configs_and_units_alone(tmp_path):
    """Снимок без каталога конфигов в meta: возврат базы и настроек как прежде,
    конфиги AWG, стороны шлюзов и юниты интерфейсов не трогаются."""
    host = _Net(tmp_path).updated()
    _after_update(host)
    was = host.state()
    meta = host.snap / "meta"
    meta.write_text("".join(ln + "\n" for ln in meta.read_text(encoding="utf-8").splitlines()
                            if not ln.startswith(("AWGDIR=", "GWSIDES=", "UNIT=")) and " awg/" not in ln and " gw/" not in ln),
                    encoding="utf-8")
    shutil.rmtree(host.snap / "awg"); shutil.rmtree(host.snap / "gw")
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    now = host.state()
    assert now["awg"] == was["awg"] and now["root"] == was["root"] and now["db"] == host.before["db"]
    assert not [c for c in host.did() if c.startswith(("awg", "systemctl disable --now awg-", "systemctl restart awg-"))]


def test_without_the_list_of_units_nothing_is_stopped(tmp_path):
    """Перечня юнитов в снимке нет (systemctl на момент снимка не отвечал) — состояние
    неизвестно: файлы возвращаются, а юнит, заведённый позже, не останавливается."""
    host = _Net(tmp_path).updated()
    _after_update(host)
    meta = host.snap / "meta"
    meta.write_text("".join(ln + "\n" for ln in meta.read_text(encoding="utf-8").splitlines() if not ln.startswith("UNIT=")),
                    encoding="utf-8")
    r = host.rollback()
    assert r.returncode == 0 and host.state() == host.before, r.stdout + r.stderr
    assert not [c for c in host.did() if c.startswith("systemctl disable --now awg-")], host.did()


def test_a_config_dir_named_by_the_snapshot_out_of_shape_is_not_touched(tmp_path):
    host = _Net(tmp_path).updated()
    _after_update(host)
    was = host.state()
    meta = host.snap / "meta"
    meta.write_text(meta.read_text(encoding="utf-8").replace(f"AWGDIR={host.awg}", "AWGDIR=/etc"), encoding="utf-8")
    r = host.rollback()
    assert "каталог конфигов AWG в снимке данных не по форме (/etc) — конфиги AWG не возвращены" in r.stderr, r.stderr
    assert "данные из снимка легли не полностью" in r.stderr and host.state()["awg"] == was["awg"]


# ── порт sshd ────────────────────────────────────────────────────────────────

def test_the_port_sshd_listens_on_matches_the_settings_and_nothing_is_written(tmp_path):
    host = _Net(tmp_path, port=2222).updated()
    host.live()
    host.sshd_listens(2222, fake=4444)
    r = host.rollback()
    assert r.returncode == 0 and host.state() == host.before, r.stdout + r.stderr
    assert "sshd" not in r.stderr and not [c for c in host.log() if c.startswith("settings.set_value")]


def test_a_port_changed_after_the_update_is_written_into_the_returned_settings(tmp_path):
    """После обновления порт sshd сменили с 22 на 2222: sshd откат не трогает, а в
    возвращённых настройках — фактический порт, записанный модулем настроек прежнего кода."""
    host = _Net(tmp_path, port=22).updated()
    host.live()
    host.sshd_listens(2222, fake=4444)
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert "settings.set_value app.network.ssh_port 2222" in host.log()
    assert "  ssh_port: 2222\n" in host.app.read_text(encoding="utf-8")
    assert ("порт sshd после обновления сменили: в возвращённые настройки записан порт 2222, который sshd слушает "
            "по факту (на момент снимка был 22)") in r.stderr, r.stderr
    log = host.log()
    assert log.index("settings.set_value app.network.ssh_port 2222") < log.index("systemctl start awg-bot")
    assert not [c for c in log if "ssh.service" in c or "sshd.service" in c], "откат тронул sshd"


def test_one_of_several_ports_of_sshd_is_enough(tmp_path):
    host = _Net(tmp_path, port=22).updated()
    host.live()
    host.sshd_listens(2222, 22)
    r = host.rollback()
    assert r.returncode == 0 and host.state() == host.before and "sshd" not in r.stderr, r.stdout + r.stderr


@pytest.mark.parametrize("how", ["no-answer", "not-sshd"])
def test_an_unknown_port_only_warns_and_the_rollback_goes_on(tmp_path, how):
    host = _Net(tmp_path, port=22).updated()
    host.live()
    host.sshd_listens(fake=4444)                         # настоящего sshd среди держателей сокетов нет
    r = host.rollback(env={"SS_RC": "1"} if how == "no-answer" else {})
    assert r.returncode == 0 and host.state() == host.before, r.stdout + r.stderr
    assert ("порт sshd по факту не узнан — в возвращённых настройках остался порт 22: сверь его с sshd, прежде чем "
            "включать фильтр SSH-доступа") in r.stderr, r.stderr
    assert f"готово: службы прежней версии v{OLD} запущены" in r.stdout


def test_a_socket_held_by_systemd_is_asked_through_sshd_itself(tmp_path):
    """Сокет держит systemd (ssh.socket): среди процессов sshd нет — порт называет `sshd -T`."""
    host = _Net(tmp_path, port=22).updated()
    host.live()
    host.sshd_listens()
    _exe(host.bin / "sshd", '#!/bin/sh\necho "port 2022"\necho "addressfamily any"\n')
    r = host.rollback(env={"SOCKET_RC": "0"})
    assert r.returncode == 0 and "settings.set_value app.network.ssh_port 2022" in host.log(), r.stdout + r.stderr


def test_a_port_that_cannot_be_written_is_told_with_the_way_to_fix_it(tmp_path):
    host = _Net(tmp_path, port=22).updated()
    host.live()
    host.sshd_listens(2222)
    r = host.rollback(env={"SET_FAIL": "1"})
    assert r.returncode == 0 and host.state() == host.before, r.stdout + r.stderr
    assert (f"sshd слушает порт 2222, а в возвращённых настройках — 22, и записать новый не удалось: исправь "
            f"network.ssh_port в {host.conf}/app.yaml, иначе фильтр SSH-доступа закроет вход") in r.stderr, r.stderr


def test_a_gateway_is_not_asked_about_the_port(tmp_path):
    """Шлюз следует за фактическим портом sshd сам — в его настройки откат порт не пишет."""
    host = _Net(tmp_path)
    host.app.write_text('role: "gateway"\nnetwork:\n  ssh_port: 22\n', encoding="utf-8")
    host.before = host.state(host.inst / ".prev-code", host.env_old)
    host.updated()
    host.sshd_listens(2222)
    r = host.rollback()
    assert r.returncode == 0 and host.state() == host.before and "sshd" not in r.stderr, r.stdout + r.stderr


# ── отметки пары серверов ────────────────────────────────────────────────────
PAIR_KEYS = ("rsv_pkg_in", "rsv_guest_links", "rsv_jrn_in", "rsv_jrn_out", "rsv_quorum", "rsv_probes", "rsv_qkeys",
             "rsv_qlog", "rsv_rfpeer")
JRN_TABLES = ("jrn_meta", "jrn_events", "jrn_tail", "jrn_counts", "jrn_seen")


def _database(path: Path, *, pair: bool) -> None:
    """База прежней версии: отметки пары, снимки списков, журнал данных, чужие ключи."""
    path.unlink(missing_ok=True)
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE server_state (key TEXT PRIMARY KEY, value TEXT)")
    con.execute("CREATE TABLE reserve_peer (id INTEGER PRIMARY KEY, name TEXT)")
    for table in JRN_TABLES:
        con.execute(f"CREATE TABLE {table} (n INTEGER)")
        con.execute(f"INSERT INTO {table} VALUES (1)")
    for key in (*PAIR_KEYS, "rsv_view", "list_snap:7:1", "schema_line"):
        con.execute("INSERT INTO server_state VALUES (?, ?)", (key, "DUMMY"))
    if pair:
        con.execute("INSERT INTO reserve_peer VALUES (1, 'Beta')")
    con.commit(); con.close()


def _keys(path: Path) -> set[str]:
    con = sqlite3.connect(path)
    try:
        return {r[0] for r in con.execute("SELECT key FROM server_state")}
    finally:
        con.close()


def _paired(tmp_path, *, pair: bool) -> _Net:
    host = _Net(tmp_path)
    _database(host.data / "bot.db", pair=pair)
    host.before = host.state(host.inst / ".prev-code", host.env_old)
    host.updated()
    host.live()
    return host


def test_with_a_pair_the_marks_are_stripped_by_the_entry_of_the_returned_code(tmp_path):
    host = _paired(tmp_path, pair=True)
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    keys = _keys(host.data / "bot.db")
    assert not {k for k in keys if k.startswith("rsv_")} and "schema_line" in keys, keys
    assert "отметки пары серверов в возвращённой базе вычищены — пара соберёт их заново обменом со вторым сервером" in r.stdout


def test_without_a_pair_the_step_is_silent_and_the_database_is_left_as_it_was(tmp_path):
    host = _paired(tmp_path, pair=False)
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert set(PAIR_KEYS) <= _keys(host.data / "bot.db"), "без пары вход чистки вызван"
    assert "пары" not in r.stdout + r.stderr and "пара " not in r.stdout + r.stderr


def test_a_database_that_is_not_one_is_not_a_pair(tmp_path):
    host = _Net(tmp_path)
    (host.data / "bot.db").write_bytes(b"DUMMY not a database")
    host.before = host.state(host.inst / ".prev-code", host.env_old)
    host.updated()
    host.live()
    r = host.rollback()
    assert r.returncode == 0 and host.state() == host.before, r.stdout + r.stderr
    assert "пары" not in r.stdout + r.stderr


def test_a_refused_strip_is_told_and_the_rollback_goes_on(tmp_path):
    host = _paired(tmp_path, pair=True)
    r = host.rollback(env={"STRIP_FAIL": "1"})
    assert r.returncode == 0 and set(PAIR_KEYS) <= _keys(host.data / "bot.db"), r.stdout + r.stderr
    assert ("отметки пары серверов в возвращённой базе не вычищены — резерв может не сойтись со вторым сервером: "
            "загляни в «🛟 Резерв» после запуска") in r.stderr, r.stderr
    assert f"готово: службы прежней версии v{OLD} запущены" in r.stdout


def _from_tag(tag: str, path: str) -> str:
    if not shutil.which("git"):
        pytest.skip("нет git")
    done = subprocess.run(["git", "-C", str(ROOT), "show", f"{tag}:{path}"], capture_output=True, timeout=20)
    if done.returncode != 0:
        pytest.skip(f"в этой копии нет тега {tag}")
    return done.stdout.decode("utf-8")


def test_the_entry_of_the_previous_release_strips_the_list_the_backup_strips(tmp_path):
    """Вход, который зовёт откат, — у выпуска v4.2.0 на месте, зовётся одним
    соединением и снимает тот же перечень, что его резервная копия: ключи пары,
    снимки списков, журнал данных. Прочее в базе остаётся."""
    text = _from_tag("v4.2.0", "awgbot/domain/backup/archive.py")
    start = text.index("def _strip_foreign_share(con)")
    func = text[start:text.index("\nclass ", start)]
    assert func.startswith("def _strip_foreign_share(con) -> None:"), func[:80]
    for key in PAIR_KEYS:
        assert f'"{key}"' in func, f"{key}: перечень v{OLD} другой — сверь PAIR_KEYS и описание шага"
    host = _paired(tmp_path, pair=True)
    old = host.snap / "code" / "awgbot"
    (old / "domain" / "backup" / "archive.py").write_text("from __future__ import annotations\n\n" + func, encoding="utf-8")
    (old / "infra" / "db").mkdir(parents=True)
    (old / "infra" / "db" / "listsnap.py").write_text("WHERE = \"key LIKE 'list_snap:%'\"\n", encoding="utf-8")
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert _keys(host.data / "bot.db") == {"rsv_view", "schema_line"}
    con = sqlite3.connect(host.data / "bot.db")
    try:
        assert all(con.execute(f"SELECT count(*) FROM {t}").fetchone()[0] == 0 for t in JRN_TABLES)
        assert con.execute("SELECT count(*) FROM reserve_peer").fetchone()[0] == 1, "сама пара из базы убрана"
    finally:
        con.close()
    assert "отметки пары серверов в возвращённой базе вычищены" in r.stdout


def test_the_settings_module_of_the_previous_release_takes_the_call_the_rollback_makes():
    """Запись порта идёт вызовами `settings.init(каталог)` и
    `settings.set_value("app.network.ssh_port", число)` — оба у v4.2.0 на месте."""
    text = _from_tag("v4.2.0", "awgbot/core/settings.py")
    assert "\ndef init(conf_dir) -> None:" in text and "\ndef set_value(key: str, value: Any)" in text
    assert "app.network.ssh_port" in text, "ключ порта в настройках v4.2.0 зовётся иначе"
    assert NEW != OLD

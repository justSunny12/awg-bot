"""Резолвер гостевой зоны перезапускается без обращения гостя к systemd, и
systemd хоста юнитам зоны закрыт.

Гость только кладёт проверенный файл списков (`infra/routing/feeds.write_dnsmasq_conf`);
перезапуск делает systemd по записи файла: юнит наблюдения за путём и разовый
юнит перезапуска, их ставит и снимает скрипт зоны (`install/reserve-zone-setup.sh`:
`--take` пишет и запускает, снятие останавливает, `--wipe` убирает файлы). Разовый
юнит после перезапуска кладёт рядом отметку — копию списков, с которыми резолвер
поднят; гость ждёт её, как прежде ждал `systemctl restart`. В юнитах гостя и
резолвера закрыты сокеты менеджера systemd, его varlink, системная шина и
initctl; сокеты журнала — нет (журнал гостя — своё пространство).

Скрипт гоняется bash'ем: функции и переменные — из самого скрипта, пути юнитов
перенаправлены во временный каталог, `systemctl`, `ip`, `awg`, `nft`, `sysctl`
подменены в PATH и пишут журнал.

Цена ошибки: гость, перезапускающий резолвер через systemctl, держит канал к
менеджеру systemd хоста — запуск любого юнита и любой команды от root мимо
песочницы; запись, вернувшая «готово» до перезапуска, — досев набора спрашивает
резолвер со старыми списками; наблюдение, пережившее снятие зоны, — перезапуск
резолвера, которого нет, на каждую запись в хранилище.
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from awgbot.infra.routing import feeds
from awgbot.infra.routing.base import RoutingError
from tests.conftest import fake_cmd
from tests.zoneuser import GUEST_INACTIVE, fake_guest_user
from tests.zonekit import ZoneRuns, resolver_watch

pytestmark = pytest.mark.unit

TEXT = "nftset=/a.ru/4#inet#awg_bot_route#vpn_base\n"
SCRIPT = Path(__file__).resolve().parents[2] / "install" / "reserve-zone-setup.sh"
SRC = SCRIPT.read_text(encoding="utf-8")
LIB = SRC[:SRC.rindex('\ncase "${1:-}" in')]
CLOSED = {"-/run/systemd/private", "-/run/systemd/io.systemd.Manager", "-/run/dbus/system_bus_socket", "-/run/initctl"}


# ── запись гостя ────────────────────────────────────────────────────────────
def test_the_guest_writes_the_file_and_never_asks_systemd(tmp_path, monkeypatch):
    path = tmp_path / "dnsmasq-rf.conf"
    zone = ZoneRuns(monkeypatch)
    restarts = resolver_watch(monkeypatch)
    assert feeds.write_dnsmasq_conf(TEXT, str(path)) is True
    assert path.read_text(encoding="utf-8") == TEXT and restarts == [str(path)]
    assert [a[:2] for a in zone.argv()] == [("dnsmasq", "--test")], zone.argv()
    assert not hasattr(feeds, "systemd"), "запись списков снова берёт infra/systemd"


def test_the_write_returns_only_after_the_restart_happened(tmp_path, monkeypatch):
    """Перезапуск — после записи, чужим процессом: запись ждёт его отметку."""
    path = tmp_path / "dnsmasq-rf.conf"
    ZoneRuns(monkeypatch)
    placed = threading.Event()
    real = feeds._put_in_place

    def put(tmp, p):
        real(tmp, p)
        placed.set()
    monkeypatch.setattr(feeds, "_put_in_place", put)

    def systemd():
        assert placed.wait(10)
        assert not done, "запись вернулась до перезапуска"
        mark = Path(feeds.applied_path())
        mark.parent.mkdir(parents=True, exist_ok=True)
        mark.write_text(TEXT, encoding="utf-8")
    done: list[bool] = []
    t = threading.Thread(target=systemd)
    t.start()
    done.append(feeds.write_dnsmasq_conf(TEXT, str(path)))
    t.join(10)
    assert done == [True] and not t.is_alive()


def test_no_restart_in_time_is_a_routing_error_and_the_file_stays(tmp_path, monkeypatch):
    """Не дождались — отказ, как прежде отказ перезапуска; файл записан, и тот же
    текст повторно — не «без изменений»: резолвер его не применил, запись и ожидание
    идут снова (и снова отказ)."""
    path = tmp_path / "dnsmasq-rf.conf"
    ZoneRuns(monkeypatch)
    resolver_watch(monkeypatch, restarts=False)
    monkeypatch.setattr(feeds, "APPLY_WAIT_S", 0)
    with pytest.raises(RoutingError) as ei:
        feeds.write_dnsmasq_conf(TEXT, str(path))
    assert "dnsmasq" in str(ei.value)
    assert path.read_text(encoding="utf-8") == TEXT
    with pytest.raises(RoutingError):
        feeds.write_dnsmasq_conf(TEXT, str(path))


def test_an_old_mark_with_the_same_text_does_not_count(tmp_path, monkeypatch):
    """Отметка прежнего перезапуска с тем же текстом (A → B без перезапуска → A)
    за перезапуск по этой записи не сходит."""
    path = tmp_path / "dnsmasq-rf.conf"
    path.write_text("# прежние\n", encoding="utf-8")
    mark = Path(feeds.applied_path())
    mark.parent.mkdir(parents=True, exist_ok=True)
    mark.write_text(TEXT, encoding="utf-8")
    ZoneRuns(monkeypatch)
    resolver_watch(monkeypatch, restarts=False)
    monkeypatch.setattr(feeds, "APPLY_WAIT_S", 0)
    with pytest.raises(RoutingError):
        feeds.write_dnsmasq_conf(TEXT, str(path))


def test_the_same_text_is_neither_checked_nor_restarted(tmp_path, monkeypatch):
    """Тот же текст в файле и в отметке (резолвер поднят с ним) — ни проверки, ни записи."""
    path = tmp_path / "dnsmasq-rf.conf"
    path.write_text(TEXT, encoding="utf-8")
    mark = Path(feeds.applied_path())
    mark.parent.mkdir(parents=True, exist_ok=True)
    mark.write_text(TEXT, encoding="utf-8")
    zone = ZoneRuns(monkeypatch)
    restarts = resolver_watch(monkeypatch)
    assert feeds.write_dnsmasq_conf(TEXT, str(path)) is False
    assert zone.runs == [] and restarts == []


def test_the_mark_is_where_the_restart_unit_puts_it():
    """Отметка — в каталоге состояния зоны (гость туда не пишет), там же и списки,
    которые читает резолвер; следят — за файлом гостя в хранилище."""
    from awgbot.infra import rsvzone
    assert feeds.applied_path() == str(rsvzone.STATE_DIR / "dnsmasq-rf.applied")
    assert 'mv -f "$tmp" "$STATE_DIR/dnsmasq-rf.applied"' in SRC
    assert 'say "conf-file=$STATE_DIR/dnsmasq-rf.conf"' in SRC, "резолвер зоны читает не проверенную копию"
    assert "PathChanged=$RUN/dnsmasq-rf.conf" in SRC


# ── скрипт зоны ─────────────────────────────────────────────────────────────
class _Zone:
    """Скрипт зоны с путями юнитов во временном каталоге и подставными программами."""

    def __init__(self, tmp: Path):
        self.tmp = tmp
        self.bin = tmp / "bin"
        self.bin.mkdir()
        fake_guest_user(self.bin)
        self.units = tmp / "units"
        self.units.mkdir()
        self.log = tmp / "calls.log"
        self.log.write_text("", encoding="utf-8")
        self.run_dir = tmp / "run"
        self.ns = tmp / "ns"
        self.ns.write_text("")
        fake_cmd(self.bin / "ip", f'echo "ip $*" >> {self.log}\n'
                                  'if [ "$1 $2" = "netns exec" ]; then shift 3; exec "$@"; fi\n'
                                  'if [ "$1 $2" = "link show" ]; then exit 1; fi\n'
                                  'if [ "$1 $2" = "rule del" ]; then exit 1; fi\nexit 0\n')
        for name in ("awg", "nft", "sysctl", "systemctl", "umount", "tc"):
            head = GUEST_INACTIVE if name == "systemctl" else ""
            fake_cmd(self.bin / name, head + f'echo "{name} $*" >> {self.log}\nexit 0\n')
        fake_cmd(self.bin / "mountpoint", "exit 1\n")

    def path(self, name: str) -> Path:
        return self.units / name

    def run(self, func: str, *, stdin: str = "", **env: str) -> subprocess.CompletedProcess:
        u = self.units
        driver = (LIB + "\n"
                  f'NS="{self.ns}"; UNIT="{u}/awg-bot-guest.service"; DNS_UNIT="{u}/awg-bot-guest-dns.service"\n'
                  f'DNS_PATH_UNIT="{u}/awg-bot-guest-dns-reload.path"; DNS_RELOAD_UNIT="{u}/awg-bot-guest-dns-reload.service"\n'
                  f'JOURNAL_CONF="{u}/journald.conf"\n'
                  'need_root() { :; }\n'
                  'store_mount() { mkdir -p "$RUN/data" "$RUN/conf" "$RUN/awg"; }\n'
                  f'{func}\n')
        pydir = os.path.dirname(sys.executable)
        full = {"PATH": f"{self.bin}:{pydir}:/usr/bin:/bin", "RSV_ZONE": "awgtst-none", "RSV_RUN": str(self.run_dir),
                "RSV_VAR": str(self.tmp / "var"), "RSV_STATE_DIR": str(self.tmp / "state")}
        full.update(env)
        return subprocess.run(["bash", "-c", driver], input=stdin, capture_output=True, text=True, timeout=30, env=full)

    def calls(self, prefix: str = "systemctl") -> list[str]:
        return [ln for ln in self.log.read_text(encoding="utf-8").splitlines() if ln.startswith(prefix)]

    def keys(self, name: str) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for ln in self.path(name).read_text(encoding="utf-8").splitlines():
            if "=" in ln and not ln.startswith("#"):
                k, v = ln.split("=", 1)
                out.setdefault(k, []).append(v)
        return out


CONF = ("[Interface]\nAddress = 10.8.1.1/24\nListenPort = 45877\nPrivateKey = DUMMY-priv\n\n"
        "[Peer]\nPublicKey = DUMMY-pub\nAllowedIPs = 10.8.1.2/32\n")


@pytest.fixture()
def zone(tmp_path):
    return _Zone(tmp_path)


def test_the_units_watch_the_lists_and_restart_the_resolver(zone):
    r = zone.run("write_units awg0")
    assert r.returncode == 0, r.stderr
    run = str(zone.run_dir)
    path = zone.keys("awg-bot-guest-dns-reload.path")
    assert path["PathChanged"] == [f"{run}/dnsmasq-rf.conf"] and path["Unit"] == ["awg-bot-guest-dns-reload.service"]
    reload = zone.keys("awg-bot-guest-dns-reload.service")
    assert reload["Type"] == ["oneshot"]
    assert reload["ExecStart"] == ["/opt/awg-bot/install/reserve-zone-setup.sh --dns-apply"]
    assert "ExecStartPost" not in reload, "копия по путям гостя от root"
    assert f"RSV_STATE_DIR={zone.tmp / 'state'}" in reload["Environment"][0].split()
    assert "NetworkNamespacePath" not in reload, "перезапуск резолвера — у хоста, а не в зоне"


@pytest.mark.parametrize("unit", ["awg-bot-guest.service", "awg-bot-guest-dns.service"])
def test_the_zone_units_have_systemd_closed_and_the_journal_open(zone, unit):
    assert zone.run("write_units awg0").returncode == 0
    keys = zone.keys(unit)
    hidden = {p for line in keys["InaccessiblePaths"] for p in line.split()}
    assert CLOSED <= hidden, f"systemd хоста открыт юниту {unit}: {sorted(CLOSED - hidden)}"
    assert "-/run/awg-core" in hidden, "прежние закрытия пропали"
    assert not [p for p in hidden if "journal" in p], "сокеты журнала закрыты — журнал гостя не пишется"
    if unit == "awg-bot-guest.service":
        assert keys["LogNamespace"] == ["awgtst-none"]


def test_take_starts_the_watch_after_the_resolver_and_before_the_guest(zone):
    zone.run_dir.joinpath("env").parent.mkdir(parents=True, exist_ok=True)
    zone.run_dir.joinpath("env").write_text("BOT_TOKEN=DUMMY\n", encoding="utf-8")
    r = zone.run("cmd_take", stdin=CONF, GUEST_IF="awg0", GUEST_ADDR="10.8.1.1/24")
    assert r.returncode == 0 and "take: ok" in r.stdout, r.stdout + r.stderr
    assert zone.path("awg-bot-guest-dns-reload.path").exists() and zone.path("awg-bot-guest-dns-reload.service").exists()
    calls = zone.calls()
    dns = calls.index("systemctl restart awg-bot-guest-dns.service")
    watch = calls.index("systemctl restart awg-bot-guest-dns-reload.path")
    guest = calls.index("systemctl restart awg-bot-guest.service")
    assert dns < watch < guest, calls


def test_a_watch_that_did_not_start_is_said_and_the_take_goes_on(tmp_path):
    runs = {}
    for name, fail in (("ok", False), ("fail", True)):
        (tmp_path / name).mkdir()
        z = _Zone(tmp_path / name)
        if fail:
            fake_cmd(z.bin / "systemctl", GUEST_INACTIVE + f'echo "systemctl $*" >> {z.log}\n'
                                          'case "$*" in *reload.path*) exit 1 ;; esac\nexit 0\n')
        runs[name] = z.run("cmd_take", stdin=CONF, GUEST_IF="awg0", GUEST_ADDR="10.8.1.1/24")
        assert runs[name].returncode == 0 and "take: ok" in runs[name].stdout, runs[name].stdout + runs[name].stderr
    extra = [ln for ln in runs["fail"].stdout.splitlines() if ln not in runs["ok"].stdout.splitlines()]
    assert len(extra) == 1 and extra[0].strip(), extra


@pytest.mark.parametrize("mode", ["cmd_teardown", "cmd_relay"])
def test_taking_the_guest_down_stops_the_watch_first(zone, mode):
    r = zone.run(mode)
    assert r.returncode == 0, r.stderr
    calls = zone.calls()
    assert calls[0] == "systemctl stop awg-bot-guest-dns-reload.path", calls
    assert calls.index("systemctl stop awg-bot-guest.service") > 0


def test_wipe_removes_both_units(zone):
    assert zone.run("write_units awg0").returncode == 0
    r = zone.run("cmd_wipe")
    assert r.returncode == 0, r.stderr
    left = sorted(p.name for p in zone.units.iterdir())
    assert left == [], f"после стирания остались юниты: {left}"

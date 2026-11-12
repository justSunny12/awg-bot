"""Гостевой экземпляр не от root — скрипт зоны (`install/reserve-zone-setup.sh`).

- пользователь гостя заводится один раз (повтор — без `useradd`); юнит гостя —
  с его пользователем и группой, двумя сетевыми привилегиями внешними и без
  файла окружения из хранилища (его читал бы systemd от root);
- `--take` отдаёт хранилище и диск гостю после всех своих записей и до
  запуска гостя;
- закладка в каталог гостя (`guest_put`) не идёт по ссылке ни на месте
  файла, ни на месте каталога пути — на настоящей файловой системе;
- резолвер зоны читает конфиг и проверенные списки из каталога состояния
  зоны; разовый юнит перезапуска (`--dns-apply`) кладёт туда копию файла
  гостя только проверенной той же формой строк, что у гостя, и только
  обычный файл в пределе; иначе резолвер не тронут и отметки нет;
- хранилище перед процессом открытия — заново пустым и только при
  неработающем госте; перемонтирование размером его не стирает;
- `--restart-clone` читает конфиг клона без следования ссылкам и отдаёт срез
  awg вводом, а не файлом гостя;
- по тексту: прямой записи от root по путям хранилища и диска гостя нет.

Скрипт гоняется bash'ем: функции — из самого скрипта, пути — во временном
каталоге, программы хоста подменены в PATH и пишут журнал.

Цена ошибки: root, пишущий по ссылке гостя, — запись его текста в любой файл
хоста; резолвер от root, читающий файл гостя, — директивы dnsmasq от root
(свой файл журнала, скрипт DHCP); гость от root — сигналы первому процессу.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from awgbot.infra.routing import feeds
from tests.conftest import fake_cmd
from tests.zoneuser import GUEST_USER, fake_guest_user

pytestmark = pytest.mark.unit

SCRIPT = Path(__file__).resolve().parents[2] / "install" / "reserve-zone-setup.sh"
SRC = SCRIPT.read_text(encoding="utf-8")
LIB = SRC[:SRC.rindex('\ncase "${1:-}" in')]
LISTS = "nftset=/a.ru/4#inet#awg_bot_route#vpn_base\n# комментарий\n"
CONF = ("[Interface]\nAddress = 10.8.1.1/24\nListenPort = 45877\nPrivateKey = DUMMY-priv\nMTU = 1376\n\n"
        "[Peer]\nPublicKey = DUMMY-pub\nAllowedIPs = 10.8.1.2/32\n")


class _Zone:
    def __init__(self, tmp: Path, *, user: bool = True):
        self.tmp = tmp
        self.bin = tmp / "bin"
        self.bin.mkdir()
        self.units = tmp / "units"
        self.units.mkdir()
        self.log = tmp / "calls.log"
        self.log.write_text("", encoding="utf-8")
        self.run_dir, self.var, self.state = tmp / "run", tmp / "var", tmp / "state"
        self.ns = tmp / "ns"
        self.ns.write_text("")
        fake_guest_user(self.bin, exists=user, log=self.log)
        fake_cmd(self.bin / "ip", f'echo "ip $*" >> {self.log}\n'
                                  'if [ "$1 $2" = "netns exec" ]; then shift 3; exec "$@"; fi\n'
                                  'if [ "$1 $2" = "link show" ]; then exit 1; fi\n'
                                  'if [ "$1 $2" = "rule del" ]; then exit 1; fi\nexit 0\n')
        fake_cmd(self.bin / "awg", f'echo "awg $*" >> {self.log}\n'
                                   f'if [ "$1" = setconf ] && [ "$3" = /dev/stdin ]; then cat > {tmp}/fed; fi\nexit 0\n')
        for name in ("nft", "sysctl", "tc"):
            fake_cmd(self.bin / name, f'echo "{name} $*" >> {self.log}\nexit 0\n')
        self.mark = tmp / ".mounted"                     # смонтировано ли хранилище: снимает umount, ставит mount
        fake_cmd(self.bin / "umount", f'echo "umount $*" >> {self.log}\nrm -f {self.mark}\nexit 0\n')
        fake_cmd(self.bin / "mount", f'echo "mount $*" >> {self.log}\n: > {self.mark}\nexit 0\n')
        fake_cmd(self.bin / "mountpoint", f'[ -e {self.mark} ]\n')
        self.guest_state(active=False)
        self.mounted(False)

    def guest_state(self, *, active: bool) -> None:
        fake_cmd(self.bin / "systemctl", f'echo "systemctl $*" >> {self.log}\n'
                                         f'case "$*" in "is-active --quiet awg-bot-guest.service") exit {0 if active else 3} ;;\n'
                                         f'  "is-active awg-bot-guest.service") echo {"active" if active else "inactive"}; '
                                         f'exit {0 if active else 3} ;; esac\n'
                                         'exit 0\n')

    def mounted(self, yes: bool) -> None:
        if yes:
            self.mark.write_text("", encoding="utf-8")
        elif self.mark.exists():
            self.mark.unlink()

    def run(self, body: str, *, stdin: str = "", **env: str) -> subprocess.CompletedProcess:
        u = self.units
        driver = (LIB + "\n"
                  f'NS="{self.ns}"; UNIT="{u}/awg-bot-guest.service"; DNS_UNIT="{u}/awg-bot-guest-dns.service"\n'
                  f'DNS_PATH_UNIT="{u}/awg-bot-guest-dns-reload.path"; DNS_RELOAD_UNIT="{u}/awg-bot-guest-dns-reload.service"\n'
                  f'JOURNAL_CONF="{u}/journald.conf"\n'
                  'need_root() { :; }\n'
                  f'{body}\n')
        full = {"PATH": f"{self.bin}:{os.path.dirname(sys.executable)}:/usr/bin:/bin", "RSV_ZONE": "awgtst-none",
                "RSV_RUN": str(self.run_dir), "RSV_VAR": str(self.var), "RSV_STATE_DIR": str(self.state),
                "INSTALL_DIR": str(self.tmp / "opt")}
        full.update(env)
        return subprocess.run(["bash", "-c", driver], input=stdin, capture_output=True, text=True, timeout=30, env=full)

    def calls(self) -> list[str]:
        return self.log.read_text(encoding="utf-8").splitlines()

    def keys(self, name: str) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for ln in (self.units / name).read_text(encoding="utf-8").splitlines():
            if "=" in ln and not ln.startswith("#"):
                k, v = ln.split("=", 1)
                out.setdefault(k, []).append(v)
        return out


@pytest.fixture()
def zone(tmp_path):
    return _Zone(tmp_path)


# ── пользователь и юнит ─────────────────────────────────────────────────────

def test_the_guest_user_is_made_once_as_a_system_user_without_home_and_login(tmp_path):
    z = _Zone(tmp_path, user=False)
    r = z.run("guest_user_ensure; guest_user_ensure; guest_ids")
    assert r.returncode == 0, r.stderr
    made = [c for c in z.calls() if c.startswith("useradd ")]
    assert len(made) == 1, made
    args = made[0].split()
    assert args[-1] == GUEST_USER and "--system" in args and "--no-create-home" in args
    assert args[args.index("--shell") + 1] == "/usr/sbin/nologin"
    assert r.stdout == f"{os.getuid()} {os.getgid()}"


def test_the_guest_unit_runs_as_the_guest_with_the_two_network_rights_and_no_root_read_env(zone):
    assert zone.run("write_units awg0").returncode == 0
    keys = zone.keys("awg-bot-guest.service")
    assert keys["User"] == [GUEST_USER] and keys["Group"] == [GUEST_USER]
    assert keys["AmbientCapabilities"] == ["CAP_NET_ADMIN CAP_NET_RAW"]
    assert keys["CapabilityBoundingSet"] == ["CAP_NET_ADMIN CAP_NET_RAW"]
    assert "DynamicUser" not in keys
    assert "EnvironmentFile" not in keys, "файл окружения из хранилища гостя читал бы systemd от root"
    assert f"AWG_BOT_ENV={zone.run_dir}/env" in keys["Environment"], "приложение читает файл окружения само"
    assert f"{zone.state}/resolv.conf:/etc/resolv.conf" in keys["BindReadOnlyPaths"]
    assert keys["ReadWritePaths"] == [f"{zone.run_dir} {zone.var}"]
    dns = zone.keys("awg-bot-guest-dns.service")
    assert dns["ExecStart"] == [f"/usr/sbin/dnsmasq -k --conf-file={zone.state}/dnsmasq.conf"]


def test_take_hands_the_store_to_the_guest_after_every_write_and_before_the_guest(zone):
    (zone.run_dir / "awg").mkdir(parents=True)
    (zone.run_dir / "env").write_text("BOT_TOKEN=DUMMY\n", encoding="utf-8")
    spy = (f'eval "orig_$(declare -f guest_put)"\n'
           f'guest_put() {{ echo "put $1/$2" >> {zone.log}; orig_guest_put "$@"; }}\n'
           f'eval "orig_$(declare -f guest_hand)"\n'
           f'guest_hand() {{ echo "hand" >> {zone.log}; orig_guest_hand "$@"; }}\n')
    r = zone.run(spy + "cmd_take", stdin=CONF, GUEST_IF="awg0", GUEST_ADDR="10.8.1.1/24")
    assert r.returncode == 0 and "take: ok" in r.stdout, r.stdout + r.stderr
    calls = zone.calls()
    puts = [i for i, c in enumerate(calls) if c.startswith("put ")]
    hand = calls.index("hand")
    guest = calls.index("systemctl restart awg-bot-guest.service")
    assert puts and max(puts) < hand < guest, calls
    for d in (zone.run_dir, zone.var):
        st = os.lstat(d)
        assert (st.st_uid, st.st_gid, st.st_mode & 0o777) == (os.getuid(), os.getgid(), 0o700), d
    # конфиг резолвера и resolv.conf гостя — в каталоге состояния, не в хранилище гостя
    assert (zone.state / "dnsmasq.conf").exists() and (zone.state / "resolv.conf").exists()
    assert not (zone.run_dir / "dnsmasq.conf").exists() and not (zone.run_dir / "resolv.conf").exists()
    assert f"conf-file={zone.state}/dnsmasq-rf.conf" in (zone.state / "dnsmasq.conf").read_text(encoding="utf-8")


def _other_gid(base: Path) -> int:
    """Группа процесса теста, кроме основной и кроме группы временного каталога: передача гостю с
    ней видна по владельцу (сменить группу своего файла на свою же дополнительную может и не root).
    Новый файл получает группу каталога, а не процесса (так на BSD и macOS и в каталоге с setgid) —
    поэтому «не тронуто» сверяется с группой до передачи, а не с группой процесса."""
    other = [g for g in os.getgroups() if g not in (os.getgid(), os.lstat(base).st_gid)]
    if not other:
        pytest.skip("у процесса теста нет дополнительной группы — передачу владельцев не увидеть")
    return other[0]


def _hand(zone, folder: Path, gid: int) -> subprocess.CompletedProcess:
    return zone.run(f'"$PY" -I -c "$ZONE_PY" hand "{folder}" {os.getuid()} {gid}')


def test_a_hard_link_in_the_guest_directories_is_not_handed_over(zone):
    gid = _other_gid(zone.tmp)
    zone.var.mkdir()
    (zone.var / "own").write_text("x", encoding="utf-8")
    (zone.tmp / "host-file").write_text("host", encoding="utf-8")
    os.link(zone.tmp / "host-file", zone.var / "planted")
    was = os.lstat(zone.tmp / "host-file").st_gid
    r = _hand(zone, zone.var, gid)
    assert r.returncode == 0, r.stderr
    assert os.lstat(zone.var / "own").st_gid == gid and os.lstat(zone.var).st_gid == gid
    assert os.lstat(zone.tmp / "host-file").st_gid == was != gid, "жёсткая ссылка отдала гостю чужой файл"


def test_the_hand_over_does_not_follow_links_in_place_of_a_directory_or_a_file(zone):
    """Ссылка на месте каталога и на месте файла меняет владельца сама (остаётся ссылкой),
    а её цель — ни владельца, ни прав, ни содержимого — не меняет; свои каталоги — 0700."""
    gid = _other_gid(zone.tmp)
    victim = zone.tmp / "victim"
    (victim / "sub").mkdir(parents=True)
    (victim / "sub" / "file").write_text("host", encoding="utf-8")
    os.chmod(victim, 0o755)
    os.chmod(victim / "sub", 0o755)
    (zone.tmp / "host-file").write_text("host", encoding="utf-8")
    (zone.var / "a").mkdir(parents=True)
    (zone.var / "a" / "conf").symlink_to(victim)
    (zone.var / "rep.bin").symlink_to(zone.tmp / "host-file")
    targets = (victim, victim / "sub", victim / "sub" / "file", zone.tmp / "host-file")
    was = {t: os.lstat(t).st_gid for t in targets}
    r = _hand(zone, zone.var, gid)
    assert r.returncode == 0, r.stderr
    for target in targets:
        st = os.lstat(target)
        assert st.st_gid == was[target] != gid, f"передача прошла по ссылке: {target}"
    assert os.lstat(victim).st_mode & 0o777 == 0o755 and os.lstat(victim / "sub").st_mode & 0o777 == 0o755
    assert (zone.var / "a" / "conf").is_symlink() and os.lstat(zone.var / "a" / "conf").st_gid == gid
    assert (zone.var / "rep.bin").is_symlink() and os.lstat(zone.var / "rep.bin").st_gid == gid
    assert os.lstat(zone.var / "a").st_mode & 0o777 == 0o700 and os.lstat(zone.var / "a").st_gid == gid


def test_a_linked_top_directory_is_not_handed_over(zone):
    gid = _other_gid(zone.tmp)
    victim = zone.tmp / "victim"
    victim.mkdir()
    os.chmod(victim, 0o755)
    was = os.lstat(victim).st_gid
    zone.var.symlink_to(victim)
    assert _hand(zone, zone.var, gid).returncode != 0
    assert os.lstat(victim).st_gid == was != gid and os.lstat(victim).st_mode & 0o777 == 0o755


# ── закладка в каталог гостя ────────────────────────────────────────────────

def test_a_placement_replaces_a_link_in_place_of_the_file_and_does_not_follow_it(zone):
    zone.run_dir.mkdir()
    (zone.tmp / "victim").write_text("host", encoding="utf-8")
    (zone.run_dir / "tg_take").symlink_to(zone.tmp / "victim")
    r = zone.run(f'guest_put "{zone.run_dir}" tg_take 600', stdin="1")
    assert r.returncode == 0, r.stderr
    assert (zone.tmp / "victim").read_text(encoding="utf-8") == "host"
    got = zone.run_dir / "tg_take"
    st = os.lstat(got)
    assert not got.is_symlink() and got.read_text(encoding="utf-8") == "1"
    assert (st.st_uid, st.st_gid, st.st_mode & 0o777) == (os.getuid(), os.getgid(), 0o600)


def test_a_placement_through_a_linked_directory_is_refused(zone):
    zone.run_dir.mkdir()
    victim = zone.tmp / "victim"
    victim.mkdir()
    (zone.run_dir / "awg").symlink_to(victim)
    r = zone.run(f'guest_put "{zone.run_dir}/awg" awg0.conf 600', stdin="[Interface]\n")
    assert r.returncode != 0
    assert list(victim.iterdir()) == [], "закладка прошла по ссылке на каталог"


# ── резолвер зоны: проверенные списки в каталоге состояния ──────────────────

def test_the_lines_form_of_the_restart_unit_is_the_guests_form():
    m = re.search(r'^LINE = re\.compile\(r"(.*)"\)$', SRC, re.M)
    assert m, "форма строк списков у разового юнита не найдена"
    assert m.group(1) == feeds._LINE_OK.pattern


def _lists(zone, text: str | None = LISTS, *, link=False):
    zone.run_dir.mkdir(exist_ok=True)
    path = zone.run_dir / "dnsmasq-rf.conf"
    if link:
        (zone.tmp / "elsewhere").write_text(LISTS, encoding="utf-8")
        path.symlink_to(zone.tmp / "elsewhere")
    elif text is not None:
        path.write_text(text, encoding="utf-8")


def test_checked_lists_land_in_the_state_the_resolver_restarts_and_the_mark_follows(zone):
    _lists(zone)
    zone.state.mkdir()
    (zone.state / "dnsmasq-rf.applied").write_text("прежняя", encoding="utf-8")
    before = os.stat(zone.state / "dnsmasq-rf.applied").st_ino
    r = zone.run("cmd_dns_apply")
    assert r.returncode == 0, r.stdout + r.stderr
    assert (zone.state / "dnsmasq-rf.conf").read_text(encoding="utf-8") == LISTS
    mark = zone.state / "dnsmasq-rf.applied"
    assert mark.read_text(encoding="utf-8") == LISTS and os.stat(mark).st_ino != before, "отметка — новым файлом"
    assert "systemctl restart awg-bot-guest-dns.service" in zone.calls()


@pytest.mark.parametrize("case", ["directive", "link", "too-big", "absent"])
def test_lists_that_do_not_pass_leave_the_resolver_alone_and_set_no_mark(zone, case):
    if case == "directive":
        _lists(zone, LISTS + "dhcp-script=/tmp/x\n")
    elif case == "link":
        _lists(zone, link=True)
    elif case == "too-big":
        _lists(zone)
    else:
        _lists(zone, None)
    zone.state.mkdir()
    (zone.state / "dnsmasq-rf.conf").write_text("# прежние\n", encoding="utf-8")
    body = ("DNS_LISTS_MAX=8\n" if case == "too-big" else "") + "cmd_dns_apply"
    r = zone.run(body)
    assert r.returncode != 0
    assert (zone.state / "dnsmasq-rf.conf").read_text(encoding="utf-8") == "# прежние\n"
    assert not (zone.state / "dnsmasq-rf.applied").exists()
    assert not [c for c in zone.calls() if c.startswith("systemctl restart")]
    assert r.stdout.strip() and "a.ru" not in r.stdout + r.stderr, "строки в журнал нет или в ней содержимое файла"
    assert [p.name for p in zone.state.iterdir()] == ["dnsmasq-rf.conf"], "временный файл остался"


def test_the_restart_unit_calls_the_script_with_the_zone_paths(zone):
    assert zone.run("write_units awg0").returncode == 0
    keys = zone.keys("awg-bot-guest-dns-reload.service")
    assert keys["ExecStart"] == [f"{zone.tmp}/opt/install/reserve-zone-setup.sh --dns-apply"]
    env = keys["Environment"][0].split()
    assert f"RSV_RUN={zone.run_dir}" in env and f"RSV_STATE_DIR={zone.state}" in env
    assert f"INSTALL_DIR={zone.tmp}/opt" in env


# ── хранилище перед процессом открытия ──────────────────────────────────────

def test_a_mounted_store_is_unmounted_and_mounted_anew_when_the_guest_is_stopped(zone):
    zone.mounted(True)
    r = zone.run("cmd_store_fresh")
    assert r.returncode == 0, r.stderr
    calls = zone.calls()
    um = next(i for i, c in enumerate(calls) if c.startswith("umount "))
    mo = next(i for i, c in enumerate(calls) if c.startswith("mount "))
    assert calls[um] == f"umount -l {zone.run_dir}" and um < mo, calls


def test_a_working_guest_keeps_its_store(zone):
    zone.mounted(True)
    zone.guest_state(active=True)
    r = zone.run("cmd_store_fresh")
    assert r.returncode != 0
    assert not [c for c in zone.calls() if c.startswith(("umount", "mount"))]


def test_take_refuses_while_the_guest_works_and_touches_nothing(zone):
    """Каталоги гостю раздаются последним шагом подъёма: при живом госте он подменял бы
    звенья путей между обходом и сменой владельца. Правило и слова — как у нового хранилища."""
    zone.guest_state(active=True)
    r = zone.run("cmd_take", stdin=CONF, GUEST_IF="awg0", GUEST_ADDR="10.8.1.1/24")
    fresh = zone.run("cmd_store_fresh")
    assert r.returncode != 0 and fresh.returncode != 0
    assert r.stderr.strip() == fresh.stderr.strip() and r.stderr.strip(), (r.stderr, fresh.stderr)
    assert all(c == "systemctl is-active awg-bot-guest.service" for c in zone.calls()), zone.calls()
    assert not zone.run_dir.exists() and not zone.var.exists()


def test_the_second_mount_with_a_size_does_not_wipe_what_is_laid(zone):
    zone.mounted(True)
    fake_cmd(zone.bin / "stat", 'echo tmpfs\n')
    (zone.run_dir / "data").mkdir(parents=True)
    (zone.run_dir / "data" / "bot.db").write_bytes(b"DUMMY")
    r = zone.run("store_mount", GUEST_STORE_MB="64")
    assert r.returncode == 0, r.stderr
    assert zone.calls() == [f"mount -o remount,size=64M {zone.run_dir}"], zone.calls()
    assert (zone.run_dir / "data" / "bot.db").read_bytes() == b"DUMMY"


# ── перезапуск клона оператором ─────────────────────────────────────────────

def _clone_state(zone):
    zone.state.mkdir(exist_ok=True)
    (zone.state / "state.json").write_text('{"ifaces": "awg0"}', encoding="utf-8")
    (zone.run_dir / "awg").mkdir(parents=True, exist_ok=True)


def test_restart_clone_feeds_awg_the_stripped_config_by_input_not_by_a_guest_file(zone):
    _clone_state(zone)
    (zone.run_dir / "awg" / "awg0.conf").write_text(CONF, encoding="utf-8")
    r = zone.run("cmd_restart_clone")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "awg setconf awg0 /dev/stdin" in zone.calls()
    fed = (zone.tmp / "fed").read_text(encoding="utf-8")
    assert "DUMMY-priv" in fed and "Address" not in fed and "MTU" not in fed
    assert sorted(p.name for p in (zone.run_dir / "awg").iterdir()) == ["awg0.conf"]


@pytest.mark.parametrize("case", ["link", "not-a-config"])
def test_restart_clone_does_not_feed_a_linked_or_malformed_config(zone, case):
    _clone_state(zone)
    conf = zone.run_dir / "awg" / "awg0.conf"
    if case == "link":
        (zone.tmp / "victim").write_text(CONF, encoding="utf-8")
        conf.symlink_to(zone.tmp / "victim")
    else:
        conf.write_text("root:$6$DUMMY:19000:0:99999:7:::\n", encoding="utf-8")
    r = zone.run("cmd_restart_clone")
    assert r.returncode != 0
    assert not [c for c in zone.calls() if c.startswith("awg setconf")] and not (zone.tmp / "fed").exists()


# ── по тексту: root не пишет по путям гостя ─────────────────────────────────

_CODE = [ln.strip() for ln in SRC.splitlines() if ln.strip() and not ln.strip().startswith("#")]
_GUEST = re.compile(r'"\$(RUN|VAR)[/"]')
# права каталогов хранилища — только сразу после монтирования пустого tmpfs и у самих корней
CHMOD_ALLOWED = {'mkdir -p "$RUN"; chmod 0700 "$RUN"',
                 'mkdir -p "$RUN/data" "$RUN/conf" "$RUN/awg"; chmod 0700 "$RUN/data" "$RUN/conf" "$RUN/awg"',
                 'mkdir -p "$VAR"; chmod 0700 "$VAR"'}


def test_no_redirection_copy_or_mode_change_by_root_into_the_guest_paths():
    redirects = [ln for ln in _CODE if re.search(r'>>?\s*"\$(RUN|VAR)[/"]', ln)]
    copies = [ln for ln in _CODE if re.search(r'\b(cp|mv|ln|install)\b', ln) and _GUEST.search(ln)]
    modes = [ln for ln in _CODE if re.search(r'\bchmod\b', ln) and _GUEST.search(ln) and ln not in CHMOD_ALLOWED]
    assert not redirects and not copies and not modes, (redirects, copies, modes)
    assert {ln for ln in _CODE if ln in CHMOD_ALLOWED} == CHMOD_ALLOWED, "сторож не видит права корней — он слеп"


def test_the_text_guard_sees_a_direct_write():
    assert re.search(r'>>?\s*"\$(RUN|VAR)[/"]', 'printf x > "$RUN/tg_take"')
    assert _GUEST.search('cp -f "$RUN/dnsmasq-rf.conf" "$RUN/dnsmasq-rf.applied"')

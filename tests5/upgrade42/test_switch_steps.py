"""Шаги переключения по одному: что каждый меняет, в каком порядке и от чего отказывает.

Цена ошибки: удача при неработающей 5.0.0 — возврата после неё нет; отказ без причины; дубль с ключами, оставшийся на диске.
"""
from __future__ import annotations

import socket

import pytest

from tests5.upgrade42.switchbox import ENV, U42, UNITS, Box

AWG = "/etc/amnezia"


@pytest.fixture
def box(tmp_path) -> Box:
    return Box(tmp_path)


def step(box: Box, name: str, stubs: str = "", role: str = "server") -> tuple[int, str, str]:
    """Шаг — как его зовёт служба: под set -e и с ловушкой. Код, причина отказа, вывод."""
    got, said = box.run(f'{stubs}\nU42_ROLE={role}; U42_AWG="{box.root}{AWG}"; U42_ENV="{box.root}{ENV}"\n_u42_guarded\n_u42_do word {name}\n')
    why = box.at(U42) / "why"
    return got, why.read_text().replace(str(box.root), "").strip() if why.exists() else "", said


def own(said: str, *heads: str) -> list[str]:
    """Строки вывода с этими началами — по порядку."""
    return [ln for ln in said.splitlines() if ln.startswith(heads)]


# ── первая половина ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("stop, up, code", [(0, 3, 0), (1, 3, 1), (0, 0, 1)])
def test_the_old_version_is_stopped_for_sure(box, stop, up, code):
    assert step(box, "_u42_stop", f'systemctl() {{ case "$1" in stop) return {stop} ;; is-active) return {up} ;; esac; }}')[0] == code


def test_the_second_admission_judges_by_fresh_answers(box):
    stubs = 'u42_facts() { echo "DO facts"; }; u42_program() { echo "DO $*"; U42_WHY="words"; return 1; }'
    code, why, said = step(box, "_u42_again", stubs)
    assert (code, why) == (1, "words")
    assert own(said, "DO") == ["DO facts", f"DO {ENV}/bin/python /opt/awg-bot/.u42-code inspect --facts {U42}/facts --built {ENV}"]


@pytest.mark.parametrize("role, lists", [("server", "/etc/dnsmasq.d/a.conf"), ("gateway", "")])
def test_the_copy_gets_what_this_role_has(box, role, lists):
    box.put(f"{U42}/stage/host", "LISTS=/etc/dnsmasq.d/a.conf\n")
    box.put("/etc/dnsmasq.d/awgbot-resolver.conf", "listen-address=10.8.1.1\nlisten-address=10.9.1.1\n")
    code, _, said = step(box, "_u42_twin", 'u42_prev_make() { printf "DO"; printf " <%s>" "$@"; echo; }', role)
    assert code == 0 and own(said, "DO") == [f"DO <{role}> <{AWG}> <{lists}> <{ENV}>"]
    assert (box.at(U42) / "dns").read_text() == "10.8.1.1\n10.9.1.1\n" and (box.at(U42) / "lists").read_text() == f"{lists}\n"


@pytest.mark.parametrize("armed", [False, True])
def test_a_failed_copy_is_dropped_unless_it_is_the_one_to_return_from(box, armed):
    box.put(f"{U42}/stage/host", "LISTS=/etc/dnsmasq.d/a.conf\n")
    if armed:
        box.put(f"{U42}/armed", "")
    code, why, said = step(box, "_u42_twin", 'u42_prev_make() { U42_WHY="no room"; return 1; }; u42_prev_drop() { echo DROP; return 1; }')
    assert (code, why) == (1, "no room") and ("DROP" in said) is not armed


AWG_SHOW = '''awg() {{ case "$*" in "show interfaces") {how} ;; "show awg0 peers") printf '{peers}' ;; "show awglink peers") : ;;
"show "*" public-key") echo "K-$2" ;; "show awg0 listen-port") echo {port} ;; "show awglink listen-port") echo 51900 ;; *) return 1 ;; esac; }}
U42_ROLE={role}; _u42_peers
'''


def _shown(box, how="echo awglink awg0", peers="a\\nb\\n", port=443, role="server"):
    return box.run(AWG_SHOW.format(how=how, peers=peers, port=port, role=role))


def test_the_interfaces_are_told_with_their_keys_ports_and_peers(box):
    """Пустой интерфейс — тоже строка. После отметки удачи возврата нет: сменившийся порт, ключ или пир при том же
    числе пиров — отрезанные пользователи, и перенос обязан это увидеть."""
    was = _shown(box)
    assert was == (0, "awg0 K-awg0 443 a,b,\nawglink K-awglink 51900 \n")
    assert _shown(box, peers="b\\na\\n") == was, "порядок пиров в ядре — не перемена"
    assert _shown(box, port=444) != was and _shown(box, peers="a\\nc\\n") != was
    assert _shown(box, how="return 1")[0] == 1


def test_the_port_of_a_gateway_is_not_compared(box):
    """Порт линка и аплинка шлюза выбирает ядро: после перезапуска он другой, и перенос возвращался бы зря."""
    assert _shown(box, role="gateway") == _shown(box, role="gateway", port=5)


@pytest.mark.parametrize("role, does", [("server", 2), ("gateway", 1)])
def test_the_leftovers_go_before_the_peers_are_counted(box, role, does):
    box.put(f"{U42}/stage/host", "IFACE=awg0\nIFACE=awg1\n")
    stubs = ('u42_reserve_drop() { echo "DO reserve $*"; echo > "$U42_DIR/went"; }; u42_probes_drop() { echo "DO probes $*"; }\n'
             '_u42_peers() { [[ -e "$U42_DIR/went" ]] && echo "awg0 2"; }')
    code, _, said = step(box, "_u42_leftovers", stubs, role)
    assert code == 0 and own(said, "DO") == [f"DO reserve {role} {AWG}", f"DO probes {AWG} awg0 awg1"][:does]
    assert (box.at(U42) / "peers").read_text() == "awg0 2\n"


# ── база, настройки, юниты ────────────────────────────────────────────────────

PLACE = '''
parts_users() {{ echo "DO users $*"; }}; parts_dirs() {{ echo "DO dirs $*"; }}; sync() {{ echo "DO sync"; }}
u42_program() {{ echo "DO $*"; {verify}; }}
install() {{ echo "DO install ${{*:1:6}} ${{*: -1}}"; cp "${{@: -2:1}}" "${{@: -1}}"; }}
'''
DATA = "/var/lib/awg-bot"
SERVER_GONE = ("/etc/awg-bot/env", "/etc/awg-bot/conf/app.yaml", *(f"{DATA}/{n}" for n in (
    "bot.db-wal", "bot.db-shm", "reserve/x", "quorum/x", "update-guard", "lan-feeds.json", "restore-done.json",
    "routing-tun_domains.lst", "routing-domains.lst", "routing-subnets.lst", "lan-feeds.tmp", "routing-tun_domains.tmp",
    "routing-home_domains.tmp", ".tz-adopted")))
GATEWAY_GONE = (*(f"/etc/awg-gw/{n}" for n in ("uplink.pending", "link.txn", "rekey.next", "join.json")),
                *(f"/var/lib/awg-gw/{n}" for n in ("uplink-pin.json", "quorum/x", "rollback/x")), f"{AWG}/awglink.conf.before")
KEPT = (f"{DATA}/backups/a.enc", "/etc/awg-gw/firewall.env", "/var/lib/awg-gw/own-lists", f"{AWG}/awglink.conf", "/etc/awg-bot/core/awg-state")


@pytest.mark.parametrize("role, gone", [("server", SERVER_GONE), ("gateway", SERVER_GONE + GATEWAY_GONE)])
def test_the_new_files_come_in_place_of_the_old_ones(box, role, gone):
    for path in (*SERVER_GONE, *GATEWAY_GONE, *KEPT, f"{DATA}/bot.db"):
        box.put(path, "old")
    box.put(f"{U42}/stage/owners", f"root 0600 {box.root}/etc/awg-bot/core/core.env\nagent 0600 {box.root}{DATA}/bot.db\n")
    for path in ("/etc/awg-bot/core/core.env", f"{DATA}/bot.db"):
        box.put(f"{U42}/stage/root{box.root}{path}", "new")
    code, _, said = step(box, "_u42_files_in", PLACE.format(verify=":"), role)
    assert code == 0 and not [p for p in gone if box.at(p).exists()]
    stays = set(KEPT) | (set(GATEWAY_GONE) - set(gone))
    assert not [p for p in stays if not box.at(p).exists() or box.at(p).read_text() != "old"]
    assert box.at(f"{DATA}/bot.db").read_text() == box.at("/etc/awg-bot/core/core.env").read_text() == "new"
    assert own(said, "DO") == [
        f"DO users {role}", f"DO dirs {role}",
        "DO install -o root -g root -m 0600 /etc/awg-bot/core/core.env",
        f"DO install -o awg-agent -g awg-agent -m 0600 {DATA}/bot.db", "DO sync",
        f"DO /opt/awg-bot/venv/bin/python /opt/awg-bot verify --out {U42}/stage --placed"]


def test_a_file_that_did_not_come_is_a_refusal(box):
    box.put(f"{U42}/stage/owners", f"agent 0600 {box.root}{DATA}/bot.db\n")
    code, why, said = step(box, "_u42_files_in", PLACE.format(verify=":"))
    assert code == 1 and f"{DATA}/bot.db" in why and "verify" not in said


def test_a_base_that_differs_on_its_place_is_a_refusal(box):
    box.put(f"{U42}/stage/owners", "")
    assert step(box, "_u42_files_in", PLACE.format(verify='U42_WHY="differs"; return 1'))[:2] == (1, "differs")


UNITS_IN = '''
install_unit() {{ echo "DO units ${{GUARD_NFT_OFF:-0}} $([[ -e "$UNIT_PATH" ]] && echo bot)"; }}
sbin_copies() {{ printf '%s\\n' a.sh b.sh; }}; sbin_copy_sync() {{ echo "DO copy $1"; [[ "$1" != b.sh ]] || return {rc}; }}
link_unit_refresh() {{ echo "DO link"; }}; release_first_keep() {{ echo "DO keep $1"; }}
'''


@pytest.mark.parametrize("role, first, off", [("server", "DO units 1 bot", False), ("gateway", "DO units 0 ", True)])
def test_the_gateway_has_no_bot_of_its_own_any_more(box, role, first, off):
    box.put(f"{UNITS}/awg-bot.service", "x")
    code, _, said = step(box, "_u42_units_in", UNITS_IN.format(rc=3), role)
    assert code == 0 and own(said, "DO") == [first, "DO copy a.sh", "DO copy b.sh", "DO link", f"DO keep {U42}/release.tgz"]
    assert ("systemctl disable awg-bot.service" in box.calls()) is off


@pytest.mark.parametrize("rc, code", [(0, 0), (1, 1), (2, 0), (3, 0)])
def test_only_a_copy_that_did_not_come_is_a_refusal(box, rc, code):
    got, why, _ = step(box, "_u42_units_in", UNITS_IN.format(rc=rc))
    assert got == code and ("b.sh" in why) is bool(code)


# ── служба хоста и агент ──────────────────────────────────────────────────────

READY = '''
AGENT_SOCK="{sock}"; tree_version() {{ echo 5.0.0; }}
nft() {{ [[ " {tables} " == *" $4 "* ]]; }}
cli_tool() {{ [[ "$*" == "status --tree 5.0.0" ]] || exit 9; return {rc}; }}
U42_ROLE={role}
_u42_ready
'''
BOTH = "awg_bot_guard awg_bot_drop"
SHUT = "BLOCKED=10.8.1.9\n"


@pytest.fixture
def sock(tmp_path_factory, monkeypatch):
    """Настоящий сокет; привязка — по имени: полный путь временного каталога длиннее, чем сокету можно."""
    at = tmp_path_factory.mktemp("sock")
    monkeypatch.chdir(at)
    with socket.socket(socket.AF_UNIX) as one:
        one.bind("agent")
        yield at / "agent"


@pytest.mark.parametrize("role, tables, there, rc, unit, env, shut, code", [
    ("server", BOTH, True, 0, False, "", SHUT, 0), ("server", BOTH, True, 1, False, "", SHUT, 1), ("server", BOTH, True, 3, False, "", SHUT, 1),
    ("server", BOTH, True, 137, False, "", SHUT, 1),
    ("server", BOTH, False, 0, False, "", SHUT, 1), ("server", "awg_bot_guard", True, 0, False, "", SHUT, 1),
    ("server", "awg_bot_guard", True, 0, False, "", "", 0), ("server", "awg_bot_drop", True, 0, False, "", "", 1),
    ("server", BOTH, True, 0, True, "", "", 1), ("server", BOTH, True, 0, True, "AWG_IF=awg0\n", "", 0),
    ("gateway", "awg_gw_guard", True, 0, False, "", "", 0), ("gateway", BOTH, True, 0, False, "", "", 1)])
def test_ready_is_the_tables_the_values_and_an_agent_that_answers(box, sock, role, tables, there, rc, unit, env, shut, code):
    """Таблицы блокировок нет, пока некого закрывать: ждать её тогда — отказать в переносе исправному серверу. Упавшая или
    убитая команда — не ответ агента."""
    box.put(f"{U42}/stage/host", shut)
    if unit:
        box.put(f"{UNITS}/awg-bot-routing.service", "x")
    box.put("/etc/awg-bot/core/routing.env", env)
    assert bool(box.run(READY.format(sock=sock if there else f"{sock}.no", tables=tables, rc=rc, role=role))[0]) is bool(code)


@pytest.mark.parametrize("start, after, code, asked", [(0, 3, 0, 3), (0, 99, 1, 5), (1, 1, 1, 0)])
def test_the_parts_are_waited_for_up_to_the_limit(box, start, after, code, asked):
    stubs = (f'U42_UP_S=4; systemctl() {{ echo "DO $*"; return {start}; }}; i=0\n'
             f'_u42_ready() {{ i=$((i + 1)); echo ASKED; (( i >= {after} )); }}')
    got, why, said = step(box, "_u42_up", stubs)
    assert got == code and bool(why) is bool(code) and said.count("ASKED") == asked
    assert own(said, "DO") == ["DO start awg-core.service awg-agent.service"]


CHECK = '''
systemctl() {{ case "$1" in is-active) [[ "$3" != "{down}" ]] ;; show) if [[ "$5" == "{again}" ]]; then echo 1; else echo 0; fi ;; esac; }}
_u42_peers() {{ printf '{peers}'; {how}; }}
u42_dns_check() {{ echo DNS; {dns}; }}
'''
GOOD = {"down": "", "again": "", "peers": "awg0 2\\nawglink 1\\n", "how": ":", "dns": ":"}


@pytest.mark.parametrize("bad, why", [
    ({}, None), ({"down": "awg-core.service"}, "awg-core"), ({"down": "awg-agent.service"}, "awg-agent"),
    ({"again": "awg-core.service"}, "awg-core"), ({"again": "awg-agent.service"}, "awg-agent"),
    ({"peers": "awg0 1\\n"}, "AWG"), ({"how": "return 1"}, "AWG"), ({"dns": 'U42_WHY="deaf"; return 1'}, "deaf")])
def test_success_needs_every_part_of_it(box, bad, why):
    box.put(f"{U42}/peers", "awg0 2\nawglink 1\n")
    code, told, _ = step(box, "_u42_check", CHECK.format(**GOOD | bad))
    assert code == (why is not None) and (why or "") in told


def test_the_gateway_has_no_resolver_of_users_to_ask(box):
    box.put(f"{U42}/peers", "awg0 2\nawglink 1\n")
    code, _, said = step(box, "_u42_check", CHECK.format(**GOOD), "gateway")
    assert code == 0 and "DNS" not in said


# ── удача ─────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("broken", [1, 2])
def test_no_mark_of_success_without_the_disk(box, broken):
    """Отметка, не дошедшая до диска, после сбоя питания разошлась бы с тем, что уже сделано."""
    box.put(f"{U42}/stage/report.txt", "REPORT\n")
    assert step(box, "_u42_commit", f"i=0; sync() {{ i=$((i + 1)); (( i != {broken} )); }}")[0] == 1
    assert not (box.at(U42) / "COMMIT").exists()


AFTER = '''
nft() {{ [[ "$1" != list ]] || return 0; echo "DO nft $*"; return {rc}; }}
for f in systemctl u42_rfp_drop u42_prev_drop venv_prune; do eval "$f() {{ echo \\"DO $f \\$*\\"; return {rc}; }}"; done
'''
SCRAP = ("facts/units", "stage/root/bot.env", "err", "env", "counts", "dns", "lists", "peers", "notes", "release.tgz", "release.tgz.sig")


@pytest.mark.parametrize("role, rc", [("server", 0), ("server", 1), ("gateway", 0), ("gateway", 1)])
def test_after_success_nothing_stops_the_rest(box, role, rc):
    for name in (*SCRAP, "report.txt", "COMMIT"):
        box.put(f"{U42}/{name}", "x")
    for name in ("awg-bot-4.2-20261220-035623.tgz.enc", "awg-bot-4.2-20261220-040125.tgz.enc", "dpkg.status.0"):
        box.put(f"/var/backups/{name}", "x")
    box.at("/var/lib/awg-bot/backups").mkdir(parents=True)
    code, why, said = step(box, "_u42_after", AFTER.format(rc=rc), role)
    assert box.at("/var/lib/awg-bot/backups").exists() is (role == "server")
    server = ["DO systemctl enable --now awg-bot.service", "DO u42_rfp_drop "] if role == "server" else []
    assert (code, why) == (0, "") and own(said, "DO") == ["DO nft delete table inet awg_u42", *server, "DO venv_prune ", "DO u42_prev_drop "]
    assert sorted(p.name for p in box.at(U42).iterdir()) == ["COMMIT", "report.txt"]
    assert [p.name for p in box.at("/var/backups").iterdir()] == ["dpkg.status.0"]
    assert len(own(said, "WARN")) == (0 if not rc else 2 + len(server))


def test_a_channel_that_is_open_already_is_not_a_warning(box):
    """Таблицу убрала перезагрузка или прошлый заход."""
    said = step(box, "_u42_after", AFTER.format(rc=0) + 'nft() { return 1; }\n')[2]
    assert not own(said, "WARN")


@pytest.mark.parametrize("torn", ["nft", "systemctl", "u42_rfp_drop", "venv_prune", "rm-armed"])
def test_a_torn_cleaning_is_known_and_done_again_to_the_end(box, torn):
    """Где бы её ни оборвали, на диске остаётся знак, а повтор убирает всё, в чём ключи."""
    secrets = ("prev/files.tar", "stage/root/bot.env", "facts/units")
    for name in (*secrets, "armed", "report.txt", "COMMIT", "back.sh"):
        box.put(f"{U42}/{name}", "x")
    copy = box.put("/var/backups/awg-bot-4.2-20261220-035623.tgz.enc", "x")
    calm = "nft() { :; }; systemctl() { :; }; u42_rfp_drop() { :; }; venv_prune() { :; }\n"
    tear = (f'{torn}() {{ exit 7; }}\n' if torn != "rm-armed"
            else 'rm() { command rm "$@"; [[ "$*" != *"/armed" ]] || exit 7; }\n')
    assert box.run(f"{calm}{tear}u42_after server\n")[0] == 7
    code, said = box.run(f"{calm}u42_after server\n")
    assert code == 0 and "оборвалась" in said and not own(said, "WARN")
    assert sorted(p.name for p in box.at(U42).iterdir()) == ["COMMIT", "report.txt"] and not copy.exists()


@pytest.mark.parametrize("marks", [("COMMIT",), ("armed", "prev/x"), ()])
def test_nothing_is_cleaned_without_success_or_twice(box, marks):
    for name in (*marks, "stage/mine"):
        box.put(f"{U42}/{name}", "x")
    code, said = box.run("u42_after server\n")
    assert (code, said) == (0, "") and (box.at(U42) / "stage/mine").exists() and not box.calls()

"""Зонды кворума резерва у службы хоста (`awgbot/core/zone/quo`): пространство
`awg-quo`, интерфейсы зондов `awgq<линия><цель>`, таблица `inet awg_quo`; подъём,
снятие, стирание, состояние.

Хост — подставной (`FakeHost`) с программами голосующего (`tests/quokit.py`:
интерфейсы множеством имён, файл пространства в `/run/netns`, `ip netns exec`
исполняет программу сам — текст таблицы виден в журнале).

Цена ошибки: в таблице `awg_quo` выход не только на ответчика или маршрут по
умолчанию в пространстве — зонд голосующего становится выходом в интернет и в
подсеть пользователей мимо файервола; конфиг с хуками (`PostUp`), вторым пиром
или `AllowedIPs` шире /32 — root шлюза выполняет чужую команду или зонд
маршрутизирует больше, чем ответчика; интерфейс не с префиксом `awgq` — прежний
поиск аплинка и стирание его не узнают; состояние не в виде «ключ=значение» —
агент не видит рукопожатий зондов.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from awgbot.core.zone.quo import conf as qconf
from awgbot.core.zone.quo.probe import Probes, tmp_name
from tests.corekit import FakeHost
from tests.quokit import DIR, NSP, QuoWorld, seeded
from tests.shcases._common import key

pytestmark = pytest.mark.unit

PRIV, PUB, PSK = key("qpriva"), key("qpuba"), key("qpska")
NOW = 1800000000
S = 60.0


def probe_conf(*, addr: str = "169.254.88.5/32", resp: str = "169.254.88.1/32", extra_if: str = "",
               extra_peer: str = "", peers: int = 1, endpoint: bool = True) -> str:
    """Конфиг зонда, как его собирает сервер (reserve_probe_conf)."""
    head = f"[Interface]\nAddress = {addr}\nPrivateKey = {PRIV}\nJc = 5\nH1 = 100-200\n{extra_if}"
    peer = (f"\n[Peer]\nPublicKey = {PUB}\nPresharedKey = {PSK}\nAllowedIPs = {resp}\n"
            + ("Endpoint = 203.0.113.10:43125\n" if endpoint else "") + extra_peer)
    return head + peer * peers


class _Voter:
    """Хост голосующего: подставной хост, его программы и зонды службы хоста."""

    def __init__(self, **kw):
        self.host = FakeHost()
        self.world = QuoWorld(self.host, **kw)
        self.wall = NOW
        self.probes = Probes(self.host, "awg-quo", wall=lambda: self.wall)

    def up(self, name="awgqah", text=None, port=8789):
        return self.probes.up(DIR, port, name, text or probe_conf(), S)

    def down(self, name, port=8789):
        return self.probes.down(DIR, port, name, S)

    def calls(self):
        return self.world.cmds()

    def confs(self):
        return sorted(p for p in self.host.files if p.startswith(DIR + "/") and p.endswith(".conf"))


@pytest.fixture()
def v():
    return _Voter()


def _chain(text: str, name: str) -> list[str]:
    body = text.split(f"chain {name} {{", 1)[1].split("\n    }", 1)[0]
    return [ln.strip() for ln in body.splitlines() if ln.strip()]


# ── проверка конфига ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("text", [probe_conf(), probe_conf(extra_if="MTU = 1380\n"),
                                  probe_conf(resp="169.254.88.1/32 # ответчик")], ids=["норма", "MTU", "комментарий"])
def test_a_proper_probe_conf_passes_the_check(text):
    assert qconf.checked(text), "годный конфиг зонда отвергнут — голос не поднимется"


BAD_CONFS = [
    (probe_conf(extra_if="PostUp = /bin/sh -c id\n"), "хук PostUp"),
    (probe_conf(extra_if="PreUp = id\n"), "хук PreUp"),
    (probe_conf(extra_if="Table = 51\n"), "Table"),
    (probe_conf(extra_if="DNS = 1.1.1.1\n"), "DNS"),
    (probe_conf(extra_if="SaveConfig = true\n"), "SaveConfig"),
    (probe_conf(peers=2), "второй пир"),
    (probe_conf(peers=0), "нет пира"),
    (probe_conf(resp="169.254.88.1/32, 10.8.1.0/24"), "AllowedIPs двумя значениями"),
    (probe_conf(resp="169.254.88.0/26"), "AllowedIPs шире /32"),
    (probe_conf(resp="0.0.0.0/0"), "маршрут по умолчанию"),
    (probe_conf(addr="169.254.88.5/26"), "адрес зонда не /32"),
    (probe_conf(endpoint=False), "нет Endpoint"),
    (probe_conf().replace(f"PrivateKey = {PRIV}\n", ""), "нет закрытого ключа"),
    # второй рубеж: awg-quick и awg setconf срезают ведущие пробелы
    (probe_conf(extra_if=" PostUp = /bin/sh -c id\n"), "хук PostUp с отступом"),
    (probe_conf() + "  [Peer]\nPublicKey = DUMMY-SECOND=\nAllowedIPs = 0.0.0.0/0\n", "второй пир с отступом"),
    (probe_conf() + "\tAllowedIPs = 0.0.0.0/0\n", "вторая строка AllowedIPs с отступом"),
]


@pytest.mark.parametrize("text, why", BAD_CONFS, ids=[w for _, w in BAD_CONFS])
def test_a_probe_conf_with_anything_extra_is_refused(text, why):
    assert not qconf.checked(text), f"конфиг зонда принят: {why}"


def test_an_empty_conf_is_refused():
    assert not qconf.checked("")


@pytest.mark.parametrize("line, want", [("AllowedIPs = 169.254.88.1/32 # ответчик", "169.254.88.1/32"),
                                        ("  AllowedIPs=169.254.88.1/32", "169.254.88.1/32"),
                                        ("AllowedIPs = 169.254.88.1/32  ", "169.254.88.1/32  "),
                                        ("allowedips = 169.254.88.1/32", "")],
                         ids=["comment", "indent", "trailing-space", "other-case"])
def test_a_key_value_is_read_as_the_line_tools_read_it(line, want):
    """Значение — до комментария; хвостовые пробелы без комментария остаются (и
    такой адрес — не /32), ключ — с точным регистром."""
    assert qconf.value(f"[Peer]\n{line}\n", "AllowedIPs") == want


def test_setconf_text_drops_the_awg_quick_extensions_only():
    text = probe_conf(extra_if="MTU = 1380\nDNS = 1.1.1.1\nTable = off\n")
    got = qconf.for_setconf(text)
    assert "Address" not in got and "MTU" not in got and "DNS" not in got and "Table" not in got, got
    assert f"PrivateKey = {PRIV}\n" in got and "AllowedIPs = 169.254.88.1/32\n" in got and got.endswith("\n")


# ── подъём ───────────────────────────────────────────────────────────────────

def test_up_creates_the_interface_at_the_host_then_moves_it_into_the_namespace(v):
    """Интерфейс создаётся у хоста (сокет остаётся у хоста) и только потом
    переносится в awg-quo; адрес, маршрут до ответчика и подъём — уже там."""
    got = v.up()
    assert got.code == 0 and "up: ok" in got.out, got
    calls = v.calls()
    add = next(i for i, c in enumerate(calls) if c.startswith("ip link add ") and "type amneziawg" in c)
    setconf = next(i for i, c in enumerate(calls) if c.startswith("awg setconf "))
    move = next(i for i, c in enumerate(calls) if c.startswith("ip link set ") and c.endswith(" netns awg-quo"))
    assert add < setconf < move, f"порядок создание → ключи → перенос нарушен: {calls}"
    assert not calls[add - 1].startswith("ip netns exec") and not calls[setconf - 1].startswith("ip netns exec"), \
        "интерфейс зонда создан сразу в пространстве — сокет не у хоста"
    in_ns = calls[move + 1:]
    assert "ip netns exec awg-quo ip addr replace 169.254.88.5/32 dev awgqah" in in_ns, in_ns
    assert "ip netns exec awg-quo ip route replace 169.254.88.1/32 dev awgqah" in in_ns, in_ns
    assert "ip netns exec awg-quo ip link set awgqah up" in in_ns, in_ns
    assert v.world.links() == ["awgqah"]


def test_up_never_adds_a_default_route_in_the_namespace(v):
    """Выхода в интернет у зонда нет по построению: маршрут только /32 до ответчика."""
    assert v.up().code == 0
    routes = [c for c in v.calls() if " route " in c]
    assert routes and all("169.254.88.1/32" in c or " flush " in c for c in routes), f"маршрут шире ответчика: {routes}"
    assert not any(" default" in c or "0.0.0.0/0" in c for c in v.calls()), "маршрут по умолчанию у зонда"


def test_setconf_gets_the_conf_without_awg_quick_extensions(v):
    """awg setconf не знает Address/MTU — с ними интерфейс не поднялся бы."""
    assert v.up(text=probe_conf(extra_if="MTU = 1380\n")).code == 0
    texts = ["\n".join(t) for c in v.world.calls if "files" in c for t in c["files"].values()]
    assert texts, "awg setconf не звался"
    for t in texts:
        assert "Address" not in t and "MTU" not in t, f"расширения awg-quick ушли в setconf:\n{t}"
        assert f"PrivateKey = {PRIV}" in t and "AllowedIPs = 169.254.88.1/32" in t


def test_up_stores_the_conf_0600_under_the_interface_name(v):
    assert v.up().code == 0
    dst = v.host.files[f"{DIR}/awgqah.conf"]
    assert dst.data.decode() == probe_conf(), "в каталог зондов лёг не тот конфиг"
    assert dst.mode == 0o600, "конфиг зонда с закрытым ключом не 0600"
    assert v.host.dir_modes[DIR] == 0o700
    assert not [p for p in v.host.files if p.endswith(".setconf")], "временный файл setconf с ключом остался"


def test_up_makes_an_existing_directory_0700_again():
    """Каталог конфигов с ключами, который уже был с другими правами, — снова 0700."""
    vv = _Voter()
    seeded(vv.host, {f"{DIR}/old.txt": "x"})
    assert vv.host.dir_modes[DIR] == 0o755
    assert vv.up().code == 0
    assert vv.host.dir_modes[DIR] == 0o700


def test_the_port_file_keeps_its_mode_when_rewritten():
    vv = _Voter()
    seeded(vv.host, {f"{DIR}/awgqah.port": ("8789\n", 0o640)})
    assert vv.up(port=9911).code == 0
    f = vv.host.files[f"{DIR}/awgqah.port"]
    assert (f.data, f.mode) == (b"9911\n", 0o640)


def test_the_same_conf_again_is_up_same_and_touches_no_interface(v):
    assert v.up().code == 0
    before = len([c for c in v.calls() if c.startswith("ip link add")])
    got = v.up()
    assert got.code == 0 and "up: same" in got.out, got
    assert len([c for c in v.calls() if c.startswith("ip link add")]) == before, "повтор того же конфига пересоздал зонд"


def test_another_conf_on_a_standing_interface_goes_by_syncconf(v):
    """Сессия не рвётся: тот же интерфейс, новые ключи — syncconf, а не пересоздание."""
    assert v.up().code == 0
    got = v.up(text=probe_conf(addr="169.254.88.6/32"))
    assert got.code == 0 and "up: ok" in got.out
    tail = v.calls()[-20:]
    assert any(c.startswith("ip netns exec awg-quo awg syncconf awgqah") for c in tail), tail
    assert len([c for c in v.calls() if c.startswith("ip link add")]) == 1, "зонд пересоздан вместо syncconf"


def test_a_failed_syncconf_recreates_the_interface():
    from tests.shkit import rule
    vv = _Voter(rules=(rule("awg syncconf *", rc=1),))
    assert vv.up().code == 0
    got = vv.up(text=probe_conf(addr="169.254.88.6/32"))
    assert got.code == 0, got
    assert len([c for c in vv.calls() if c.startswith("ip link add")]) == 2, "после отказа syncconf зонд не пересоздан"
    assert vv.world.links() == ["awgqah"]


def test_a_failed_interface_creation_leaves_no_conf_behind():
    from tests.shkit import rule
    vv = _Voter(rules=(rule("ip link add *", rc=2),))
    got = vv.up()
    assert got.code != 0, "подъём при неподнятом интерфейсе вернул успех"
    assert f"{DIR}/awgqah.conf" not in vv.host.files, "конфиг неподнятого зонда остался — состояние врёт"


def test_a_route_that_did_not_stand_is_a_failed_up_without_the_conf():
    """Итог подъёма — маршрут до ответчика: без него проба уходит мимо зонда."""
    from tests.shkit import rule
    vv = _Voter(rules=(rule("ip route replace *", rc=2),))
    got = vv.up()
    assert got.code == 1 and "awgqah" in got.err, got
    assert f"{DIR}/awgqah.conf" not in vv.host.files


@pytest.mark.parametrize("name", ["awg0", "awgrsv", "eth0", "wg-quo"])
def test_up_refuses_an_interface_name_without_the_awgq_prefix(v, name):
    got = v.up(name=name)
    assert got.code != 0 and "awgq" in got.err, got
    assert v.world.links() == [], "интерфейс с чужим именем создан"
    assert not v.confs(), "конфиг под чужим именем лёг в каталог зондов"
    assert v.host.events == [], "хост тронут до проверки имени"


def test_up_cuts_the_interface_name_to_safe_characters(v):
    got = v.up(name="awgqah; rm -rf /")
    assert got.code == 0, got
    assert v.world.links() == ["awgqahrmrf"], v.world.links()


def test_up_refuses_a_bad_conf_before_touching_the_host(v):
    got = v.up(text=probe_conf(peers=2))
    assert got.code != 0
    assert v.host.events == [], "хост тронут до проверки конфига"


def test_without_awg_tools_up_refuses_and_touches_nothing():
    vv = _Voter(awg=False)
    got = vv.up()
    assert got.code == 1 and "awg" in got.err and vv.host.events == [], got


def test_each_new_interface_gets_its_own_temporary_name():
    """Подъёмы зондов разных линий идут разом: временное имя у хоста — своё у каждого,
    с префиксом зондов и не длиннее имени интерфейса."""
    names = {tmp_name() for _ in range(200)}
    assert len(names) == 200
    assert all(n.startswith("awgq") and len(n) <= 15 and qconf.iface_name(n) == n for n in names)


# ── таблица awg_quo ──────────────────────────────────────────────────────────

def test_the_table_lets_in_only_replies_and_out_only_udp_to_the_responders(v):
    assert v.up().code == 0
    assert v.up(name="awgqar", text=probe_conf(resp="169.254.88.2/32")).code == 0
    table = v.world.tables()[-1]
    assert "table inet awg_quo {" in table
    assert "elements = { 169.254.88.1/32, 169.254.88.2/32 }" in table, "набор ответчиков — не из стоящих конфигов"
    inp = _chain(table, "input")
    assert inp[0] == "type filter hook input priority filter; policy drop;", inp
    assert "ct state established,related accept" in inp
    assert not any("dport" in ln or "saddr" in ln for ln in inp), f"во вход пространства пускается что-то кроме ответов: {inp}"
    out = _chain(table, "output")
    assert out[0] == "type filter hook output priority filter; policy drop;", out
    accepts = [ln for ln in out if ln.endswith("accept")]
    assert accepts == ['oifname "lo" accept', "ct state established,related accept",
                       "ip daddr @resp4 udp dport { 8789 } accept"], f"выход зонда шире ответчика: {out}"
    fwd = _chain(table, "forward")
    assert fwd == ["type filter hook forward priority filter; policy drop;"], f"пересылка в пространстве зондов: {fwd}"


def test_the_responder_port_follows_the_call(v):
    assert v.up(port=9911).code == 0
    assert "ip daddr @resp4 udp dport { 9911 } accept" in _chain(v.world.tables()[-1], "output")


def test_after_the_last_probe_goes_down_the_responder_set_is_empty(v):
    assert v.up().code == 0
    got = v.down("awgqah")
    assert got.code == 0 and "down: ok" in got.out
    table = v.world.tables()[-1]
    assert "169.254.88.1" not in table, "ответчик снятого зонда остался в разрешённом выходе"
    assert "ip daddr @resp4 udp dport { 8789 } accept" in table
    assert v.world.links() == [] and f"{DIR}/awgqah.conf" not in v.host.files


def test_a_table_nft_refused_fails_the_up_with_the_namespace_named():
    from tests.shkit import rule
    vv = _Voter(rules=(rule("nft -f -", rc=1, err="Error: syntax\n"),))
    got = vv.up()
    assert got.code == 1 and got.err.endswith("awg-quo\n") and "Error: syntax" in got.err, got


# ── снятие, стирание, состояние ──────────────────────────────────────────────

def test_wipe_takes_every_probe_its_conf_and_the_namespace(v):
    assert v.up().code == 0
    assert v.up(name="awgqar", text=probe_conf(resp="169.254.88.2/32")).code == 0
    got = v.probes.wipe(DIR, S)
    assert got.code == 0 and "wipe: ok" in got.out, got
    assert v.world.links() == [], "после стирания зонды остались"
    assert NSP not in v.host.files, "после стирания пространство осталось"
    assert DIR not in v.host.dirs and not [p for p in v.host.files if p.startswith(DIR + "/")], \
        "после стирания каталог конфигов с ключами остался"


def test_wipe_leaves_the_directory_with_foreign_files_in_it(v):
    seeded(v.host, {f"{DIR}/notes.txt": "x"})
    assert v.up().code == 0
    assert v.probes.wipe(DIR, S).code == 0
    assert DIR in v.host.dirs and f"{DIR}/notes.txt" in v.host.files and f"{DIR}/awgqah.conf" not in v.host.files


def test_wipe_twice_is_fine(v):
    assert v.probes.wipe(DIR, S).code == 0
    assert v.probes.wipe(DIR, S).code == 0


def test_status_without_the_namespace_says_absent(v):
    got = v.probes.status(DIR, S)
    assert got.code == 0
    assert got.out.splitlines() == ["ns=absent", "ifaces="]


def test_status_prints_handshake_age_and_conf_presence_per_probe():
    from tests.shkit import rule
    vv = _Voter(rules=(rule("awg show awgqah latest-handshakes", out=f"{PUB}\t{NOW - 30}\n"),
                       rule("awg show awgqar latest-handshakes", out=f"{PUB}\t0\n")))
    assert vv.up().code == 0
    assert vv.up(name="awgqar", text=probe_conf(resp="169.254.88.2/32")).code == 0
    lines = vv.probes.status(DIR, S).out.splitlines()
    assert lines[0] == "ns=present" and lines[1] == "ifaces=awgqah awgqar", lines
    kv = dict(ln.split("=", 1) for ln in lines)
    assert kv["hs_awgqar"] == "never", "рукопожатия не было, а возраст выдуман"
    assert kv["hs_awgqah"] == "30", kv
    assert kv["conf_awgqah"] == "present" and kv["conf_awgqar"] == "present"


def test_down_without_a_name_refuses(v):
    got = v.down("-.-")
    assert got.code == 1 and v.host.events == [], got


def test_uninstall_takes_the_probe_namespace_away():
    """Снятие бота не оставляет пространства зондов и их конфигов на шлюзе."""
    src = (Path(__file__).resolve().parents[2] / "awg-bot.sh").read_text(encoding="utf-8")
    body = src.split("cmd_post_uninstall() {", 1)[1].split("\n}\n", 1)[0]
    assert "ip netns del awg-quo" in body and "rm -rf /var/lib/awg-gw/quorum" in body


# ── шаги операции: срок, отказ запуска ───────────────────────────────────────

def test_a_program_missing_on_the_host_is_code_127_and_the_operation_decides():
    """Программы нет — как у оболочки: код 127 и строка «не найдено»; модуль ядра
    не подгрузился — не отказ подъёма."""
    from awgbot.proto.errors import ApiError
    vv = _Voter()
    vv.host.on(("modprobe",), ApiError("unavailable", {"cmd": "modprobe"}))
    got = vv.up()
    assert got.code == 0 and "modprobe" not in got.err, got


def test_one_deadline_for_the_whole_operation():
    """Срок — один на операцию: каждая следующая программа получает остаток, вышел —
    операция обрывается (`Late`), как прежде скрипт, снятый по сроку."""
    from awgbot.core.zone.quo.steps import Late
    t = [0.0]
    vv = _Voter()
    probes = Probes(vv.host, "awg-quo", clock=lambda: t[0])

    def slow(argv, stdin):
        t[0] += 7.0
        from awgbot.core.os.host import Done
        return Done(0, "", "")
    vv.host.on(("ip", "netns", "exec"), slow)
    with pytest.raises(Late):
        probes.up(DIR, 8789, "awgqah", probe_conf(), 20.0)
    timeouts = [e.timeout for e in vv.host.events if e.kind == "run"]
    assert timeouts == sorted(timeouts, reverse=True) and timeouts[0] == 20.0 and all(x > 0 for x in timeouts), timeouts


# ── хост: программа, которую запускает `ip netns exec`, — из перечня ─────────

@pytest.mark.parametrize("argv", [
    ("ip", "netns", "exec", "awg-quo", "sh", "-c", "id"),
    ("ip", "netns", "exec", "awg-quo", "/bin/sh"),
    ("ip", "netns", "exec", "awg-quo", "ip", "netns", "exec", "awg-guest", "bash"),
    ("ip", "netn", "e", "awg-quo", "curl", "x"),
    ("ip", "-n", "awg-guest", "netns", "exec", "awg-quo", "python3"),
    ("ip", "-all", "netns", "exec", "busybox"),
    ("ip", "--batch", "/tmp/cmds"),
    ("ip", "-b", "-"),
    ("ip", "netns", "exec", "awg-quo"),
], ids=["shell", "path", "nested", "abbreviated", "after-option", "all", "batch-long", "batch", "no-program"])
def test_a_program_off_the_list_inside_a_namespace_is_refused_before_any_launch(argv):
    """`ip` из перечня запускает программу сама: внутренняя программа сверяется с тем
    же перечнем (и путём не называется), пакетный режим — отказ: что запустится, не
    сверить. Отказ — до хоста, у настоящего и у подставного одинаково."""
    from awgbot.core.os.host import LinuxHost
    fake = FakeHost()
    for host in (fake, LinuxHost()):
        with pytest.raises(ValueError):
            host.run(list(argv), timeout=5)
    assert fake.events == []


@pytest.mark.parametrize("argv", [
    ("ip", "netns", "exec", "awg-quo", "nft", "-f", "-"),
    ("ip", "netns", "exec", "awg-quo", "sysctl", "-qw", "net.ipv4.ip_forward=0"),
    ("ip", "netns", "exec", "awg-quo", "ip", "-o", "link", "show"),
    ("ip", "netns", "exec", "awgquotst-z", "ping", "-c1", "-W3", "10.255.88.1"),
    ("ip", "-n", "awg-guest", "link", "del", "awglink"),
    ("ip", "-j", "-4", "addr", "show"),
    ("ip", "-br", "link"),
    ("ip", "netns", "add", "awg-quo"),
    ("ip", "--version"),
], ids=["nft", "sysctl", "ip", "ping", "dash-n", "json", "brief", "netns-add", "version"])
def test_listed_programs_inside_a_namespace_and_plain_ip_pass(argv):
    host = FakeHost()
    host.run(list(argv), timeout=5)
    assert host.commands() == [argv]


def test_modprobe_and_sysctl_are_on_the_list_for_the_probes():
    from awgbot.core.os.programs import PROGRAMS
    assert {"modprobe", "sysctl"} <= PROGRAMS


# ── хост: права каталога и снятие пустого каталога ───────────────────────────

def test_the_real_host_sets_a_mode_and_removes_only_an_empty_directory(tmp_path):
    import os
    import stat
    from awgbot.core.os.host import LinuxHost
    host = LinuxHost()
    d = tmp_path / "quorum"
    d.mkdir(mode=0o755)
    host.chmod(str(d), 0o700)
    assert stat.S_IMODE(os.stat(d).st_mode) == 0o700
    (d / "x.conf").write_text("x")
    with pytest.raises(OSError):
        host.rmdir(str(d))
    (d / "x.conf").unlink()
    assert host.rmdir(str(d)) is True and not d.exists()
    assert host.rmdir(str(d)) is False
    with pytest.raises(FileNotFoundError):
        host.chmod(str(d), 0o700)


def test_the_fake_host_tracks_directory_modes_like_the_real_one():
    from tests.corekit import File
    host = FakeHost()
    host.mkdir("/var/lib/x", mode=0o755)
    host.mkdir("/var/lib/x", mode=0o700)
    assert host.dir_modes["/var/lib/x"] == 0o755, "повторный mkdir сменил права уже стоящего каталога"
    host.chmod("/var/lib/x", 0o700)
    assert host.dir_modes["/var/lib/x"] == 0o700
    host.files["/var/lib/x/a"] = File(b"", 0o600)
    with pytest.raises(OSError):
        host.rmdir("/var/lib/x")
    del host.files["/var/lib/x/a"]
    assert host.rmdir("/var/lib/x") is True and "/var/lib/x" not in host.dirs
    assert host.rmdir("/var/lib/x") is False
    assert [e.kind for e in host.events] == ["mkdir", "mkdir", "chmod", "rmdir", "rmdir", "rmdir"]

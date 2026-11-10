"""Модуль core/fw: блокировки устройств — набор адресов в своей таблице nftables.

Цена ошибки: заблокированное устройство, которое ходит в сеть (адрес не попал
в набор, набор пуст после перезапуска, такт не вернул снесённую таблицу), и
разблокированное, которое не ходит (прежнее правило iptables осталось в
ядре). Текст для `nft -f -` собирается из адресов: адрес, не прошедший
проверку, — чужая команда файервола от root. Уборка прежних правил, которая
снимает больше своего, — снятые чужие правила файервола хоста; уборка раньше
набора — окно, когда не заблокирован никто.
"""
import json
import logging

import pytest

from awgbot.common import timeouts
from awgbot.core.desired import Desired
from awgbot.core.fw import api as fw_api
from awgbot.core.fw import drop as drop_mod
from awgbot.core.fw.drop import Drop
from awgbot.core.fw.model import DropImage
from awgbot.core.os.host import Done
from awgbot.proto.client import remote
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.types import Applied
from awgbot.proto.transport.inproc import InProc
from tests.corekit import FakeHost, core_over

pytestmark = pytest.mark.unit

NFT_LOAD = ("nft", "-f", "-")
NFT_LIST = ("nft", "-j", "list", "set", "inet", "awg_bot_drop", "blocked4")
IPT_LIST = ("iptables", "-w", "2", "-S", "FORWARD")


def _ipt_del(addr):
    return ("iptables", "-w", "2", "-D", "FORWARD", "-s", f"{addr}/32", "-j", "DROP")


def _text(*elements):
    """Ожидаемый текст для `nft -f -` — целиком, строка за строкой."""
    lines = ["add table inet awg_bot_drop",
             "delete table inet awg_bot_drop",
             "table inet awg_bot_drop {",
             "    set blocked4 {",
             "        type ipv4_addr"]
    if elements:
        lines.append("        elements = { " + ", ".join(elements) + " }")
    lines += ["    }",
              "    chain forward {",
              "        type filter hook forward priority filter - 10; policy accept;",
              "        ip saddr @blocked4 drop",
              "    }",
              "}", ""]
    return "\n".join(lines).encode("ascii")


EMPTY_TEXT = (b"add table inet awg_bot_drop\n"
              b"delete table inet awg_bot_drop\n"
              b"table inet awg_bot_drop {\n"
              b"    set blocked4 {\n"
              b"        type ipv4_addr\n"
              b"    }\n"
              b"    chain forward {\n"
              b"        type filter hook forward priority filter - 10; policy accept;\n"
              b"        ip saddr @blocked4 drop\n"
              b"    }\n"
              b"}\n")


class _Kernel:
    """Ядро хоста за подставным хостом: набор блокировок nft и цепочка FORWARD
    iptables. `nft -f -` ставит набор из текста, `nft -j list set` его
    показывает; `iptables -S` печатает цепочку, `-D` снимает ровно совпавшее
    правило (нет такого — код 1, как у настоящего)."""

    def __init__(self, host, forward=(), blocked=None):
        self.host = host
        self.forward = list(forward)
        self.blocked = blocked                     # None — таблицы нет
        host.on(NFT_LOAD, self._load)
        host.on(("nft", "-j", "list", "set"), self._list)
        host.on(IPT_LIST, self._ipt_list)
        host.on(("iptables", "-w", "2", "-D", "FORWARD"), self._ipt_del)

    def _load(self, argv, stdin):
        text = stdin.decode("ascii")
        found = [ln.strip() for ln in text.splitlines() if ln.strip().startswith("elements = {")]
        self.blocked = found[0][len("elements = {"):-1].strip().split(", ") if found else []
        return Done(0, "", "")

    def _list(self, argv, stdin):
        if self.blocked is None:
            return Done(1, "", "Error: No such file or directory")
        return Done(0, nft_json(self.blocked), "")

    def _ipt_list(self, argv, stdin):
        return Done(0, "\n".join(["-P FORWARD ACCEPT", *self.forward]) + "\n", "")

    def _ipt_del(self, argv, stdin):
        rule = "-A FORWARD " + " ".join(argv[5:])
        if rule in self.forward:
            self.forward.remove(rule)
            return Done(0, "", "")
        return Done(1, "", "iptables: Bad rule (does a matching rule exist in that chain?).")


def nft_json(elems):
    item = {"family": "inet", "name": "blocked4", "table": "awg_bot_drop", "type": "ipv4_addr", "handle": 3}
    if elems is not None:
        item["elem"] = list(elems)
    return json.dumps({"nftables": [{"metainfo": {"version": "1.0.6", "release_name": "Lester Gooch #5",
                                                  "json_schema_version": 1}}, {"set": item}]})


def _loads(host):
    return [e.stdin for e in host.events if e.kind == "run" and e.argv == NFT_LOAD]


def _ipt(host):
    return [c for c in host.commands() if c[0] == "iptables"]


@pytest.fixture
def core(tmp_path):
    """Core над подставным хостом и ядром в памяти; клиент класса `agent`."""
    host = FakeHost()
    kernel = _Kernel(host)
    ip = InProc(core_over(host, str(tmp_path)).dispatcher, client="agent", part="agent", via="core")
    ip.hello()
    return host, kernel, ip, remote(fw_api.Api, "fw", ip)


@pytest.fixture
def fresh(tmp_path):
    """Как `core`, но вместе с собранным core (`built.check()` — такт, `built.settle()` —
    шаг после сокета): уборку прежних правил ведут они, а не команда."""
    return _again(tmp_path)


def _again(tmp_path, host=None):
    """Тот же каталог принятого состояния — новый процесс core (перезапуск)."""
    host = host or FakeHost()
    kernel = _Kernel(host)
    built = core_over(host, str(tmp_path))
    ip = InProc(built.dispatcher, client="agent", part="agent", via="core")
    ip.hello()
    return host, kernel, built, remote(fw_api.Api, "fw", ip)


# ── текст для nft ────────────────────────────────────────────────────────────
def test_empty_list_text_byte_for_byte():
    """Пустой список — таблица с пустым набором и без строки `elements`
    (с пустыми скобками nft текст не примет)."""
    assert drop_mod.render([]).encode("ascii") == EMPTY_TEXT
    assert _text() == EMPTY_TEXT, "образец теста разошёлся сам с собой"


def test_first_put_is_one_nft_command_with_the_whole_table_on_stdin(core):
    """Первая команда: чтение прежних правил (принимать нечего) и одна операция
    nft с таблицей целиком. Уборки в команде нет: на хосте с сотнями прежних
    блокировок она шла бы минуты, а у команды класс «применение» — блокировка
    устройства отказывала бы сроком."""
    host, _, _, stub = core
    got = stub.drop_put(("10.8.1.7",), 1)
    assert got == Applied(True, 1), got
    assert host.commands() == [IPT_LIST, NFT_LOAD], host.commands()
    assert [c for c in host.commands() if c[0] == "nft"] == [NFT_LOAD], "набор ставится не одной операцией"
    ev = next(e for e in host.events if e.argv == NFT_LOAD)
    assert ev.stdin == (b"add table inet awg_bot_drop\n"
                        b"delete table inet awg_bot_drop\n"
                        b"table inet awg_bot_drop {\n"
                        b"    set blocked4 {\n"
                        b"        type ipv4_addr\n"
                        b"        elements = { 10.8.1.7 }\n"
                        b"    }\n"
                        b"    chain forward {\n"
                        b"        type filter hook forward priority filter - 10; policy accept;\n"
                        b"        ip saddr @blocked4 drop\n"
                        b"    }\n"
                        b"}\n"), ev.stdin.decode()
    assert ev.env == {}, ev.env
    assert 0 < ev.timeout < timeouts.CLASS_MS["apply"] / 1000, \
        f"срок nft {ev.timeout} с — не меньше класса команды: отказ не успеет уйти ответом"


def test_first_put_of_an_empty_list_installs_an_empty_set(core):
    host, kernel, _, stub = core
    assert stub.drop_put((), 1) == Applied(True, 1)
    assert _loads(host) == [EMPTY_TEXT]
    assert kernel.blocked == []


def test_several_addresses_sorted_by_value_without_repeats(core):
    """10.8.1.9 раньше 10.8.1.10 (по значению, а не строкой), повтор — один раз."""
    host, _, _, stub = core
    stub.drop_put(("10.8.1.10", "192.168.0.1", "10.8.1.9", "10.8.1.10", "9.9.9.9"), 1)
    text = _loads(host)[0]
    assert text == _text("9.9.9.9", "10.8.1.9", "10.8.1.10", "192.168.0.1"), text.decode()
    assert text.isascii()
    assert stub.drop_get() == DropImage(1, ("9.9.9.9", "10.8.1.9", "10.8.1.10", "192.168.0.1"))


def test_same_set_in_other_order_with_repeats_does_not_touch_the_host(core):
    host, _, _, stub = core
    stub.drop_put(("10.8.1.7", "10.8.1.9"), 1)
    before = len(_loads(host))
    got = stub.drop_put(("10.8.1.9", "10.8.1.7", "10.8.1.9"), 1)
    assert got == Applied(False, 1), got
    assert len(_loads(host)) == before, "тот же набор в другом порядке ушёл на хост"


# ── поколения ────────────────────────────────────────────────────────────────
def test_older_generation_is_stale(core):
    host, _, _, stub = core
    stub.drop_put(("10.8.1.7",), 5)
    n = len(host.events)
    with pytest.raises(RemoteError) as ei:
        stub.drop_put(("10.8.1.8",), 4)
    assert (ei.value.name, ei.value.data) == ("stale", {"gen": 5}), ei.value
    assert len(host.events) == n, "устаревшая команда дошла до хоста"
    assert stub.drop_get() == DropImage(5, ("10.8.1.7",))


def test_same_generation_with_other_list_is_stale(core):
    host, _, _, stub = core
    stub.drop_put(("10.8.1.7",), 5)
    n = len(host.events)
    with pytest.raises(RemoteError) as ei:
        stub.drop_put(("10.8.1.7", "10.8.1.8"), 5)
    assert (ei.value.name, ei.value.data) == ("stale", {"gen": 5}), ei.value
    assert len(host.events) == n


def test_newer_generation_with_the_same_list_records_only_the_generation(core):
    host, _, _, stub = core
    stub.drop_put(("10.8.1.7",), 5)
    n = len(_loads(host))
    assert stub.drop_put(("10.8.1.7",), 9) == Applied(False, 9)
    assert len(_loads(host)) == n, "тот же список с новым поколением ушёл на хост"
    assert stub.drop_get() == DropImage(9, ("10.8.1.7",))


def test_empty_list_lifts_all_blocks_but_keeps_the_table(core):
    host, kernel, _, stub = core
    stub.drop_put(("10.8.1.7", "10.8.1.8"), 1)
    assert stub.drop_put((), 2) == Applied(True, 2)
    assert _loads(host)[-1] == EMPTY_TEXT, "снятие блокировок — не таблица с пустым набором"
    assert kernel.blocked == [] and stub.drop_live() == ()
    assert stub.drop_get() == DropImage(2, ())


# ── проверка адресов ─────────────────────────────────────────────────────────
@pytest.mark.parametrize("bad", ["10.8.1", "10.8.1.256", "10.8.1.7/32", "fd00::7", "::ffff:10.8.1.7", "",
                                 "1.2.3.4; flush ruleset", "10.8.1.7\n}", "10.8.1.7 ", "010.8.1.7"])
def test_not_an_address_is_invalid_and_never_reaches_the_host(core, bad):
    """Текст для nft собирается только из проверенных адресов: ни одной
    команды хоста, отказ `invalid` по пути адреса."""
    host, _, ip, _ = core
    with pytest.raises(RemoteError) as ei:
        ip.call("fw.drop_put", {"addrs": ["10.8.1.9", bad], "gen": 1})
    assert ei.value.name == "invalid", ei.value
    assert host.events == [], f"{bad!r} дошло до хоста: {host.commands()}"


@pytest.mark.parametrize("bad", ["1.2.3.4; flush ruleset", "10.8.1.7\n}", "10.8.1.256"])
def test_drop_object_itself_refuses_a_non_address_before_the_host(tmp_path, bad):
    """И мимо провода: исполнитель не собирает текст из непроверенной строки."""
    host = FakeHost()
    desired = Desired(tmp_path)
    desired.open()
    with pytest.raises(ValueError):
        Drop(host, desired).put(("10.8.1.9", bad), 1)
    assert host.events == [], host.commands()


def _many(n):
    return [f"10.{i // 62500}.{i // 250 % 250}.{i % 250 + 1}" for i in range(n)]


def test_4096_addresses_pass(core):
    host, kernel, _, stub = core
    addrs = _many(4096)
    assert len(set(addrs)) == 4096
    assert stub.drop_put(tuple(addrs), 1) == Applied(True, 1)
    assert len(kernel.blocked) == 4096
    assert stub.drop_get().addrs == tuple(drop_mod.canonical(addrs))


def test_4097_addresses_are_above_max(core):
    host, _, ip, _ = core
    with pytest.raises(RemoteError) as ei:
        ip.call("fw.drop_put", {"addrs": _many(4097), "gen": 1})
    assert ei.value.name == "invalid" and ei.value.data.get("why") == "above_max", ei.value
    assert ei.value.data.get("max") == 4096, ei.value.data
    assert host.events == []


# ── отказы nft ───────────────────────────────────────────────────────────────
def test_nft_failure_reaches_the_client_and_keeps_the_accepted_list(core):
    host, _, _, stub = core
    stub.drop_put(("10.8.1.7",), 1)
    host.on(NFT_LOAD, Done(1, "", "Error: Could not process rule: No such file or directory"))
    with pytest.raises(RemoteError) as ei:
        stub.drop_put(("10.8.1.8",), 2)
    assert (ei.value.name, ei.value.via) == ("failed", "core")
    assert ei.value.data == {"cmd": "nft", "code": 1,
                             "tail": "Error: Could not process rule: No such file or directory"}, ei.value.data
    assert stub.drop_get() == DropImage(1, ("10.8.1.7",)), "не вставший список записан принятым"
    n = len(_loads(host))
    with pytest.raises(RemoteError):
        stub.drop_put(("10.8.1.8",), 2)
    assert len(_loads(host)) == n + 1, "повтор не вставшего списка не пошёл на хост"


def test_missing_nft_is_unavailable(core):
    host, _, _, stub = core
    host.on(NFT_LOAD, ApiError("unavailable", {"cmd": "nft"}))
    with pytest.raises(RemoteError) as ei:
        stub.drop_put(("10.8.1.7",), 1)
    assert (ei.value.name, ei.value.data) == ("unavailable", {"cmd": "nft"}), ei.value
    assert stub.drop_get() == DropImage(0, ())


# ── drop_get ─────────────────────────────────────────────────────────────────
def test_get_before_any_command_is_generation_zero_and_empty(core):
    host, _, _, stub = core
    assert stub.drop_get() == DropImage(0, ())
    assert host.events == [], "чтение принятого тронуло хост"


@pytest.mark.parametrize("body", [{"addrs": ["10.8.1.7"]}, "10.8.1.7", 7, None,
                                  ["10.8.1.7", "not-an-address"], ["10.8.1.7", "10.8.1.7/32"]])
def test_broken_image_reads_as_empty_without_exception(tmp_path, body):
    (tmp_path / "fw.drop.json").write_text(json.dumps({"gen": 4, "body": body}))
    _, _, _, stub = _again(tmp_path)
    got = stub.drop_get()
    assert got.addrs == (), got


def test_unreadable_image_file_reads_as_generation_zero(tmp_path):
    (tmp_path / "fw.drop.json").write_text("{not json")
    _, _, _, stub = _again(tmp_path)
    assert stub.drop_get() == DropImage(0, ())


# ── drop_live ────────────────────────────────────────────────────────────────
def test_live_parses_the_set_from_nft_json(core):
    host, _, _, stub = core
    host.on(NFT_LIST, Done(0, nft_json(["10.8.1.9", "10.8.1.7"]), ""))
    assert stub.drop_live() == ("10.8.1.7", "10.8.1.9")
    assert host.commands() == [NFT_LIST]
    ev = host.events[0]
    assert ev.stdin is None and 0 < ev.timeout < timeouts.CLASS_MS["read"] / 1000, \
        f"срок чтения {ev.timeout} с — не меньше класса чтения"


def test_live_set_without_elem_is_empty(core):
    host, _, _, stub = core
    host.on(NFT_LIST, Done(0, nft_json(None), ""))
    assert stub.drop_live() == ()


def test_live_without_the_table_is_empty(core):
    host, _, _, stub = core
    host.on(NFT_LIST, Done(1, "", "Error: No such file or directory"))
    assert stub.drop_live() == ()


@pytest.mark.parametrize("out", ["garbage", "", '{"nftables": 5}', '{"other": []}', "[]",
                                 nft_json(["10.8.1.x"])])
def test_live_garbage_output_is_failed_output(core, out):
    host, _, _, stub = core
    host.on(NFT_LIST, Done(0, out, ""))
    with pytest.raises(RemoteError) as ei:
        stub.drop_live()
    assert (ei.value.name, ei.value.data) == ("failed", {"cmd": "nft", "why": "output"}), ei.value


def test_live_other_nft_error_is_failed_with_code(core):
    host, _, _, stub = core
    host.on(NFT_LIST, Done(2, "", "Error: syntax"))
    with pytest.raises(RemoteError) as ei:
        stub.drop_live()
    assert ei.value.name == "failed" and ei.value.data.get("code") == 2, ei.value


# ── уборка прежних правил iptables ───────────────────────────────────────────
@pytest.fixture
def held(tmp_path):
    """Core, у которого принятый список уже есть с прошлой жизни процесса
    (поколение 1, адрес 10.8.1.1): прежние правила он не принимает, а только
    снимает уборкой после набора."""
    _accepted(tmp_path, ["10.8.1.1"], gen=1)
    return _again(tmp_path)


def _dels(host):
    return [c for c in _ipt(host) if c[3] == "-D"]


LEGACY = ["-A FORWARD -s 10.8.1.7/32 -j DROP",
          "-A FORWARD -s 10.8.1.8/32 -j DROP",
          "-A FORWARD -s 10.8.1.7/32 -j DROP"]                  # дубль
FOREIGN = ["-A FORWARD -s 10.9.0.0/24 -j DROP",
           "-A FORWARD -s 10.8.1.7/32 -i awg0 -j DROP",
           "-A FORWARD -s 10.8.1.7/32 -p tcp -j DROP",
           "-A FORWARD -s 10.8.1.9/32 -j ACCEPT",
           "-A FORWARD -s 10.8.1.9/32 -j REJECT --reject-with icmp-port-unreachable",
           "-A FORWARD -i awg0 -o eth0 -j ACCEPT",
           "-A FORWARD -d 10.8.1.7/32 -j DROP"]


def test_sweep_removes_only_legacy_drop_rules_after_the_set(held):
    """После набора — `iptables -S FORWARD` и снятие правил ровно формы
    `-s адрес/32 -j DROP` вместе с дублями; чужие правила остаются. Ведёт её такт."""
    host, kernel, built, stub = held
    kernel.forward = [*LEGACY[:1], *FOREIGN[:3], *LEGACY[1:], *FOREIGN[3:]]
    stub.drop_put(("10.8.1.20",), 2)
    built.check()
    assert kernel.forward == FOREIGN, f"остались/сняты не те правила: {kernel.forward}"
    cmds = host.commands()
    assert cmds[:3] == [NFT_LOAD, NFT_LIST, IPT_LIST], f"порядок: набор, сверка такта, потом уборка: {cmds}"
    assert _ipt(host)[1:] == [_ipt_del("10.8.1.7"), _ipt_del("10.8.1.7"), _ipt_del("10.8.1.7"),
                              _ipt_del("10.8.1.8"), _ipt_del("10.8.1.8")], _ipt(host)


def test_sweep_runs_after_nft_by_the_event_log(held):
    host, kernel, built, stub = held
    kernel.forward = list(LEGACY)
    stub.drop_put(("10.8.1.7",), 2)
    built.check()
    first_ipt = next(i for i, c in enumerate(host.commands()) if c[0] == "iptables")
    first_nft = host.commands().index(NFT_LOAD)
    assert first_nft < first_ipt, f"уборка раньше набора — окно без блокировок: {host.commands()}"


def test_sweep_leaves_policy_and_foreign_rules_alone(fresh):
    """Чужие правила иной формы не принимаются и не снимаются: два чтения
    цепочки (принятие командой и уборка тактом) — и ни одного удаления."""
    host, kernel, built, stub = fresh
    kernel.forward = list(FOREIGN)
    assert stub.drop_put(("10.8.1.7",), 1) == Applied(True, 1), "чужие правила приняты исходным списком"
    built.check()
    assert kernel.forward == FOREIGN
    assert _ipt(host) == [IPT_LIST, IPT_LIST], f"уборка трогала чужие правила: {_ipt(host)}"


def test_sweep_gives_up_after_32_deletions_of_one_address(held):
    """Правило, которое «снимается» без конца, — не больше 32 попыток, и уборка
    идёт дальше к следующему адресу."""
    host, kernel, built, stub = held
    kernel.forward = ["-A FORWARD -s 10.8.1.7/32 -j DROP", "-A FORWARD -s 10.8.1.8/32 -j DROP"]
    host.on(("iptables", "-w", "2", "-D", "FORWARD", "-s", "10.8.1.7/32"), Done(0, "", ""))
    stub.drop_put(("10.8.1.20",), 2)
    built.check()
    dels = _ipt(host)[1:]
    assert dels.count(_ipt_del("10.8.1.7")) == 32, len(dels)
    assert dels[-2:] == [_ipt_del("10.8.1.8")] * 2, dels[-3:]


def test_sweep_happens_once_per_object(held):
    """Уборка — раз за жизнь процесса: правило той же формы, поставленное позже
    руками, следующий такт уже не снимает."""
    host, kernel, built, stub = held
    kernel.forward = list(LEGACY)
    stub.drop_put(("10.8.1.7",), 2)
    built.check()
    kernel.forward = ["-A FORWARD -s 10.8.1.30/32 -j DROP"]
    stub.drop_put(("10.8.1.8",), 3)
    built.check()
    assert _ipt(host).count(IPT_LIST) == 1, _ipt(host)
    assert kernel.forward == ["-A FORWARD -s 10.8.1.30/32 -j DROP"]


def test_missing_iptables_is_quiet_and_not_retried(fresh, caplog):
    """iptables нет: принимать нечего (чтение для принятия — одно), снимать
    нечего (чтение для уборки — одно), команды и такты идут, и больше его не зовут."""
    host, _, built, stub = fresh
    for prefix in (IPT_LIST, ("iptables", "-w", "2", "-D", "FORWARD")):     # правила ядра длиннее — перекрыть их
        host.on(prefix, ApiError("unavailable", {"cmd": "iptables"}))
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        assert stub.drop_put(("10.8.1.7",), 1) == Applied(True, 1)
        built.check()
        stub.drop_put(("10.8.1.8",), 2)
        built.check()
    assert _ipt(host) == [IPT_LIST, IPT_LIST], f"iptables нет — а уборка пробует снова: {_ipt(host)}"
    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == [], caplog.text


def test_locked_iptables_warns_succeeds_and_retries_on_the_next_tick(held, caplog):
    """Принятый список есть — отказ уборки такт не срывает: предупреждение, сверка
    набора идёт, и уборка повторяется следующим тактом."""
    host, kernel, built, stub = held
    kernel.forward = list(LEGACY)
    host.on(IPT_LIST, Done(4, "", "Another app is currently holding the xtables lock"))
    assert stub.drop_put(("10.8.1.7",), 2) == Applied(True, 2)
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        built.check()
    warn = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warn) == 1 and "iptables" in warn[0].getMessage(), caplog.text
    assert stub.drop_get() == DropImage(2, ("10.8.1.7",))
    host.on(IPT_LIST, kernel._ipt_list)
    built.check()
    assert _ipt(host).count(IPT_LIST) == 2, f"уборка после отказа не повторилась: {_ipt(host)}"
    assert kernel.forward == [], kernel.forward


def test_a_command_never_sweeps_only_the_tick_does(held):
    """Команды блокировок прежних правил не читают и не снимают ни при новом
    списке, ни при том же — это делает такт."""
    host, kernel, built, stub = held
    kernel.forward = list(LEGACY)
    stub.drop_put(("10.8.1.7",), 2)
    assert stub.drop_put(("10.8.1.7",), 2) == Applied(False, 2)
    assert _ipt(host) == [] and kernel.forward == LEGACY, f"команда тронула iptables: {_ipt(host)}"
    built.check()
    assert kernel.forward == [], "такт не снял прежние правила"


def test_sweep_runs_on_unchanged_list_after_restart(tmp_path):
    """Обновление: набор уже стоял, принятый список тот же — команда хост не
    трогает, но прежние правила iptables этой жизнью процесса ещё не сняты: их
    снимает такт, когда сверил, что набор в ядре стоит."""
    _, _, _, stub = _again(tmp_path)
    stub.drop_put(("10.8.1.7",), 3)
    host, kernel, built, stub = _again(tmp_path)
    kernel.forward = list(LEGACY)
    assert stub.drop_put(("10.8.1.7",), 3) == Applied(False, 3)
    assert NFT_LOAD not in host.commands()
    built.settle()
    assert kernel.forward == LEGACY, "уборка пошла, хотя этот процесс набор не ставил и не сверял"
    built.check()
    assert kernel.forward == [], f"уборка не пошла при неизменном списке: {kernel.forward}"


def test_nft_failure_means_no_sweep(core):
    """Набор не встал — ни принятием прежних правил, ни командой: прежние
    правила iptables обязаны остаться, а принятого списка — не появиться."""
    host, kernel, _, stub = core
    kernel.forward = list(LEGACY)
    host.on(NFT_LOAD, Done(1, "", "Error: syntax"))
    with pytest.raises(RemoteError) as ei:
        stub.drop_put(("10.8.1.7",), 1)
    assert ei.value.name == "failed" and ei.value.data.get("cmd") == "nft", ei.value
    assert _dels(host) == [], f"уборка при не вставшем наборе: {_ipt(host)}"
    assert kernel.forward == LEGACY
    assert stub.drop_get() == DropImage(0, ()), "не вставший набор принятия записан принятым"


def test_stale_means_no_sweep(tmp_path):
    _accepted(tmp_path, ["10.8.1.7"], gen=5)
    host, kernel, _, stub = _again(tmp_path)
    kernel.forward = list(LEGACY)
    with pytest.raises(RemoteError) as ei:
        stub.drop_put(("10.8.1.8",), 4)
    assert ei.value.name == "stale", ei.value
    assert kernel.forward == LEGACY, "устаревшая команда сняла прежние правила"
    assert _ipt(host) == [], f"устаревшая команда дошла до iptables: {_ipt(host)}"


# ── restore и check ──────────────────────────────────────────────────────────
def _drop(tmp_path, host):
    desired = Desired(tmp_path)
    desired.open()
    return Drop(host, desired)


def test_restore_installs_the_accepted_list_and_settle_sweeps(tmp_path):
    """Старт ставит принятый набор и только его: уборка прежних правил — после
    открытия сокета (`settle`). На хосте с сотнями прежних блокировок уборка
    идёт минуты, а бот ждёт сокет секунды — шаги его старта отказывали бы."""
    host = FakeHost()
    _Kernel(host)
    _drop(tmp_path, host).put(("10.8.1.10", "10.8.1.9"), 7)
    host2 = FakeHost()
    kernel = _Kernel(host2, forward=list(LEGACY))
    d = _drop(tmp_path, host2)
    d.restore()
    assert _loads(host2) == [_text("10.8.1.9", "10.8.1.10")], "после перезапуска набор не тот"
    assert kernel.blocked == ["10.8.1.9", "10.8.1.10"]
    assert host2.commands() == [NFT_LOAD], f"старт до сокета делал что-то кроме набора: {host2.commands()}"
    assert kernel.forward == LEGACY, "уборка прежних правил пошла до открытия сокета"
    d.settle()
    cmds = host2.commands()
    assert cmds[0] == NFT_LOAD and cmds[1] == IPT_LIST, cmds
    assert kernel.forward == [], "settle не убрал прежние правила"


def test_restore_of_empty_accepted_list_installs_an_empty_set(tmp_path):
    host = FakeHost()
    _Kernel(host)
    _drop(tmp_path, host).put((), 2)
    host2 = FakeHost()
    _Kernel(host2)
    _drop(tmp_path, host2).restore()
    assert _loads(host2) == [EMPTY_TEXT]


def test_restore_without_accepted_list_and_legacy_rules_only_reads_them(tmp_path):
    """Принятого нет и прежних правил нет: одно чтение цепочки — и ни набора,
    ни записи принятого, ни уборки."""
    host = FakeHost()
    kernel = _Kernel(host)
    d = _drop(tmp_path, host)
    d.restore()
    assert host.commands() == [IPT_LIST], host.commands()
    assert kernel.blocked is None, "пустой набор поставлен без команды"
    assert d.get() == DropImage(0, ())
    assert list(tmp_path.iterdir()) == [], "принятое записано без команды"


def test_restore_failure_raises_and_leaves_legacy_rules(tmp_path):
    host = FakeHost()
    _Kernel(host)
    _drop(tmp_path, host).put(("10.8.1.7",), 1)
    host2 = FakeHost()
    kernel = _Kernel(host2, forward=list(LEGACY))
    host2.on(NFT_LOAD, ApiError("unavailable", {"cmd": "nft"}))
    with pytest.raises(ApiError):
        _drop(tmp_path, host2).restore()
    assert kernel.forward == LEGACY


def test_settle_without_an_accepted_list_touches_nothing(tmp_path):
    """Принятого нет и принимать было нечего — снимать тоже нечего: `settle` не
    зовёт iptables вовсе (прежние правила иной формы — чужие)."""
    host = FakeHost()
    kernel = _Kernel(host, forward=list(FOREIGN))
    d = _drop(tmp_path, host)
    d.restore()
    n = len(host.commands())
    d.settle()
    assert host.commands()[n:] == [], host.commands()[n:]
    assert kernel.forward == FOREIGN


def test_sweep_done_by_settle_is_not_repeated_by_the_next_put(tmp_path):
    """Уборка — раз за жизнь процесса: сделал её `settle` — следующая команда
    цепочку уже не читает (правила, поставленные позже руками, — чужие)."""
    _accepted(tmp_path, ["10.8.1.7"])
    host = FakeHost()
    kernel = _Kernel(host, forward=list(LEGACY))
    d = _drop(tmp_path, host)
    d.restore()
    d.settle()
    assert kernel.forward == []
    kernel.forward = ["-A FORWARD -s 10.8.1.30/32 -j DROP"]
    d.put(("10.8.1.7", "10.8.1.8"), 2)
    assert _ipt(host).count(IPT_LIST) == 1, _ipt(host)
    assert kernel.forward == ["-A FORWARD -s 10.8.1.30/32 -j DROP"]


def test_a_locked_sweep_at_settle_is_retried_by_the_next_tick(tmp_path, caplog):
    """Замок xtables занят, пока идёт уборка после сокета: предупреждение, набор
    стоит, команда прежних правил не трогает, снимает их следующий такт."""
    _accepted(tmp_path, ["10.8.1.7"])
    host = FakeHost()
    kernel = _Kernel(host, forward=list(LEGACY))
    d = _drop(tmp_path, host)
    d.restore()
    host.on(IPT_LIST, Done(4, "", "Another app is currently holding the xtables lock"))
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        d.settle()
    assert [r for r in caplog.records if r.levelno == logging.WARNING], caplog.text
    assert kernel.forward == LEGACY and kernel.blocked == ["10.8.1.7"]
    host.on(IPT_LIST, kernel._ipt_list)
    d.put(("10.8.1.7",), 2)
    assert kernel.forward == LEGACY, "команда взялась за уборку"
    d.check()
    assert kernel.forward == [], f"уборка не повторилась следующим тактом: {kernel.forward}"


def _accepted(tmp_path, addrs, gen=1):
    host = FakeHost()
    _Kernel(host)
    _drop(tmp_path, host).put(tuple(addrs), gen)


def test_check_with_matching_kernel_is_one_read_and_nothing_else(tmp_path, caplog):
    """Первый такт жизни процесса после сверки набора ещё читает цепочку для
    уборки (прежних правил нет — снимать нечего); дальше такт при совпавшем ядре —
    одно чтение набора."""
    _accepted(tmp_path, ["10.8.1.7", "10.8.1.9"])
    host = FakeHost()
    _Kernel(host, blocked=["10.8.1.9", "10.8.1.7"])
    d = _drop(tmp_path, host)
    with caplog.at_level(logging.WARNING, logger="awgbot.core"):
        d.check()
        assert host.commands() == [NFT_LIST, IPT_LIST], host.commands()
        n = len(host.commands())
        d.check()
    assert host.commands()[n:] == [NFT_LIST], host.commands()[n:]
    assert caplog.records == [], caplog.text


@pytest.mark.parametrize("live", [None, [], ["10.8.1.7"], ["10.8.1.7", "10.8.1.9", "10.8.1.66"],
                                  ["10.8.1.7", "10.8.1.66"]])
def test_check_reinstalls_the_accepted_list_when_the_kernel_drifted(tmp_path, caplog, live):
    """Таблицу снесли, набор правили руками — такт возвращает принятое и пишет
    предупреждение."""
    _accepted(tmp_path, ["10.8.1.7", "10.8.1.9"])
    host = FakeHost()
    kernel = _Kernel(host, blocked=live)
    with caplog.at_level(logging.WARNING, logger="awgbot.core"):
        _drop(tmp_path, host).check()
    assert [c for c in host.commands() if c[0] == "nft"] == [NFT_LIST, NFT_LOAD], host.commands()
    assert _loads(host) == [_text("10.8.1.7", "10.8.1.9")]
    assert kernel.blocked == ["10.8.1.7", "10.8.1.9"], kernel.blocked
    assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 1, caplog.text


def test_check_without_accepted_list_and_legacy_rules_only_reads_them_once(tmp_path):
    """Такт без принятого и без прежних правил — одно чтение цепочки на жизнь
    процесса; ядро (чей-то набор в таблице) не трогается."""
    host = FakeHost()
    kernel = _Kernel(host, blocked=["10.8.1.7"])
    d = _drop(tmp_path, host)
    d.check()
    d.check()
    assert host.commands() == [IPT_LIST], host.commands()
    assert kernel.blocked == ["10.8.1.7"]


def test_check_racing_a_put_does_not_bring_back_the_older_list(tmp_path):
    """Команда агента пришла, пока такт сверял (между чтением принятого и
    чтением ядра). Без замка такт прочёл бы прежний список, увидел в ядре новый
    и «вернул» прежний: только что заблокированное устройство ходило бы в сеть
    до следующего такта. Сверка идёт под замком ресурса: команда ждёт её конца
    и ставит свой список последней."""
    import threading
    _accepted(tmp_path, ["10.8.1.7"], gen=1)
    host = FakeHost()
    kernel = _Kernel(host, blocked=["10.8.1.7"])
    d = _drop(tmp_path, host)
    raced, waited = [], []
    agent = threading.Thread(target=lambda: raced.append(d.put(("10.8.1.7", "10.8.1.8"), 2)), daemon=True)

    def list_while_a_put_arrives(argv, stdin):
        if not agent.is_alive() and not raced:
            agent.start()                                # команда агента — посреди сверки, своим потоком
            agent.join(0.3)
            waited.append(agent.is_alive())              # ждёт замок ресурса, а не лезет поверх сверки
        return kernel._list(argv, stdin)

    host.on(NFT_LIST, list_while_a_put_arrives)
    d.check()
    agent.join(10)
    assert not agent.is_alive(), "команда агента так и не прошла после сверки"
    assert waited == [True], "команда агента не ждала конца сверки"
    assert raced == [Applied(True, 2)]
    assert d.get() == DropImage(2, ("10.8.1.7", "10.8.1.8"))
    assert kernel.blocked == ["10.8.1.7", "10.8.1.8"], \
        f"в ядре не то, что принято: {kernel.blocked}"


# ── принятие прежних правил исходным списком ────────────────────────────────
# Первый запуск после обновления: принятого списка нет, а заблокированные стоят
# прежними правилами iptables. Не примет их core — первая команда с одним
# адресом снимет уборкой правила всех остальных, и те пойдут в сеть, пока агент
# не досверит список.
def test_restore_adopts_legacy_rules_as_generation_one_before_sweeping(tmp_path):
    """Старт без принятого списка: адреса прежних правил (дубль — один раз)
    становятся поколением 1, ставятся набором, и только потом правила
    снимаются; чужие правила остаются. Принятое переживает перезапуск."""
    host = FakeHost()
    kernel = _Kernel(host, forward=[*LEGACY[:1], *FOREIGN[:3], *LEGACY[1:], *FOREIGN[3:]])
    d = _drop(tmp_path, host)
    d.restore()
    assert d.get() == DropImage(1, ("10.8.1.7", "10.8.1.8")), d.get()
    assert kernel.blocked == ["10.8.1.7", "10.8.1.8"], kernel.blocked
    assert _loads(host) == [_text("10.8.1.7", "10.8.1.8")], "набор принятия не тот или не один"
    assert _dels(host) == [], f"старт до сокета снимал прежние правила: {_dels(host)}"
    d.settle()
    assert kernel.forward == FOREIGN, f"сняты не те правила: {kernel.forward}"
    _, _, _, stub = _again(tmp_path)
    assert stub.drop_get() == DropImage(1, ("10.8.1.7", "10.8.1.8")), "принятие не записано"


def test_adoption_order_is_read_then_set_then_deletions(tmp_path):
    """По журналу хоста: чтение цепочки → набор → удаления. Удаление раньше
    набора — окно, когда прежде заблокированные ходят свободно."""
    host = FakeHost()
    _Kernel(host, forward=list(LEGACY))
    d = _drop(tmp_path, host)
    d.restore()
    d.settle()
    cmds = host.commands()
    first_del = next(i for i, c in enumerate(cmds) if c[:4] == ("iptables", "-w", "2", "-D"))
    assert cmds[0] == IPT_LIST and cmds[1] == NFT_LOAD, cmds
    assert cmds.index(NFT_LOAD) < first_del, f"удаления раньше набора: {cmds}"
    assert [c for c in cmds if c == NFT_LOAD] == [NFT_LOAD], cmds


def test_first_put_without_restore_adopts_and_is_stale_then_the_union_passes(fresh):
    """Старт не принял (команда пришла первой): команда сама принимает прежние
    правила, её поколение 1 при другом списке — `stale`, правила остаются на
    месте. Клиент перечитывает список и отдаёт объединение поколением 2 — только
    тогда прежние правила снимаются (тактом)."""
    host, kernel, built, stub = fresh
    kernel.forward = list(LEGACY)
    with pytest.raises(RemoteError) as ei:
        stub.drop_put(("10.8.1.20",), 1)
    assert (ei.value.name, ei.value.data) == ("stale", {"gen": 1}), ei.value
    assert stub.drop_get() == DropImage(1, ("10.8.1.7", "10.8.1.8")), stub.drop_get()
    assert kernel.blocked == ["10.8.1.7", "10.8.1.8"], kernel.blocked
    assert kernel.forward == LEGACY, "правила сняты при отказанной команде"
    assert stub.drop_put(("10.8.1.7", "10.8.1.8", "10.8.1.20"), 2) == Applied(True, 2)
    assert kernel.blocked == ["10.8.1.7", "10.8.1.8", "10.8.1.20"], kernel.blocked
    built.check()
    assert kernel.forward == [], f"прежние правила не сняты после объединения: {kernel.forward}"


def test_first_put_equal_to_legacy_rules_is_unchanged_and_the_tick_sweeps(fresh):
    host, kernel, built, stub = fresh
    kernel.forward = list(LEGACY)
    assert stub.drop_put(("10.8.1.8", "10.8.1.7"), 1) == Applied(False, 1)
    assert len(_loads(host)) == 1, "тот же список ушёл на хост второй раз"
    built.check()
    assert kernel.forward == []


def test_get_does_not_adopt_and_does_not_touch_the_host(core):
    """Чтение принятого ничего не пишет и iptables не зовёт, даже когда
    прежние правила стоят."""
    host, kernel, _, stub = core
    kernel.forward = list(LEGACY)
    assert stub.drop_get() == DropImage(0, ())
    assert host.events == [], host.commands()


def test_garbage_legacy_addresses_are_not_adopted(tmp_path):
    host = FakeHost()
    kernel = _Kernel(host, forward=["-A FORWARD -s 999.1.1.1/32 -j DROP", "-A FORWARD -s 10.8.1.7/32 -j DROP",
                                    "-A FORWARD -s 10.8.1.300/32 -j DROP"])
    d = _drop(tmp_path, host)
    d.restore()
    assert d.get() == DropImage(1, ("10.8.1.7",)), d.get()
    assert kernel.blocked == ["10.8.1.7"], kernel.blocked


def test_only_garbage_legacy_addresses_mean_nothing_to_adopt(tmp_path):
    host = FakeHost()
    kernel = _Kernel(host, forward=["-A FORWARD -s 999.1.1.1/32 -j DROP"])
    d = _drop(tmp_path, host)
    d.restore()
    assert d.get() == DropImage(0, ())
    assert kernel.blocked is None and _loads(host) == [], host.commands()


def test_jump_to_a_chain_named_like_drop_is_not_adopted(tmp_path):
    """Правило иной формы — переход в чужую цепочку `DROP_LOG` (та может и
    пропускать, записав в журнал) — не прежняя блокировка бота: адрес из него
    не должен попасть в набор, где пакеты отбрасываются всегда."""
    host = FakeHost()
    kernel = _Kernel(host, forward=["-A FORWARD -s 10.8.1.9/32 -j DROP_LOG", "-A FORWARD -s 10.8.1.7/32 -j DROP"])
    d = _drop(tmp_path, host)
    d.restore()
    d.settle()
    assert d.get() == DropImage(1, ("10.8.1.7",)), f"чужое правило принято блокировкой: {d.get()}"
    assert kernel.forward == ["-A FORWARD -s 10.8.1.9/32 -j DROP_LOG"], kernel.forward


def test_failed_iptables_read_refuses_the_command_and_the_next_one_adopts(core):
    """Цепочка не прочиталась (замок xtables занят): без исходного списка команда
    не идёт — отказ `busy{why: xtables}` (не срок и не отказ по существу), хост не
    тронут, принятого нет. Следующая команда читает снова и принимает."""
    host, kernel, _, stub = core
    kernel.forward = list(LEGACY)
    host.on(IPT_LIST, Done(4, "", "Another app is currently holding the xtables lock"))
    with pytest.raises(RemoteError) as ei:
        stub.drop_put(("10.8.1.20",), 1)
    assert (ei.value.name, ei.value.data.get("why")) == ("busy", "xtables"), ei.value
    assert _loads(host) == [] and kernel.blocked is None, host.commands()
    assert stub.drop_get() == DropImage(0, ())
    assert kernel.forward == LEGACY
    host.on(IPT_LIST, kernel._ipt_list)
    with pytest.raises(RemoteError) as ei:
        stub.drop_put(("10.8.1.20",), 1)
    assert ei.value.name == "stale", ei.value
    assert stub.drop_get() == DropImage(1, ("10.8.1.7", "10.8.1.8"))


def test_restore_failing_to_read_raises_and_the_tick_adopts_later(tmp_path):
    """Старт не прочитал цепочку — отказ наружу (процесс его переживает), а
    такт пробует снова и принимает, как только чтение прошло."""
    host = FakeHost()
    kernel = _Kernel(host, forward=list(LEGACY))
    host.on(IPT_LIST, Done(4, "", "lock"))
    d = _drop(tmp_path, host)
    with pytest.raises(ApiError) as ei:
        d.restore()
    assert ei.value.name == "failed", ei.value
    with pytest.raises(ApiError):
        d.check()                                               # всё ещё не читается — такт отказывает тем же
    assert d.get() == DropImage(0, ()) and _loads(host) == []
    host.on(IPT_LIST, kernel._ipt_list)
    n = len(host.commands())
    d.check()
    tail = host.commands()[n:]
    # принятие (чтение, набор), затем сверка ядра и только после неё уборка
    assert tail[:4] == [IPT_LIST, NFT_LOAD, NFT_LIST, IPT_LIST], tail
    assert kernel.forward == [], kernel.forward
    assert d.get() == DropImage(1, ("10.8.1.7", "10.8.1.8"))
    assert kernel.blocked == ["10.8.1.7", "10.8.1.8"]


def test_unavailable_iptables_at_restore_means_nothing_to_adopt(tmp_path):
    host = FakeHost()
    _Kernel(host)
    host.on(IPT_LIST, ApiError("unavailable", {"cmd": "iptables"}))
    d = _drop(tmp_path, host)
    d.restore()
    assert d.get() == DropImage(0, ())
    assert _loads(host) == []


def test_accepted_list_present_means_legacy_rules_are_only_swept(held):
    """Принятый список уже есть: прежние правила в него не добавляются (иначе
    разблокированный когда-то адрес снова закрылся бы), только снимаются."""
    host, kernel, built, stub = held
    kernel.forward = list(LEGACY)
    built.restore()
    assert kernel.forward == LEGACY, "уборка прежних правил пошла до открытия сокета"
    built.settle()
    assert stub.drop_get() == DropImage(1, ("10.8.1.1",)), stub.drop_get()
    assert kernel.blocked == ["10.8.1.1"], kernel.blocked
    assert kernel.forward == []
    assert host.commands()[0] == NFT_LOAD, f"принятие читало цепочку при принятом списке: {host.commands()}"


def test_accepted_list_present_put_does_not_adopt(held):
    host, kernel, built, stub = held
    kernel.forward = list(LEGACY)
    assert stub.drop_put(("10.8.1.1", "10.8.1.20"), 2) == Applied(True, 2)
    assert stub.drop_get() == DropImage(2, ("10.8.1.1", "10.8.1.20"))
    assert host.commands()[0] == NFT_LOAD, host.commands()
    built.check()
    assert kernel.forward == []


def test_adoption_happens_once_per_object(core):
    """Принимать нечего — и правила, появившиеся позже, этой жизнью процесса уже
    не принимаются и не читаются ни командой, ни тактом."""
    host, kernel, _, stub = core
    stub.drop_put(("10.8.1.7",), 1)
    assert _ipt(host) == [IPT_LIST], _ipt(host)
    kernel.forward = ["-A FORWARD -s 10.8.1.30/32 -j DROP"]
    stub.drop_put(("10.8.1.8",), 2)
    assert _ipt(host) == [IPT_LIST], f"принятие повторилось: {_ipt(host)}"
    assert stub.drop_get() == DropImage(2, ("10.8.1.8",))


def test_concurrent_first_commands_adopt_once(core):
    """Десять первых команд разом: цепочка читается для принятия один раз,
    набор принятия ставится один раз, каждая команда получает `stale`."""
    import threading
    host, kernel, _, stub = core
    kernel.forward = list(LEGACY)
    gate = threading.Barrier(10, timeout=5)
    out = []

    def one(i):
        gate.wait()
        try:
            stub.drop_put((f"10.8.2.{i + 1}",), 1)
            out.append("ok")
        except RemoteError as e:
            out.append(e.name)

    ts = [threading.Thread(target=one, args=(i,), daemon=True) for i in range(10)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(10)
    assert not any(t.is_alive() for t in ts), "команды повисли"
    assert out == ["stale"] * 10, out
    assert _ipt(host) == [IPT_LIST], f"принятие не одно: {_ipt(host)}"
    assert _loads(host) == [_text("10.8.1.7", "10.8.1.8")], _loads(host)


# ── доступ ───────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("client", ["guest", "open", "cli"])
@pytest.mark.parametrize("op, params", [("fw.drop_put", {"addrs": ["10.8.1.7"], "gen": 1}),
                                        ("fw.drop_get", {}), ("fw.drop_live", {})])
def test_fw_ops_do_not_exist_for_other_classes(tmp_path, client, op, params):
    host = FakeHost()
    _Kernel(host)
    ip = InProc(core_over(host, str(tmp_path)).dispatcher, client=client, part=client, via="core")
    ip.hello()
    with pytest.raises(RemoteError) as ei:
        ip.call(op, params)
    assert ei.value.name == "unknown_op" and ei.value.data.get("op") == op, ei.value
    assert host.events == [], f"класс {client} исполнил {op}"


# ── прежние правила: только ровно своя форма ─────────────────────────────────
# Прежнее правило бота — ровно `-A FORWARD -s адрес/32 -j DROP`. Строка, у
# которой это только начало или которая отличается чем-то ещё, — чужое правило
# файервола хоста: принять его адрес — заблокировать чужого навсегда (набор
# отбрасывает всегда), снять его — сломать чужую настройку.
OTHER_FORMS = [
    '-A FORWARD -s 10.8.1.9/32 -m comment --comment "keep" -j DROP',
    '-A FORWARD -s 10.8.1.9/32 -j DROP -m comment --comment "keep"',
    "-A FORWARD -s 10.8.1.9/32 -i awg0 -j DROP",
    "-A FORWARD -s 10.8.1.9/32 -o eth0 -j DROP",
    "-A FORWARD -i awg0 -s 10.8.1.9/32 -j DROP",
    "-A FORWARD -s 10.8.1.0/24 -j DROP",
    "-A INPUT -s 10.8.1.9/32 -j DROP",
    "-A FORWARD -s 10.8.1.9/32 -j DROPX",
]


@pytest.mark.parametrize("rule", OTHER_FORMS)
def test_rule_of_another_form_is_neither_adopted_nor_swept(tmp_path, rule):
    """Рядом с прежним правилом бота стоит чужое: принимается только адрес
    своего, уборка снимает только своё — чужое остаётся строкой как была, и
    `-D` с его адресом не зовётся."""
    host = FakeHost()
    kernel = _Kernel(host, forward=[rule, "-A FORWARD -s 10.8.1.7/32 -j DROP"])
    d = _drop(tmp_path, host)
    d.restore()
    d.settle()
    assert d.get() == DropImage(1, ("10.8.1.7",)), f"чужое правило принято блокировкой: {d.get()}"
    assert kernel.blocked == ["10.8.1.7"], kernel.blocked
    assert kernel.forward == [rule], f"уборка тронула чужое правило или не сняла своё: {kernel.forward}"
    stray = [c for c in _dels(host) if "10.8.1.9/32" in c or "10.8.1.0/32" in c]
    assert stray == [], f"уборка пыталась снять чужое: {stray}"


@pytest.mark.parametrize("rule", OTHER_FORMS)
def test_only_rules_of_another_form_mean_nothing_to_adopt(tmp_path, rule):
    """Чужие правила одни — принимать нечего: набор не ставится, принятого нет."""
    host = FakeHost()
    kernel = _Kernel(host, forward=[rule])
    d = _drop(tmp_path, host)
    d.restore()
    assert d.get() == DropImage(0, ()), d.get()
    assert kernel.blocked is None and _loads(host) == [], host.commands()
    assert kernel.forward == [rule]


# ── прежние правила не читаются: не вечно ───────────────────────────────────
# iptables, который раз за разом не отдаёт цепочку (несовместимая таблица,
# нет модуля ядра), блокировки в неё поставить тоже не мог. Без предела каждая
# команда блокировок отказывала бы до перезапуска core — устройство нельзя было
# бы ни заблокировать, ни разблокировать.
_LOCKED = Done(4, "", "iptables v1.8.9 (legacy): can't initialize iptables table `filter'")


def _errors(caplog):
    return [r for r in caplog.records if r.levelno >= logging.ERROR and r.name == "awgbot.core"]


def test_four_failed_reads_refuse_and_the_fifth_gives_up_and_lets_the_command_through(core, caplog):
    """Четыре отказа чтения подряд — четыре отказанные команды, хост не тронут;
    пятый — принимать считается нечего (одна строка уровня ERROR), команда
    проходит со списком ровно из своих адресов. Прежние правила при этом не
    сняты: уборка тоже не смогла прочитать цепочку."""
    host, kernel, _, stub = core
    kernel.forward = list(LEGACY)
    host.on(IPT_LIST, _LOCKED)
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        for i in range(4):
            with pytest.raises(RemoteError) as ei:
                stub.drop_put(("10.8.1.20",), 1)
            assert ei.value.name == "failed" and ei.value.data.get("cmd") == "iptables", (i, ei.value)
        assert _loads(host) == [] and kernel.blocked is None, f"отказанная команда тронула ядро: {host.commands()}"
        assert _errors(caplog) == [], f"сдался раньше пятого отказа: {caplog.text}"
        assert stub.drop_put(("10.8.1.20",), 1) == Applied(True, 1), "пятый отказ не отпустил команду"
    assert len(_errors(caplog)) == 1, caplog.text
    assert "iptables" in _errors(caplog)[0].getMessage(), _errors(caplog)[0].getMessage()
    assert stub.drop_get() == DropImage(1, ("10.8.1.20",)), "в список попали адреса, которых команда не несла"
    assert kernel.blocked == ["10.8.1.20"], kernel.blocked
    assert kernel.forward == LEGACY, "правила сняты, хотя цепочка не читалась"


def test_a_busy_xtables_lock_never_counts_towards_giving_up(core, caplog):
    """Занятый замок xtables — не «iptables цепочку не отдаёт»: сколько бы раз
    подряд он ни был занят, принимать нечего core не решает — иначе исходный
    список остался бы пустым, а уборка сняла бы прежние правила блокировок."""
    host, kernel, _, stub = core
    kernel.forward = list(LEGACY)
    host.on(IPT_LIST, Done(4, "", "Another app is currently holding the xtables lock. Perhaps you want to use the -w option?"))
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        for i in range(drop_mod.ADOPT_TRIES + 2):
            with pytest.raises(RemoteError) as ei:
                stub.drop_put(("10.8.1.20",), 1)
            assert (ei.value.name, ei.value.data.get("why")) == ("busy", "xtables"), (i, ei.value)
    assert _errors(caplog) == [] and kernel.blocked is None, caplog.text
    host.on(IPT_LIST, kernel._ipt_list)
    with pytest.raises(RemoteError) as ei:
        stub.drop_put(("10.8.1.20",), 1)
    assert ei.value.name == "stale", ei.value
    assert stub.drop_get() == DropImage(1, ("10.8.1.7", "10.8.1.8")), "прежние правила не приняты исходным списком"


def test_iptables_waits_for_the_xtables_lock_less_than_its_own_deadline(core):
    """`-w` меньше срока программы: занятый замок приходит словами iptables, а
    не снятием по сроку."""
    host, kernel, _, stub = core
    kernel.forward = list(LEGACY)
    stub.drop_put(("10.8.1.7", "10.8.1.8"), 1)
    runs = [e for e in host.events if e.kind == "run" and e.argv[0] == "iptables"]
    assert runs and all(e.argv[1] == "-w" and float(e.argv[2]) < e.timeout for e in runs), runs


def test_failures_count_across_start_tick_and_commands(tmp_path, caplog):
    """Отказы считаются по всем входам: старт, два такта и команда — четыре,
    следующая команда — пятый, и она проходит. Отдельный счёт на каждый вход
    растянул бы тупик в разы."""
    host = FakeHost()
    kernel = _Kernel(host, forward=list(LEGACY))
    host.on(IPT_LIST, _LOCKED)
    d = _drop(tmp_path, host)
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        for step in (d.restore, d.check, d.check, lambda: d.put(("10.8.1.20",), 1)):
            with pytest.raises(ApiError):
                step()
        assert d.put(("10.8.1.20",), 1) == Applied(True, 1)
    assert len(_errors(caplog)) == 1, caplog.text
    assert d.get() == DropImage(1, ("10.8.1.20",))
    assert kernel.blocked == ["10.8.1.20"]


def test_a_successful_read_whose_set_failed_resets_the_count(core, caplog):
    """Счёт — отказов чтения ПОДРЯД: удачное чтение, за которым не встал набор
    (`nft` отказал), его обнуляет — iptables цепочку отдаёт, сдаваться рано.
    После него до сдачи снова пять отказов чтения, а не оставшиеся два."""
    host, kernel, _, stub = core
    kernel.forward = list(LEGACY)
    host.on(IPT_LIST, _LOCKED)
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        for _ in range(3):                                  # отказы 1–3
            with pytest.raises(RemoteError):
                stub.drop_put(("10.8.1.20",), 1)
        host.on(IPT_LIST, kernel._ipt_list)                 # чтение удалось…
        host.on(NFT_LOAD, Done(1, "", "Error: Could not process rule"))   # …а набор принятия не встал
        with pytest.raises(RemoteError) as ei:
            stub.drop_put(("10.8.1.20",), 1)
        assert ei.value.data.get("cmd") == "nft", ei.value
        host.on(NFT_LOAD, kernel._load)
        host.on(IPT_LIST, _LOCKED)
        for _ in range(drop_mod.ADOPT_TRIES - 1):           # счёт начат заново: отказы 1–4
            with pytest.raises(RemoteError):
                stub.drop_put(("10.8.1.20",), 1)
        assert not _errors(caplog), "сдались раньше пяти отказов подряд"
        assert stub.drop_put(("10.8.1.20",), 1) == Applied(True, 1), "пятый отказ подряд не отпустил команду"
    assert len(_errors(caplog)) == 1, caplog.text
    assert stub.drop_get() == DropImage(1, ("10.8.1.20",)), stub.drop_get()


def test_after_giving_up_the_sweep_keeps_trying_on_its_own(fresh):
    """Сдача касается только принятия: уборка прежних правил пробует каждым
    тактом, пока не прочитает цепочку, и тогда снимает их. Принятие при этом
    не возвращается — прежние адреса в список не добавляются."""
    host, kernel, built, stub = fresh
    kernel.forward = [*LEGACY, *FOREIGN]
    host.on(IPT_LIST, _LOCKED)
    for _ in range(4):
        with pytest.raises(RemoteError):
            stub.drop_put(("10.8.1.20",), 1)
    stub.drop_put(("10.8.1.20",), 1)
    stub.drop_put(("10.8.1.20", "10.8.1.21"), 2)
    built.check()                                            # уборка снова не прочитала — такт прошёл
    assert kernel.forward == [*LEGACY, *FOREIGN]
    host.on(IPT_LIST, kernel._ipt_list)
    assert stub.drop_put(("10.8.1.20", "10.8.1.21", "10.8.1.22"), 3) == Applied(True, 3)
    built.check()
    assert kernel.forward == FOREIGN, f"уборка после сдачи не сняла прежние правила: {kernel.forward}"
    assert stub.drop_get() == DropImage(3, ("10.8.1.20", "10.8.1.21", "10.8.1.22")), \
        "сдавшееся принятие вернулось и добавило прежние адреса"
    n = len(host.commands())
    built.check()
    assert IPT_LIST not in host.commands()[n:], "уборка, сделав дело, продолжает читать цепочку"


# ── уборка не держит команды ─────────────────────────────────────────────────
# На хосте с сотнями прежних блокировок уборка идёт минуты. Прежде она шла
# под общим замком и внутри команды: блокировка устройства вставала за ней и
# получала отказ по сроку — заблокированный продолжал ходить в сеть.
def test_a_block_command_passes_while_a_long_sweep_is_running(tmp_path):
    """Уборка идёт тактом и застряла на удалении правила — команда агента
    проходит, не дожидаясь её, и её список встаёт в ядро."""
    import threading
    _accepted(tmp_path, ["10.8.1.7"])
    host = FakeHost()
    kernel = _Kernel(host, forward=list(LEGACY), blocked=["10.8.1.7"])
    d = _drop(tmp_path, host)
    inside, release = threading.Event(), threading.Event()

    def slow_del(argv, stdin):
        inside.set()
        release.wait(10)
        return kernel._ipt_del(argv, stdin)

    host.on(("iptables", "-w", "2", "-D", "FORWARD"), slow_del)
    tick = threading.Thread(target=d.check, daemon=True)
    tick.start()
    assert inside.wait(5), "уборка не началась"
    done = []
    agent = threading.Thread(target=lambda: done.append(d.put(("10.8.1.7", "10.8.1.8"), 2)), daemon=True)
    agent.start()
    agent.join(3)
    try:
        assert not agent.is_alive(), "команда блокировки ждёт уборку прежних правил"
        assert done == [Applied(True, 2)], done
        assert kernel.blocked == ["10.8.1.7", "10.8.1.8"], kernel.blocked
    finally:
        release.set()
        tick.join(10)


def test_a_second_tick_during_a_running_sweep_does_not_start_another(tmp_path):
    """Уборка уже идёт (старт после сокета) — такт не начинает вторую: одно
    чтение цепочки, удаления не дублируются, такт сверяет набор и выходит."""
    import threading
    _accepted(tmp_path, ["10.8.1.7"])
    host = FakeHost()
    kernel = _Kernel(host, forward=["-A FORWARD -s 10.8.1.8/32 -j DROP"], blocked=["10.8.1.7"])
    d = _drop(tmp_path, host)
    inside, release = threading.Event(), threading.Event()

    def slow_del(argv, stdin):
        inside.set()
        release.wait(10)
        return kernel._ipt_del(argv, stdin)

    host.on(("iptables", "-w", "2", "-D", "FORWARD"), slow_del)
    d.restore()                                                 # старт поставил набор: без него уборка не идёт
    first = threading.Thread(target=d.settle, daemon=True)
    first.start()
    assert inside.wait(5), "уборка не началась"
    second = threading.Thread(target=d.check, daemon=True)
    second.start()
    second.join(3)
    try:
        assert not second.is_alive(), "такт ждёт идущую уборку"
    finally:
        release.set()
        first.join(10)
    assert _ipt(host).count(IPT_LIST) == 1, f"вторая уборка поверх идущей: {_ipt(host)}"
    assert kernel.forward == [], kernel.forward


def test_the_tick_does_not_sweep_while_the_set_is_not_standing(tmp_path):
    """Старт не поставил набор (nft не ответил), а принятый список есть. Такт
    не вправе снимать прежние правила раньше, чем набор встал: иначе, пока nft
    не отвечает, заблокированные устройства не закрыты ничем и ходят в сеть."""
    _accepted(tmp_path, ["10.8.1.7", "10.8.1.8"])
    host = FakeHost()
    kernel = _Kernel(host, forward=list(LEGACY))
    host.on(NFT_LOAD, ApiError("unavailable", {"cmd": "nft"}))
    host.on(NFT_LIST, ApiError("unavailable", {"cmd": "nft"}))
    d = _drop(tmp_path, host)
    with pytest.raises(ApiError):
        d.restore()
    with pytest.raises(ApiError):
        d.check()
    assert kernel.blocked is None, "набор встал — подмена nft не сработала"
    assert kernel.forward == LEGACY, f"прежние правила сняты, хотя набора в ядре нет: {_dels(host)}"

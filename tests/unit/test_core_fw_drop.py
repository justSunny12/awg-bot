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
IPT_LIST = ("iptables", "-w", "5", "-S", "FORWARD")


def _ipt_del(addr):
    return ("iptables", "-w", "5", "-D", "FORWARD", "-s", f"{addr}/32", "-j", "DROP")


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
        host.on(("iptables", "-w", "5", "-D", "FORWARD"), self._ipt_del)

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
    host, _, _, stub = core
    got = stub.drop_put(("10.8.1.7",), 1)
    assert got == Applied(True, 1), got
    assert host.commands()[0] == NFT_LOAD, host.commands()
    assert [c for c in host.commands() if c[0] == "nft"] == [NFT_LOAD], "набор ставится не одной операцией"
    ev = host.events[0]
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


def test_sweep_removes_only_legacy_drop_rules_after_the_set(core):
    """После набора — `iptables -S FORWARD` и снятие правил ровно формы
    `-s адрес/32 -j DROP` вместе с дублями; чужие правила остаются."""
    host, kernel, _, stub = core
    kernel.forward = [*LEGACY[:1], *FOREIGN[:3], *LEGACY[1:], *FOREIGN[3:]]
    stub.drop_put(("10.8.1.20",), 1)
    assert kernel.forward == FOREIGN, f"остались/сняты не те правила: {kernel.forward}"
    cmds = host.commands()
    assert cmds[0] == NFT_LOAD and cmds[1] == IPT_LIST, f"порядок: сначала набор, потом уборка: {cmds}"
    assert _ipt(host)[1:] == [_ipt_del("10.8.1.7"), _ipt_del("10.8.1.7"), _ipt_del("10.8.1.7"),
                              _ipt_del("10.8.1.8"), _ipt_del("10.8.1.8")], _ipt(host)


def test_sweep_runs_after_nft_by_the_event_log(core):
    host, kernel, _, stub = core
    kernel.forward = list(LEGACY)
    stub.drop_put(("10.8.1.7",), 1)
    first_ipt = next(i for i, c in enumerate(host.commands()) if c[0] == "iptables")
    first_nft = host.commands().index(NFT_LOAD)
    assert first_nft < first_ipt, f"уборка раньше набора — окно без блокировок: {host.commands()}"


def test_sweep_leaves_policy_and_foreign_rules_alone(core):
    host, kernel, _, stub = core
    kernel.forward = list(FOREIGN)
    stub.drop_put(("10.8.1.7",), 1)
    assert kernel.forward == FOREIGN
    assert _ipt(host) == [IPT_LIST], f"уборка трогала чужие правила: {_ipt(host)}"


def test_sweep_gives_up_after_32_deletions_of_one_address(core):
    """Правило, которое «снимается» без конца, — не больше 32 попыток, и уборка
    идёт дальше к следующему адресу."""
    host, kernel, _, stub = core
    kernel.forward = ["-A FORWARD -s 10.8.1.7/32 -j DROP", "-A FORWARD -s 10.8.1.8/32 -j DROP"]
    host.on(("iptables", "-w", "5", "-D", "FORWARD", "-s", "10.8.1.7/32"), Done(0, "", ""))
    stub.drop_put(("10.8.1.20",), 1)
    dels = _ipt(host)[1:]
    assert dels.count(_ipt_del("10.8.1.7")) == 32, len(dels)
    assert dels[-2:] == [_ipt_del("10.8.1.8")] * 2, dels[-3:]


def test_sweep_happens_once_per_object(core):
    host, kernel, _, stub = core
    kernel.forward = list(LEGACY)
    stub.drop_put(("10.8.1.7",), 1)
    kernel.forward = ["-A FORWARD -s 10.8.1.30/32 -j DROP"]
    stub.drop_put(("10.8.1.8",), 2)
    assert _ipt(host).count(IPT_LIST) == 1, _ipt(host)
    assert kernel.forward == ["-A FORWARD -s 10.8.1.30/32 -j DROP"]


def test_missing_iptables_is_quiet_and_not_retried(core, caplog):
    host, _, _, stub = core
    for prefix in (IPT_LIST, ("iptables", "-w", "5", "-D", "FORWARD")):     # правила ядра длиннее — перекрыть их
        host.on(prefix, ApiError("unavailable", {"cmd": "iptables"}))
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        assert stub.drop_put(("10.8.1.7",), 1) == Applied(True, 1)
        stub.drop_put(("10.8.1.8",), 2)
    assert _ipt(host) == [IPT_LIST], f"iptables нет — а уборка пробует снова: {_ipt(host)}"
    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == [], caplog.text


def test_locked_iptables_warns_succeeds_and_retries_on_next_put(core, caplog):
    host, kernel, _, stub = core
    kernel.forward = list(LEGACY)
    host.on(IPT_LIST, Done(4, "", "Another app is currently holding the xtables lock"))
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        assert stub.drop_put(("10.8.1.7",), 1) == Applied(True, 1), "отказ уборки сорвал команду"
    warn = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warn) == 1 and "iptables" in warn[0].getMessage(), caplog.text
    assert stub.drop_get() == DropImage(1, ("10.8.1.7",))
    host.on(IPT_LIST, kernel._ipt_list)
    stub.drop_put(("10.8.1.8",), 2)
    assert _ipt(host).count(IPT_LIST) == 2, f"уборка после отказа не повторилась: {_ipt(host)}"
    assert kernel.forward == [], kernel.forward


def test_locked_iptables_then_same_list_still_retries(core):
    host, kernel, _, stub = core
    kernel.forward = list(LEGACY)
    host.on(IPT_LIST, Done(4, "", "Another app is currently holding the xtables lock"))
    stub.drop_put(("10.8.1.7",), 1)
    host.on(IPT_LIST, kernel._ipt_list)
    assert stub.drop_put(("10.8.1.7",), 1) == Applied(False, 1)
    assert kernel.forward == [], "тот же список не повторил уборку после отказа"


def test_sweep_runs_on_unchanged_list_after_restart(tmp_path):
    """Обновление: набор уже стоял, принятый список тот же — хост не трогается,
    но прежние правила iptables этой жизнью процесса ещё не сняты."""
    _, _, _, stub = _again(tmp_path)
    stub.drop_put(("10.8.1.7",), 3)
    host, kernel, _, stub = _again(tmp_path)
    kernel.forward = list(LEGACY)
    assert stub.drop_put(("10.8.1.7",), 3) == Applied(False, 3)
    assert NFT_LOAD not in host.commands()
    assert kernel.forward == [], f"уборка не пошла при неизменном списке: {kernel.forward}"


def test_nft_failure_means_no_sweep(core):
    """Набор не встал — прежние правила iptables обязаны остаться."""
    host, kernel, _, stub = core
    kernel.forward = list(LEGACY)
    host.on(NFT_LOAD, Done(1, "", "Error: syntax"))
    with pytest.raises(RemoteError):
        stub.drop_put(("10.8.1.7",), 1)
    assert _ipt(host) == [], f"уборка при не вставшем наборе: {_ipt(host)}"
    assert kernel.forward == LEGACY


def test_stale_means_no_sweep(core):
    host, kernel, _, stub = core
    host.on(IPT_LIST, ApiError("failed", {"cmd": "iptables", "code": 4, "tail": "lock"}))
    stub.drop_put(("10.8.1.7",), 5)
    host.on(IPT_LIST, kernel._ipt_list)
    kernel.forward = list(LEGACY)
    with pytest.raises(RemoteError):
        stub.drop_put(("10.8.1.8",), 4)
    assert kernel.forward == LEGACY, "устаревшая команда сняла прежние правила"


# ── restore и check ──────────────────────────────────────────────────────────
def _drop(tmp_path, host):
    desired = Desired(tmp_path)
    desired.open()
    return Drop(host, desired)


def test_restore_installs_the_accepted_list_and_sweeps(tmp_path):
    host = FakeHost()
    _Kernel(host)
    _drop(tmp_path, host).put(("10.8.1.10", "10.8.1.9"), 7)
    host2 = FakeHost()
    kernel = _Kernel(host2, forward=list(LEGACY))
    _drop(tmp_path, host2).restore()
    assert _loads(host2) == [_text("10.8.1.9", "10.8.1.10")], "после перезапуска набор не тот"
    assert kernel.blocked == ["10.8.1.9", "10.8.1.10"]
    cmds = host2.commands()
    assert cmds[0] == NFT_LOAD and cmds[1] == IPT_LIST, cmds
    assert kernel.forward == [], "restore не убрал прежние правила"


def test_restore_of_empty_accepted_list_installs_an_empty_set(tmp_path):
    host = FakeHost()
    _Kernel(host)
    _drop(tmp_path, host).put((), 2)
    host2 = FakeHost()
    _Kernel(host2)
    _drop(tmp_path, host2).restore()
    assert _loads(host2) == [EMPTY_TEXT]


def test_restore_without_accepted_list_runs_nothing(tmp_path):
    host = FakeHost()
    _drop(tmp_path, host).restore()
    assert host.events == [], host.commands()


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


def _accepted(tmp_path, addrs, gen=1):
    host = FakeHost()
    _Kernel(host)
    _drop(tmp_path, host).put(tuple(addrs), gen)


def test_check_with_matching_kernel_is_one_read_and_nothing_else(tmp_path, caplog):
    _accepted(tmp_path, ["10.8.1.7", "10.8.1.9"])
    host = FakeHost()
    _Kernel(host, blocked=["10.8.1.9", "10.8.1.7"])
    with caplog.at_level(logging.WARNING, logger="awgbot.core"):
        _drop(tmp_path, host).check()
    assert host.commands() == [NFT_LIST], host.commands()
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
    assert host.commands() == [NFT_LIST, NFT_LOAD], host.commands()
    assert _loads(host) == [_text("10.8.1.7", "10.8.1.9")]
    assert kernel.blocked == ["10.8.1.7", "10.8.1.9"], kernel.blocked
    assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 1, caplog.text


def test_check_without_accepted_list_runs_nothing(tmp_path):
    host = FakeHost()
    _Kernel(host, blocked=["10.8.1.7"])
    _drop(tmp_path, host).check()
    assert host.events == [], host.commands()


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

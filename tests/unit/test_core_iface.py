"""Модуль core/iface: команда `show` — пиры интерфейса AWG со слов ядра.

Цена ошибки: по этому ответу агент считает «на связи» и трафик устройств.
Первая строка вывода (сам интерфейс), разобранная как пир, — лишнее
«устройство» с чужим ключом; пир, не подключавшийся ни разу, с рукопожатием
«0» как с моментом — «был на связи в 1970-м»; IPv6 или сеть с битами хоста в
разрешённых адресах — ответ, который провод не пропустит, и весь экран пиров
падает в `internal`. Общий ключ пира (второе поле вывода) — секрет туннеля:
попав в ответ, он уходит в журнал агента и дальше. Имя интерфейса уходит
аргументом команды: `--help` или `-x` вместо имени — чужая команда `awg`.
Программе — срок меньше класса операции: иначе отказ зависшей программы не
успевает уйти ответом и клиент видит голый `timeout`.
"""
import base64

import pytest

from awgbot.common import timeouts
from awgbot.core.iface import api as iface_api
from awgbot.core.os import awgdump as dump
from awgbot.core.iface.model import PeerState
from awgbot.core.iface.ops import READ_S
from awgbot.core.os.host import Done
from awgbot.proto import frame, hello
from awgbot.proto.client import remote
from awgbot.proto.dispatch import Session
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.frame import Meta, Request
from awgbot.proto.transport.inproc import InProc
from tests.corekit import FakeHost, core_over

pytestmark = pytest.mark.unit


def _key(i):
    return base64.b64encode(i.to_bytes(32, "big")).decode()


PSK = base64.b64encode(b"\xab" * 32).decode()         # общий ключ пира: в ответ не попадает никогда
IFACE_LINE = "\t".join([_key(9000), _key(9001), "51820", "off"])


def _full(pub, *, psk=PSK, endpoint="203.0.113.5:40000", allowed="10.8.1.2/32", hs="1762400000",
          rx="1234", tx="5678", keep="25"):
    return "\t".join([pub, psk, endpoint, allowed, hs, rx, tx, keep])


def _short(pub, *, psk=PSK, allowed="10.8.1.4/32", keep="off"):
    return "\t".join([pub, psk, "(none)", allowed, keep])


def _out(*peers):
    return "\n".join([IFACE_LINE, *peers]) + "\n"


# ── разбор ───────────────────────────────────────────────────────────────────
def test_full_and_short_peer_lines():
    a, b = _key(1), _key(2)
    got = dump.parse(_out(_full(a), _short(b)))
    assert got == (
        PeerState(pub=a, endpoint="203.0.113.5:40000", allowed=("10.8.1.2/32",), handshake=1762400000,
                  rx=1234, tx=5678, keepalive=25),
        PeerState(pub=b, endpoint=None, allowed=("10.8.1.4/32",), handshake=None, rx=0, tx=0, keepalive=None),
    ), got


def test_interface_line_is_not_a_peer():
    """Первая строка — сам интерфейс: её ключ не становится пиром."""
    got = dump.parse(_out(_full(_key(1))))
    assert [p.pub for p in got] == [_key(1)], "строка интерфейса разобрана как пир"
    assert _key(9000) not in repr(got) and _key(9001) not in repr(got)


@pytest.mark.parametrize("text", ["", "\n", "   \n\n", IFACE_LINE, IFACE_LINE + "\n", IFACE_LINE + "\n\n"])
def test_empty_output_and_interface_only_give_no_peers(text):
    assert dump.parse(text) == ()


@pytest.mark.parametrize("field, want", [
    ("(none)", ()),
    ("10.8.1.2/32,10.8.1.3/32", ("10.8.1.2/32", "10.8.1.3/32")),
    ("10.8.1.2/32, 192.168.10.0/24", ("10.8.1.2/32", "192.168.10.0/24")),
    ("10.8.1.2/32,fd00::2/128", ("10.8.1.2/32",)),
    ("fd00::2/128", ()),
    ("garbage,10.8.1.2/32,10.8.1.x/32", ("10.8.1.2/32",)),
    ("10.8.1.2/24", ()),                                      # биты хоста: провод такую сеть не пропустит
    ("10.8.1.2/24,10.8.2.0/24", ("10.8.2.0/24",)),
])
def test_allowed_addresses_keep_only_clean_ipv4_networks(field, want):
    """В разрешённых адресах остаются только IPv4-сети без битов хоста: всё
    прочее провод не пропустит, и одна такая строка сломала бы весь ответ."""
    got = dump.parse(_out(_full(_key(1), allowed=field)))
    assert got[0].allowed == want, f"{field!r}: {got[0].allowed}"


def test_zero_handshake_means_never():
    """Рукопожатие «0» — «не было», а не момент 1970 года."""
    assert dump.parse(_out(_full(_key(1), hs="0")))[0].handshake is None


@pytest.mark.parametrize("line, want", [
    (_full(_key(1), keep="off"), None),
    (_full(_key(1), keep="25"), 25),
    (_full(_key(1), keep="0"), None),
    (_short(_key(1), keep="off"), None),
    (_short(_key(1), keep="15"), 15),
])
def test_keepalive_off_is_none_and_number_is_number(line, want):
    assert dump.parse(_out(line))[0].keepalive == want


@pytest.mark.parametrize("rx, tx", [("x", "5"), ("-5", "5"), ("", "5"), ("٣", "5"), ("5", "1.5")])
def test_non_numeric_counters_are_zero(rx, tx):
    """Нечисловой счётчик — 0, а не падение разбора всего вывода (в том числе
    цифры не ASCII, которые `int()` принял бы)."""
    p = dump.parse(_out(_full(_key(1), rx=rx, tx=tx)))[0]
    assert (p.rx, p.tx) == (int(rx) if rx.isascii() and rx.isdigit() else 0,
                            int(tx) if tx.isascii() and tx.isdigit() else 0), p


def test_line_shorter_than_four_fields_is_skipped_and_the_rest_kept():
    broken = "\t".join([_key(5), PSK, "(none)"])
    got = dump.parse(_out(_full(_key(1)), broken, _short(_key(2))))
    assert [p.pub for p in got] == [_key(1), _key(2)], got


def test_shared_key_never_reaches_the_result():
    """Общий ключ пира — ни в одном поле, ни в каком виде."""
    got = dump.parse(_out(_full(_key(1)), _short(_key(2))))
    text = repr(got)
    assert PSK not in text, "общий ключ пира попал в результат разбора"
    assert base64.b64decode(PSK).hex() not in text


# ── сквозной путь: клиент → core → хост ──────────────────────────────────────
@pytest.fixture
def core():
    """Исполнитель core над подставным хостом и клиент класса `agent`."""
    host = FakeHost()
    ip = InProc(core_over(host).dispatcher, client="agent", part="agent", via="core")
    ip.hello()
    return host, ip, remote(iface_api.Api, "iface", ip)


def test_show_runs_exactly_one_awg_command_with_short_deadline(core):
    """Ровно одна команда `awg show <имя> dump` — без ввода, без своего
    окружения, со сроком меньше класса чтения; файлов модуль не трогает."""
    host, _, stub = core
    _with_conf(host)
    host.on(("awg", "show"), Done(0, _out(_full(_key(1))), ""))
    stub.show("awg0")
    assert host.commands() == [("awg", "show", "awg0", "dump")], host.commands()
    ev = host.events[0]
    assert ev.stdin is None and ev.env == {}, ev
    assert 0 < ev.timeout < timeouts.CLASS_MS["read"] / 1000, \
        f"срок программы {ev.timeout} с — не меньше класса чтения: отказ не успеет уйти ответом"
    assert ev.timeout == READ_S
    assert host.kinds() == ["run"], "модуль чтения изменил файлы хоста"


def test_show_through_the_wire_returns_typed_peers(core):
    host, _, stub = core
    _with_conf(host)
    host.on(("awg", "show"), Done(0, _out(_full(_key(1), allowed="10.8.1.2/32,10.8.1.3/32"), _short(_key(2))), ""))
    got = stub.show("awg0")
    assert type(got) is tuple and all(type(p) is PeerState for p in got), got
    a, b = got
    assert (a.pub, a.endpoint, a.allowed, a.handshake, a.rx, a.tx, a.keepalive) == \
        (_key(1), "203.0.113.5:40000", ("10.8.1.2/32", "10.8.1.3/32"), 1762400000, 1234, 5678, 25)
    assert type(a.allowed) is tuple and type(a.handshake) is int
    assert (b.endpoint, b.handshake, b.rx, b.tx, b.keepalive) == (None, None, 0, 0, None)


def test_shared_key_is_not_on_the_wire(core):
    """Общий ключ не попадает ни в ответ клиенту, ни в строку провода."""
    host, _, stub = core
    _with_conf(host)
    host.on(("awg", "show"), Done(0, _out(_full(_key(1)), _short(_key(2))), ""))
    assert PSK not in repr(stub.show("awg0"))
    d = core_over(host).dispatcher
    s = Session("agent")
    resp, _ = d.handle(s, Request("hello", hello.request_params("agent"), Meta(), 0))
    assert resp.error is None, resp.error
    resp, _ = d.handle(s, Request("iface.show", {"iface": "awg0"}, Meta(), 1))
    assert resp.error is None, resp.error
    line = frame.dump(resp.to_wire()).decode()
    assert _key(1) in line and PSK not in line, "общий ключ пира — в строке провода"


@pytest.mark.parametrize("name", ["--help", "-x", "", "a" * 16, "awg 0", "awg/0"])
def test_bad_interface_name_never_reaches_the_host(core, name):
    """Имя не по форме — ошибка у заглушки (`ValueError`), у сырого вызова —
    `invalid`; на хост не уходит ничего."""
    host, ip, stub = core
    with pytest.raises(ValueError):
        stub.show(name)
    with pytest.raises(RemoteError) as ei:
        ip.call("iface.show", {"iface": name})
    assert ei.value.name == "invalid", ei.value
    assert host.events == [], f"{name!r} дошло до хоста: {host.commands()}"


def test_program_failure_reaches_the_client_with_code_and_tail(core):
    host, _, stub = core
    _with_conf(host, "awg9")
    host.on(("awg", "show"), Done(1, "", "Unable to access interface: No such device"))
    with pytest.raises(RemoteError) as ei:
        stub.show("awg9")
    assert (ei.value.name, ei.value.via) == ("failed", "core")
    assert ei.value.data == {"cmd": "awg", "code": 1, "tail": "Unable to access interface: No such device"}, \
        ei.value.data


def test_program_timeout_reaches_the_client_as_failed(core):
    host, _, stub = core
    _with_conf(host)
    host.on(("awg", "show"), ApiError("failed", {"cmd": "awg", "why": "timeout", "tail": ""}))
    with pytest.raises(RemoteError) as ei:
        stub.show("awg0")
    assert ei.value.name == "failed" and ei.value.data.get("why") == "timeout", ei.value


def test_missing_program_is_unavailable(core):
    host, _, stub = core
    _with_conf(host)
    host.on(("awg", "show"), ApiError("unavailable", {"cmd": "awg"}))
    with pytest.raises(RemoteError) as ei:
        stub.show("awg0")
    assert (ei.value.name, ei.value.data) == ("unavailable", {"cmd": "awg"}), ei.value


@pytest.mark.parametrize("pub", ["garbage", "", _key(1)[:-4], "!" * 44])
def test_malformed_peer_key_from_the_kernel_is_internal_not_garbage(core, pub):
    """Ключ пира не по форме в выводе ядра — `internal{why: result_signature}`,
    а не мусор, который агент записал бы как ключ устройства."""
    host, _, stub = core
    _with_conf(host)
    host.on(("awg", "show"), Done(0, _out(_full(pub)), ""))
    with pytest.raises(RemoteError) as ei:
        stub.show("awg0")
    assert ei.value.name == "internal" and ei.value.data.get("why") == "result_signature", ei.value


def test_thousand_peers_parse_and_fit_one_wire_line(core):
    """Тысяча пиров — разбирается и укладывается в строку провода."""
    host, _, stub = core
    _with_conf(host)
    lines = [_full(_key(i + 1), endpoint=f"203.0.113.{i % 250 + 1}:{40000 + i}",
                   allowed=f"10.8.{i // 250}.{i % 250 + 1}/32", rx=str(i * 1000), tx=str(i * 7))
             for i in range(1000)]
    host.on(("awg", "show"), Done(0, _out(*lines), ""))
    got = stub.show("awg0")
    assert len(got) == 1000 and len({p.pub for p in got}) == 1000
    assert got[999].allowed == ("10.8.3.250/32",) and got[999].rx == 999_000
    resp, _ = _raw_show(host)
    assert len(frame.dump(resp.to_wire())) < frame.MAX_LINE


def _raw_show(host):
    d = core_over(host).dispatcher
    s = Session("agent")
    d.handle(s, Request("hello", hello.request_params("agent"), Meta(), 0))
    return d.handle(s, Request("iface.show", {"iface": "awg0"}, Meta(), 1))



# ── вывод `awg show dump` несёт ключи: в отказ он не идёт ────────────────────
# Первая строка вывода — закрытый ключ интерфейса, у пиров — общие ключи. Отказ
# уходит клиенту, в его журнал и дальше в чат администратора: ключ в нём — сервер,
# за который выдаёт себя любой.
PRIV = _key(9000)                                     # первое поле строки интерфейса в выводе


def _with_conf(host, iface="awg0"):
    """Конфиг интерфейса на хосте: `show` спрашивает только интерфейс, чей
    конфиг у core есть."""
    from awgbot.core.iface.ops import AWG_DIR
    from tests.corekit import File
    host.files[f"{AWG_DIR}/{iface}.conf"] = File(b"[Interface]\n", 0o600)


def test_show_failure_with_the_dump_on_stdout_carries_no_key(core):
    """Программа напечатала дамп и вернула не 0 с пустым потоком ошибок —
    прежде хвостом отказа становился обычный вывод, то есть закрытый ключ."""
    host, _, stub = core
    _with_conf(host)
    host.on(("awg", "show"), Done(1, _out(_full(_key(1))), ""))
    with pytest.raises(RemoteError) as ei:
        stub.show("awg0")
    text = repr(ei.value.data) + str(ei.value)
    assert PRIV not in text and PSK not in text, f"ключ в отказе: {ei.value.data!r}"
    assert ei.value.name == "failed" and ei.value.data.get("cmd") == "awg" and ei.value.data.get("code") == 1, \
        ei.value


def test_show_failure_with_a_key_in_stderr_is_scrubbed(core):
    host, _, stub = core
    _with_conf(host)
    host.on(("awg", "show"), Done(1, "", f"Line unrecognized: `{PRIV}'"))
    with pytest.raises(RemoteError) as ei:
        stub.show("awg0")
    assert PRIV not in repr(ei.value.data), ei.value.data
    assert ei.value.data.get("tail") == "Line unrecognized: `<key>'", ei.value.data


def test_show_timeout_with_the_dump_in_the_host_tail_carries_no_tail(core):
    """Хвост собрал сам хост (программа не уложилась в срок) — обычный вывод,
    обрезанный где придётся: в отказ он не идёт вовсе."""
    host, _, stub = core
    _with_conf(host)
    host.on(("awg", "show"), ApiError("failed", {"cmd": "awg", "why": "timeout", "tail": _out(_full(_key(1)))}))
    with pytest.raises(RemoteError) as ei:
        stub.show("awg0")
    assert ei.value.data == {"cmd": "awg", "why": "timeout"}, ei.value.data


@pytest.mark.parametrize("name", ["all", "interfaces"])
def test_show_of_the_words_all_and_interfaces_never_reaches_the_program(core, name):
    """`all` и `interfaces` по форме — имена интерфейса, а `awg show` они
    значат «все интерфейсы хоста» вместе с их закрытыми ключами —
    `invalid{iface: unknown}`, и программа не зовётся."""
    host, _, stub = core
    with pytest.raises(RemoteError) as ei:
        stub.show(name)
    assert (ei.value.name, ei.value.data) == ("invalid", {"path": "iface", "why": "unknown"}), ei.value
    assert host.commands() == [], host.commands()


def test_show_needs_no_config_on_disk_and_a_missing_interface_is_failed(core):
    """Состояние ядра читается и без конфига у core: линк к резерву и интерфейсы,
    поднятые скриптами шлюза, держат конфиг не в каталоге AWG (стенд: интерфейс
    из `ip link add … type amneziawg`). Интерфейса в ядре нет — `failed` без
    ключей, не `invalid`."""
    host, _, stub = core
    host.on(("awg", "show", "awg9", "dump"), Done(1, "", "Unable to access interface: No such device\n"))
    with pytest.raises(RemoteError) as ei:
        stub.show("awg9")
    assert (ei.value.name, ei.value.data.get("cmd")) == ("failed", "awg"), ei.value
    assert host.commands() == [("awg", "show", "awg9", "dump")], host.commands()

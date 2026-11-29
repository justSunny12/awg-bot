"""Запись A у авторитетного сервера зоны: поход «серверы имён зоны → их адреса → запрос A», отказы кодами, срок.

Цена ошибки: после смены записи вызывающий читает кэш резолвера и считает запись прежней; оборванный или чужой
ответ роняет такт исключением разбора; псевдоним читается как «записи нет»; поход при молчащих серверах висит
минутами (серверов имён × адресов × срок запроса).
"""
from __future__ import annotations

import struct
import threading

import pytest

from awgbot.common import dnsauth

QID = 0x1234


def _name(text: str) -> bytes:
    return b"".join(bytes([len(p)]) + p.encode() for p in text.strip(".").split(".")) + b"\x00"


def _reply(name: str, qtype: int, records: list[tuple[str, int, int, bytes]], *, rcode: int = 0, qid: int = QID,
           authority: int = 0) -> bytes:
    """Ответ: шапка, вопрос, записи (имя, тип, срок, данные); последние `authority` записей — раздел authority."""
    head = struct.pack(">HHHHHH", qid, 0x8180 | rcode, 1, len(records) - authority, authority, 0)
    body = _name(name) + struct.pack(">HH", qtype, 1)
    for rname, rtype, ttl, rdata in records:
        body += _name(rname) + struct.pack(">HHIH", rtype, 1, ttl, len(rdata)) + rdata
    return head + body


def _ip(text: str) -> bytes:
    return bytes(int(p) for p in text.split("."))


class Net:
    """Подставная сеть: `replies[(сервер, имя, тип)]` — ответ (байты, исключение или функция от пакета); имена
    серверов — `hosts`; системные резолверы — `system`. Вызовы — `asked`."""

    def __init__(self) -> None:
        self.system = ["192.0.2.53"]
        self.hosts: dict[str, list[str]] = {}
        self.replies: dict[tuple[str, str, int], object] = {}
        self.asked: list[tuple[str, str, int]] = []
        self.timeouts: list[float] = []

    def ask(self, server: str, packet: bytes, timeout: float) -> bytes:
        name, off = dnsauth.read_name(packet, 12)
        qtype = struct.unpack(">H", packet[off:off + 2])[0]
        self.asked.append((server, name, qtype))
        self.timeouts.append(timeout)
        got = self.replies.get((server, name, qtype))
        if got is None:
            raise OSError("DUMMY: timed out")
        if isinstance(got, BaseException):
            raise got
        qid = struct.unpack(">H", packet[:2])[0]
        return got(qid) if callable(got) else bytes(got)   # type: ignore[arg-type]

    def lookup(self, name: str, timeout: float) -> list[str]:
        return list(self.hosts.get(name, []))

    def resolvers(self) -> list[str]:
        return list(self.system)


def _zone(net: Net, zone: str = "example.org", ns: str = "ns1.example.net", addr: str = "198.51.100.53") -> None:
    net.replies[("192.0.2.53", zone, 2)] = lambda qid: _reply(zone, 2, [(zone, 2, 3600, _name(ns))], qid=qid)
    net.hosts[ns] = [addr]


def _a(net: Net, name: str, addrs: list[tuple[str, int]], server: str = "198.51.100.53") -> None:
    net.replies[(server, name, 1)] = lambda qid: _reply(name, 1, [(name, 1, ttl, _ip(a)) for a, ttl in addrs], qid=qid)


def test_the_record_is_read_at_the_zone_server_with_the_smallest_ttl():
    net = Net()
    _zone(net)
    _a(net, "vpn.example.org", [("203.0.113.9", 300), ("203.0.113.5", 120)])
    assert dnsauth.authoritative(net, "vpn.example.org") == (("203.0.113.5", "203.0.113.9"), 120)
    assert ("198.51.100.53", "vpn.example.org", 1) in net.asked, "запись читана не у сервера зоны"


def test_the_zone_is_found_by_shortening_the_name():
    """У `vpn.example.org` своей зоны нет (резолвер ответил без NS) — серверы имён берутся у `example.org`."""
    net = Net()
    net.replies[("192.0.2.53", "vpn.example.org", 2)] = lambda qid: _reply("vpn.example.org", 2, [], qid=qid)
    _zone(net)
    _a(net, "vpn.example.org", [("203.0.113.5", 60)])
    assert dnsauth.authoritative(net, "vpn.example.org")[0] == ("203.0.113.5",)
    assert [q for q in net.asked if q[2] == 2] == [("192.0.2.53", "vpn.example.org", 2), ("192.0.2.53", "example.org", 2)]


def test_no_record_is_an_empty_answer_with_zero_ttl():
    net = Net()
    _zone(net)
    net.replies[("198.51.100.53", "vpn.example.org", 1)] = lambda qid: _reply("vpn.example.org", 1, [], rcode=3, qid=qid)
    assert dnsauth.authoritative(net, "vpn.example.org") == ((), 0)


def test_an_alias_without_an_address_is_refused_not_read_as_no_record():
    net = Net()
    _zone(net)
    net.replies[("198.51.100.53", "vpn.example.org", 1)] = lambda qid: _reply(
        "vpn.example.org", 1, [("vpn.example.org", 5, 300, _name("other.example.net"))], qid=qid)
    with pytest.raises(dnsauth.DnsFault) as e:
        dnsauth.authoritative(net, "vpn.example.org")
    assert e.value.code == "cname"


@pytest.mark.parametrize(("reply", "code"), [
    (None, "silent"),
    (lambda qid: _reply("vpn.example.org", 1, [], qid=qid ^ 1), "stranger"),
    (lambda qid: _reply("vpn.example.org", 1, [], rcode=2, qid=qid), "rcode"),
    (lambda qid: _reply("vpn.example.org", 1, [("vpn.example.org", 1, 60, _ip("203.0.113.5"))], qid=qid)[:-3], "cut"),
    (lambda qid: b"\x00" * 5, "stranger"),
])
def test_a_bad_answer_of_the_zone_server_is_a_fault_by_code(reply, code):
    net = Net()
    _zone(net)
    if reply is not None:
        net.replies[("198.51.100.53", "vpn.example.org", 1)] = reply
    with pytest.raises(dnsauth.DnsFault) as e:
        dnsauth.authoritative(net, "vpn.example.org")
    assert e.value.code == code


def test_the_second_server_answers_when_the_first_is_silent():
    net = Net()
    _zone(net)
    net.hosts["ns1.example.net"] = ["198.51.100.53", "198.51.100.54"]
    _a(net, "vpn.example.org", [("203.0.113.5", 60)], server="198.51.100.54")
    assert dnsauth.authoritative(net, "vpn.example.org")[0] == ("203.0.113.5",)


@pytest.mark.parametrize(("system", "code"), [([], "no_resolver"), (["192.0.2.53"], "no_zone")])
def test_without_resolvers_or_a_zone_the_fault_names_it(system, code):
    net = Net()
    net.system = system
    with pytest.raises(dnsauth.DnsFault) as e:
        dnsauth.authoritative(net, "vpn.example.org")
    assert e.value.code == code


@pytest.mark.parametrize("name", ["", ".", "a" * 64 + ".example.org", "x." * 130 + "org"])
def test_a_name_out_of_shape_is_refused_before_the_network(name):
    net = Net()
    with pytest.raises(dnsauth.DnsFault) as e:
        dnsauth.authoritative(net, name)
    assert e.value.code == "name" and net.asked == []


def test_the_whole_trip_fits_the_budget():
    """Серверы молчат: поход кончается общим сроком по монотонным часам, а не произведением сроков запросов."""
    net = Net()
    net.system = ["192.0.2.53", "192.0.2.54", "192.0.2.55"]
    now = [0.0]
    real_ask = net.ask

    def slow(server: str, packet: bytes, timeout: float) -> bytes:
        now[0] += timeout                                # каждый запрос съедает свой срок целиком
        return real_ask(server, packet, timeout)
    net.ask = slow                                       # type: ignore[method-assign]
    with pytest.raises(dnsauth.DnsFault) as e:
        dnsauth.authoritative(net, "a.b.c.d.e.example.org", monotonic=lambda: now[0])
    assert e.value.code == "silent"
    assert now[0] <= dnsauth.BUDGET_S, f"поход шёл {now[0]} с"
    assert all(0 < t <= dnsauth.TIMEOUT for t in net.timeouts)


def test_names_gives_none_and_keeps_the_fault():
    net = Net()
    names = dnsauth.Names(net)
    assert names.authoritative("vpn.example.org") is None and names.fault is not None and names.fault.code == "no_zone"
    _zone(net)
    _a(net, "vpn.example.org", [("203.0.113.5", 60)])
    assert names.authoritative("vpn.example.org") == (("203.0.113.5",), 60) and names.fault is None


def test_resolve4_takes_an_address_as_it_is_and_a_name_from_the_system_resolver():
    net = Net()
    net.hosts["vpn.example.org"] = ["203.0.113.5", "203.0.113.9"]
    assert dnsauth.resolve4(net, "203.0.113.77") == "203.0.113.77"
    assert dnsauth.resolve4(net, "vpn.example.org") == "203.0.113.5"
    assert dnsauth.resolve4(net, "nope.example.org") == ""


def test_a_compressed_name_in_the_ns_answer_is_read():
    """Имя сервера имён в данных записи сжато указателем в ответ."""
    net = Net()

    def reply(qid: int) -> bytes:
        head = struct.pack(">HHHHHH", qid, 0x8180, 1, 1, 0, 0)
        question = _name("example.org") + struct.pack(">HH", 2, 1)
        rdata = b"\x03ns1" + struct.pack(">H", 0xC000 | 12)          # ns1.<указатель на example.org>
        record = struct.pack(">H", 0xC000 | 12) + struct.pack(">HHIH", 2, 1, 3600, len(rdata)) + rdata
        return head + question + record
    net.replies[("192.0.2.53", "example.org", 2)] = reply
    net.hosts["ns1.example.org"] = ["198.51.100.53"]
    _a(net, "example.org", [("203.0.113.5", 60)])
    assert dnsauth.authoritative(net, "example.org")[0] == ("203.0.113.5",)


# ── `Names.read`: итог значением вызова, срок вызывающего ────────────────────
def _slow(net: Net, now: list[float]) -> None:
    real_ask = net.ask

    def slow(server: str, packet: bytes, timeout: float) -> bytes:
        now[0] += timeout                                # каждый запрос съедает свой срок целиком
        return real_ask(server, packet, timeout)
    net.ask = slow                                       # type: ignore[method-assign]


def test_names_read_gives_the_record_or_the_fault_and_leaves_the_shared_field_alone():
    net = Net()
    names = dnsauth.Names(net)
    with pytest.raises(dnsauth.DnsFault) as e:
        names.read("vpn.example.org")
    assert e.value.code == "no_zone"
    assert names.fault is None, "`read` положил причину в общее поле — соседний поток прочёл бы чужую"
    _zone(net)
    _a(net, "vpn.example.org", [("203.0.113.9", 300), ("203.0.113.5", 120)])
    assert names.read("vpn.example.org") == (("203.0.113.5", "203.0.113.9"), 120)


def test_names_read_narrows_the_trip_to_the_budget_of_the_caller():
    net = Net()
    net.system = ["192.0.2.53", "192.0.2.54", "192.0.2.55"]
    now = [0.0]
    _slow(net, now)
    names = dnsauth.Names(net, monotonic=lambda: now[0])
    with pytest.raises(dnsauth.DnsFault) as e:
        names.read("a.b.c.d.e.example.org", budget_s=4)
    assert e.value.code == "silent"
    assert now[0] <= 4, f"поход шёл {now[0]} с при сроке вызывающего 4 с"


def test_names_read_does_not_stretch_the_trip_beyond_the_common_budget():
    net = Net()
    net.system = ["192.0.2.53", "192.0.2.54", "192.0.2.55"]
    now = [0.0]
    _slow(net, now)
    names = dnsauth.Names(net, monotonic=lambda: now[0])
    with pytest.raises(dnsauth.DnsFault):
        names.read("a.b.c.d.e.example.org", budget_s=60)
    assert now[0] <= dnsauth.BUDGET_S, f"поход шёл {now[0]} с — дольше общего срока"


def test_names_read_from_two_threads_gives_each_its_own_outcome():
    """Поток A ждёт ответа сервера имён, пока поток B получает отказ: A получает свою запись, B — свой отказ."""
    net = Net()
    _zone(net)
    b_done = threading.Event()

    def held(qid: int) -> bytes:
        assert b_done.wait(5), "поток B не закончил"
        return _reply("vpn.example.org", 1, [("vpn.example.org", 1, 60, _ip("203.0.113.5"))], qid=qid)
    net.replies[("198.51.100.53", "vpn.example.org", 1)] = held
    names = dnsauth.Names(net)
    got: dict[str, object] = {}

    def a() -> None:
        got["a"] = names.read("vpn.example.org")

    def b() -> None:
        try:
            names.read("nowhere.example.com")
        except dnsauth.DnsFault as e:
            got["b"] = e.code
        finally:
            b_done.set()
    ta, tb = threading.Thread(target=a), threading.Thread(target=b)
    ta.start()
    tb.start()
    ta.join(5)
    tb.join(5)
    assert got == {"a": (("203.0.113.5",), 60), "b": "no_zone"}, got


def test_a_lookup_fault_other_than_the_system_one_comes_out_as_it_is(monkeypatch):
    def broken(*a, **kw):
        raise ValueError("DUMMY")
    monkeypatch.setattr(dnsauth.socket, "getaddrinfo", broken)
    with pytest.raises(ValueError, match="DUMMY"):
        dnsauth.SystemNet().lookup("localhost", 3.0)

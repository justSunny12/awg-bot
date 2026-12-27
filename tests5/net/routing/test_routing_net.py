"""Запрос досева к своему резолверу (`_net.Web.ask`): что уходит в сеть и какой ответ считается «адреса есть».

Ответчик — датаграммный сокет на петле (127.0.0.1, свободный порт), порт запроса подменяется на его; ответы собраны
побайтно: разбор в продукте рукописный, а байты приходят из сети.

Цена ошибки: запись A не узнаётся — досев молча считает имена пустыми, и российские адреса идут мимо шлюза; чужой пакет
принят за свой — «адреса есть» там, где резолвер не ответил; битый ответ роняет задачу досева вместо одного имени.
"""
from __future__ import annotations

import socket
import struct
import threading
from typing import Callable

import pytest

from awgbot.agent.routing import _net

LOOP = "127.0.0.1"
NAME = "www.example.org"
LONG = 5.0                                         # с — срок, когда ответ будет (не должен истечь)
SHORT = 0.1                                        # с — срок, когда ответа заведомо не будет (наименьший у запроса)
A, CNAME, TXT, AAAA = 1, 5, 16, 28
NOERROR, FORMERR, SERVFAIL, NXDOMAIN, NOTIMP, REFUSED = range(6)
HEAD = 12                                          # байт заголовка DNS
ADDR = socket.inet_aton("192.0.2.7")
TO_QUESTION = b"\xc0\x0c"                          # сжатое имя: указатель на имя вопроса (сразу за заголовком)

Answer = Callable[[bytes], bytes]


def wire_name(name: str) -> bytes:
    return b"".join(bytes([len(p)]) + p.encode() for p in name.split(".")) + b"\x00"


def rr(rtype: int, rdata: bytes, name: bytes = TO_QUESTION) -> bytes:
    return name + struct.pack(">HHIH", rtype, 1, 60, len(rdata)) + rdata


def reply(*records: bytes, code: int = NOERROR, flags: int = 0x81, flip: int = 0, qd: int = 1,
          an: int | None = None) -> Answer:
    """Ответ на запрос: его номер (`flip` — испорченный), флаги, код, вопрос как есть и записи `records`; `qd`, `an` —
    числа вопросов и записей в заголовке."""
    def build(query: bytes) -> bytes:
        head = bytes([query[0] ^ flip, query[1], flags, 0x80 | code])
        count = len(records) if an is None else an
        return head + struct.pack(">HHHH", qd, count, 0, 0) + query[HEAD:] + b"".join(records)
    return build


class Responder:
    """Ответчик на петле: на каждый запрос — очередной ответ из плана."""

    def __init__(self, plan: tuple[Answer, ...]) -> None:
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind((LOOP, 0))
        self.sock.settimeout(30)
        self.plan = plan
        self.got: list[bytes] = []
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self) -> None:
        for step in self.plan:
            try:
                query, peer = self.sock.recvfrom(512)
                self.got.append(query)
                self.sock.sendto(step(query), peer)
            except OSError:
                return


@pytest.fixture
def dns(monkeypatch):
    made: list[Responder] = []

    def _make(*plan: Answer) -> Responder:
        r = Responder(plan)
        monkeypatch.setattr(_net, "DNS_PORT", r.sock.getsockname()[1])
        made.append(r)
        return r
    yield _make
    for r in made:
        r.sock.close()


def ask(name: str = NAME, timeout: float = LONG) -> bool:
    return _net.Web().ask(LOOP, name, timeout)


# ── запрос ───────────────────────────────────────────────────────────────────

def test_the_query_is_one_recursive_question_for_an_address(dns):
    r = dns(reply(rr(A, ADDR)))
    assert ask() is True
    query, = r.got
    assert struct.unpack(">HHHHH", query[2:HEAD]) == (0x0100, 1, 0, 0, 0), "не один вопрос с просьбой о рекурсии"
    assert query[HEAD:] == wire_name(NAME) + struct.pack(">HH", A, 1)


def test_a_name_not_in_ascii_is_not_sent(dns):
    r = dns()
    assert ask("пример.example.org") is False
    r.sock.setblocking(False)
    with pytest.raises(BlockingIOError):
        r.sock.recv(512)


def test_silence_is_no_addresses(dns):
    """Сокет есть, ответа нет: срок запроса вышел — «адресов нет», без исключения."""
    dns()
    assert ask(timeout=SHORT) is False


# ── ответ ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("records", [
    (rr(A, ADDR),),
    (rr(A, ADDR, wire_name(NAME)),),
    (rr(A, ADDR, b"\x03cdn" + TO_QUESTION),),
    (rr(CNAME, b"\x03cdn" + TO_QUESTION), rr(A, ADDR, b"\x03cdn" + TO_QUESTION)),
    (rr(CNAME, wire_name("cdn.example.net")), rr(A, ADDR, wire_name("cdn.example.net"))),
], ids=["pointer", "whole_name", "labels_then_pointer", "alias_pointer", "alias_whole"])
def test_an_address_in_the_answer_is_seen(dns, records):
    dns(reply(*records))
    assert ask() is True, "запись A в ответе не узнана"


@pytest.mark.parametrize("records", [
    (),
    (rr(AAAA, b"\x20\x01" + b"\x00" * 14),),
    (rr(CNAME, wire_name("cdn.example.net")),),
    (rr(TXT, rr(A, ADDR)),),
], ids=["empty", "ipv6_only", "alias_only", "address_inside_text"])
def test_an_answer_without_an_address_is_none(dns, records):
    dns(reply(*records))
    assert ask() is False, "ответ без записи A принят за «адреса есть»"


@pytest.mark.parametrize("bad", [reply(rr(A, ADDR), flip=0xFF), reply(rr(A, ADDR), flags=0x01)],
                         ids=["foreign_id", "not_an_answer"])
def test_a_foreign_packet_with_an_address_is_not_our_answer(dns, bad):
    dns(bad)
    assert ask() is False, "чужой пакет принят за ответ на наш запрос"


@pytest.mark.parametrize("code", [FORMERR, SERVFAIL, NXDOMAIN, NOTIMP, REFUSED])
def test_a_refusal_code_is_no_addresses_even_with_a_record(dns, code):
    dns(reply(rr(A, ADDR), code=code))
    assert ask() is False


# ── битый ответ ──────────────────────────────────────────────────────────────

def test_an_answer_cut_before_its_address_record_is_no_addresses(dns):
    """Ответ обрывается на любом байте до записи A (в заголовке, в вопросе, внутри псевдонима, в шапке записи)."""
    alias = rr(CNAME, wire_name("cdn.example.net"))
    whole = reply(alias, rr(A, ADDR))
    upto = HEAD + len(wire_name(NAME)) + 4 + len(alias) + len(TO_QUESTION) + 10      # 10 — шапка записи A

    def cut(n: int) -> Answer:
        return lambda query: whole(query)[:n]
    dns(*[cut(n) for n in range(upto)], whole)
    seen = [n for n in range(upto) if ask()]
    assert seen == [], f"в обрезанном ответе нашлись адреса (длины {seen})"
    assert ask() is True, "целый ответ после битых не принят"


@pytest.mark.parametrize("bad", [
    reply(an=0xFFFF),
    reply(qd=0xFFFF),
    reply(b"\x3f" + b"x" * 5, an=1),
    reply(TO_QUESTION + struct.pack(">HHIH", TXT, 1, 60, 0xFFFF), rr(A, ADDR)),
], ids=["records_promised", "questions_promised", "label_past_the_end", "data_past_the_end"])
def test_an_answer_that_lies_about_its_size_is_no_addresses(dns, bad):
    dns(bad)
    assert ask() is False

"""Проба резолвера `UDP :53`: код ответа (RCODE) — отказы SERVFAIL и REFUSED считаются «не ответил».

Ответчик — датаграммный сокет на петле (127.0.0.1, свободный порт); порт пробы подменяется на его; на каждую
попытку он отвечает по плану кодом ответа, заголовок — с нашим номером и флагом ответа.

Цена ошибки: резолвер, у которого отрезаны апстримы, отвечает REFUSED или SERVFAIL — проба, принявшая отказ
за «жив», молчит о том, что у людей нет имён; NXDOMAIN или NOERROR, принятые за «не ответил», — ложная
тревога о живом резолвере. Резолвер администратора пересылает вопросы резолверу пользователей и при отрезанных
апстримах отдаёт тот же отказ: сочти его проба мёртвым — вторая, ложная тревога, конфиг администратора без его
резолвера и отказ «SMB в туннеле».
"""
from __future__ import annotations

import socket
import struct
import threading

import pytest

from awgbot.agent.resolver import _net
from awgbot.agent.resolver import build as resolver_build
from awgbot.agent.resolver.model import ADMIN_DEFAULT, PROBE_TRIES
from tests5.kit import FakeHost

from . import _make
from ._make import OWN

LOOP = "127.0.0.1"
LONG = 5.0                                         # с — срок попытки, когда ответ будет (не должен истечь)
NOERROR, FORMERR, SERVFAIL, NXDOMAIN, NOTIMP, REFUSED = range(6)


class Coded:
    """Ответчик на петле: на каждую датаграмму — ответ с очередным кодом из плана."""

    def __init__(self, *codes: int) -> None:
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind((LOOP, 0))
        self.port = self.sock.getsockname()[1]
        self.codes = list(codes)
        self.got = 0
        self.done = threading.Event()
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        self.sock.settimeout(30)
        try:
            for code in self.codes:
                data, peer = self.sock.recvfrom(512)
                self.got += 1
                # QR, RD — в первом байте флагов; RA и сам код — во втором: код занимает только младшие четыре бита
                self.sock.sendto(data[:2] + struct.pack(">BB", 0x81, 0x80 | code) + data[4:], peer)
        except OSError:
            pass
        finally:
            self.done.set()


@pytest.fixture
def coded(monkeypatch):
    made: list[Coded] = []

    def _make(*codes: int) -> Coded:
        r = Coded(*codes)
        monkeypatch.setattr(_net, "PORT", r.port)
        made.append(r)
        return r
    yield _make
    for r in made:
        r.sock.close()


@pytest.mark.parametrize("code", [SERVFAIL, REFUSED], ids=["SERVFAIL", "REFUSED"])
def test_a_refusal_on_every_try_is_no_answer(coded, code):
    r = coded(*[code] * PROBE_TRIES)
    assert _net.Udp53(timeout=LONG).answers(LOOP) is False, "отказ резолвера принят за «жив»"
    assert r.done.wait(10) and r.got == PROBE_TRIES, "после отказа проба не повторила вопрос"


@pytest.mark.parametrize("code", [NOERROR, NXDOMAIN, FORMERR, NOTIMP],
                         ids=["NOERROR", "NXDOMAIN", "FORMERR", "NOTIMP"])
def test_any_other_code_is_alive_on_the_first_try(coded, code):
    r = coded(code)
    assert _net.Udp53(timeout=LONG).answers(LOOP) is True, "ответ резолвера принят за молчание"
    assert r.done.wait(10) and r.got == 1, "живому резолверу задан не один вопрос"


@pytest.mark.parametrize("code", [SERVFAIL, REFUSED], ids=["SERVFAIL", "REFUSED"])
def test_a_refusal_then_an_answer_is_alive(coded, code):
    """Отказ на одной попытке и ответ на следующей — резолвер жив."""
    r = coded(code, NXDOMAIN)
    assert _net.Udp53(timeout=LONG).answers(LOOP) is True, "ответ на повторе после отказа не принят"
    assert r.done.wait(10) and r.got == 2


@pytest.mark.parametrize("code", [SERVFAIL, REFUSED], ids=["SERVFAIL", "REFUSED"])
def test_a_refusal_is_an_answer_when_asked_so_on_the_first_try(coded, code):
    r = coded(code)
    assert _net.Udp53(timeout=LONG).answers(LOOP, refusal_is_answer=True) is True, "отказ не принят за ответ"
    assert r.done.wait(10) and r.got == 1


# ── резолвер администратора — пересыльщик к резолверу пользователей ─────────

def _refusing_both(tmp_path):
    """Апстримы отрезаны: оба резолвера поставлены и отвечают отказом."""
    host = FakeHost().answer("dns.users_state", _make.users_dns())
    host.answer("dns.admin_state", _make.admin_dns())
    return _make.resolver_stand(tmp_path, host=host, settings=_make.private(),
                                net=_make.FakeDns(refusing=(OWN, ADMIN_DEFAULT)))


def test_a_refusing_admin_resolver_is_alive_and_only_the_users_one_alarms(tmp_path):
    st = _refusing_both(tmp_path)
    for _ in range(3):
        st.tick("resolver.watch")
    kinds = [k for k, _v in st.events.kinds()]
    assert "evt_dns_admin_resolver_down" not in kinds, "отказ пересыльщика поднял вторую тревогу"
    assert "evt_dns_resolver_down" in kinds, "отказ резолвера пользователей не поднял тревогу"
    assert ADMIN_DEFAULT in st.net.addrs(), "резолвер администратора не спрошен"


def test_a_refusing_admin_resolver_is_serving(tmp_path):
    st = _refusing_both(tmp_path)
    assert st.api.admin().serving is True, "отказ пересыльщика стал «не отвечает»"


def test_a_refusing_users_resolver_is_named_by_the_start_remark(tmp_path):
    # замечание при запуске спрашивает резолвер своим вызовом пробы — отказ и там «не ответил», как у такта
    st = _refusing_both(tmp_path)
    got = [(r.code, dict(r.data)) for r in st.remarks()]
    assert got == [(resolver_build.USERS_SILENT, {"addrs": OWN, "hint": "no_answer"})], "отказ скрыт от замечания"

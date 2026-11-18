"""Проба резолвера `UDP :53` из процесса агента: попытки, срок одной попытки, потолок.

Ответчик — датаграммный сокет на петле (127.0.0.1, свободный порт); порт пробы подменяется на его. Сроки
попыток в тестах малые — параметром исполнения, поэтому тест не ждёт секунд.

Цена ошибки: одна попытка вместо нескольких — от одной потерянной датаграммы приходит ложная тревога
«резолвер молчит»; попытки без срока или со сроком больше договорного — такт монитора висит дольше потолка
запроса наружу; ответ на чужой запрос (не наш номер, без флага ответа) принят за «жив».
"""
from __future__ import annotations

import inspect
import socket
import struct
import threading
import time

import pytest

from awgbot.agent.resolver import _net
from awgbot.agent.resolver.model import PROBE_S, PROBE_TRIES

LOOP = "127.0.0.1"
SHORT = 0.05                                       # с — срок попытки, когда ответа заведомо не будет
LONG = 5.0                                         # с — срок попытки, когда ответ будет (не должен истечь)


class Responder:
    """Ответчик на петле: на каждую датаграмму — по плану (`None` — молчать; функция — ответ из запроса)."""

    def __init__(self, *plan) -> None:
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind((LOOP, 0))
        self.port = self.sock.getsockname()[1]
        self.plan = list(plan)
        self.got: list[bytes] = []
        self.done = threading.Event()
        self.thread = threading.Thread(target=self._serve, daemon=True)

    def start(self) -> "Responder":
        self.thread.start()
        return self

    def _serve(self) -> None:
        self.sock.settimeout(30)
        try:
            for step in self.plan:
                data, peer = self.sock.recvfrom(512)
                self.got.append(data)
                if step is not None:
                    self.sock.sendto(step(data), peer)
        except OSError:
            pass
        finally:
            self.done.set()

    def drain(self) -> list[bytes]:
        """Без потока: всё, что пришло в сокет к этому моменту (петля доставляет датаграмму при отправке)."""
        self.sock.setblocking(False)
        while True:
            try:
                self.got.append(self.sock.recv(512))
            except BlockingIOError:
                return self.got

    def close(self) -> None:
        self.sock.close()


def answer(query: bytes) -> bytes:
    """Ответ резолвера на запрос: тот же номер, флаг ответа, NXDOMAIN — «жив» и при пустом ответе."""
    return query[:2] + struct.pack(">H", 0x8183) + query[4:]


def foreign_id(query: bytes) -> bytes:
    """Ответ с чужим номером запроса."""
    return bytes([query[0] ^ 0xFF, query[1]]) + struct.pack(">H", 0x8180) + query[4:]


def not_an_answer(query: bytes) -> bytes:
    """Наш номер, но без флага ответа — это не ответ резолвера."""
    return query[:2] + struct.pack(">H", 0x0100) + query[4:]


@pytest.fixture
def on_loop(monkeypatch):
    """Ответчик по плану, порт пробы — его порт."""
    made: list[Responder] = []

    def _make(*plan) -> Responder:
        r = Responder(*plan)
        monkeypatch.setattr(_net, "PORT", r.port)
        made.append(r)
        return r
    yield _make
    for r in made:
        r.close()


# ── сроки по договору ────────────────────────────────────────────────────────

def test_the_probe_ceiling_is_within_the_outbound_limit():
    """Все попытки пробы вместе — не дольше 10 с: иначе такт монитора висит на молчащем резолвере дольше
    потолка любого запроса наружу."""
    assert PROBE_TRIES >= 2, "одна попытка: потерянная датаграмма — уже тревога"
    assert 0 < PROBE_S * PROBE_TRIES <= 10, f"потолок пробы {PROBE_S} × {PROBE_TRIES} с больше 10 с"


def test_the_probe_takes_its_tries_and_term_from_the_contract_by_default():
    params = inspect.signature(_net.Udp53).parameters
    assert (params["timeout"].default, params["tries"].default) == (PROBE_S, PROBE_TRIES), \
        "исполнение пробы по умолчанию идёт не по срокам договора"


# ── попытки ──────────────────────────────────────────────────────────────────

def test_an_answer_on_the_first_try_is_alive(on_loop):
    r = on_loop(answer).start()
    assert _net.Udp53(timeout=LONG).answers(LOOP) is True
    assert r.done.wait(10) and len(r.got) == 1, "живому резолверу задан не один вопрос"


def test_an_answer_after_a_lost_first_try_is_alive(on_loop):
    """Первая датаграмма потерялась (ответчик молчит) — вторая попытка получает ответ: резолвер жив."""
    r = on_loop(None, answer).start()
    assert _net.Udp53(timeout=0.5).answers(LOOP) is True, "ответ со второй попытки не принят"
    assert r.done.wait(10) and len(r.got) == 2


def test_a_foreign_answer_then_ours_is_alive_on_the_second_try(on_loop):
    r = on_loop(foreign_id, answer).start()
    assert _net.Udp53(timeout=LONG).answers(LOOP) is True
    assert r.done.wait(10) and len(r.got) == 2, "ответ с чужим номером принят за ответ на наш запрос"


@pytest.mark.parametrize("bad", [foreign_id, not_an_answer], ids=["foreign_id", "not_an_answer"])
def test_only_wrong_answers_are_silence(on_loop, bad):
    r = on_loop(*[bad] * PROBE_TRIES).start()
    assert _net.Udp53(timeout=LONG).answers(LOOP) is False, "чужой ответ принят за «жив»"
    assert r.done.wait(10) and len(r.got) == PROBE_TRIES


def test_silence_is_false_after_exactly_the_contract_tries(on_loop):
    """Молчание — `False` после `PROBE_TRIES` попыток, каждая ждёт свой срок, не больше."""
    r = on_loop()
    probe = _net.Udp53(timeout=SHORT)
    began = time.monotonic()
    assert probe.answers(LOOP) is False
    took = time.monotonic() - began
    assert len(r.drain()) == PROBE_TRIES, f"попыток не {PROBE_TRIES}"
    assert took >= PROBE_TRIES * SHORT * 0.9, f"попытки не ждали свой срок: {took:.3f} с"
    assert took < PROBE_TRIES * SHORT + 5, f"попытки ждали дольше своего срока: {took:.3f} с"


@pytest.mark.parametrize("tries", [1, 4])
def test_the_number_of_tries_is_the_parameter(on_loop, tries):
    r = on_loop()
    assert _net.Udp53(timeout=SHORT, tries=tries).answers(LOOP) is False
    assert len(r.drain()) == tries


def test_an_empty_address_asks_nobody(on_loop):
    r = on_loop()
    assert _net.Udp53(timeout=SHORT).answers("") is False
    assert r.drain() == [], "проба без адреса что-то отправила"

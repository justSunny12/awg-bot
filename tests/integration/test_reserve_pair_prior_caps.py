"""Признак «вторая сторона без новой формы канала пары» не замыкается сам на себя, пакет
такой стороны не оставляет прежнего на диске, слова причины называют выпуск, который можно
поставить.

- урезанное `st` несёт `id1`: сторона новой формы, получившая его, не принимает отправителя
  за прежний выпуск;
- слушатель: возможности из `hello` до первого слова, подписанного его нонсом, — только в
  сессии и в сборке первого `st`; повтор `hello` в незавершённую сессию состояния пары не меняет;
- клиент: возможности из первого `st` второй стороны — в состоянии пары до того, как сессия
  объявлена открытой (слово такта в этом окне — по ним, а не по прошлой сессии);
- пакет стороны без `id1`, принятый без записи, снимает её прежний пакет и хранилище событий;
- уведомление о несовместимости называет второй сервер один раз (его имя — в заголовке),
  карточка — с именем; номер в словах — выпуск, который можно поставить.

Цена ошибки: повтор старого `hello` изнутри линка — обе стороны новой формы шлют друг другу
урезанное `st` до разрыва линка: без пакета, журнала и кворума, обоим администраторам —
«обнови до …»; прежний пакет до 16 МБ лежит без пользы до снятия пары; «обнови до v4.9.0» —
номер, которого нет среди выпусков.
"""
from __future__ import annotations

import asyncio
import base64
import os

import pytest

from awgbot.common import pairid1
from awgbot.domain.services.reserve import compat, floor, package
from awgbot.proto import events as ev
from awgbot.runtime.pairlink import common as plc
from awgbot.util import gwlink
from tests import eventkit
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration import test_reserve_pair_below_floor as below
from tests.integration.test_gwlink_channel import _Gw, _until

pytestmark = pytest.mark.integration
rsv = rc.rsv
server = below.server

PRIOR = below.PRIOR
NEW = below.NEW
SECRET = base64.b64encode(b"\xab" * 32).decode()


@pytest.fixture()
def paired(services, rsv):
    rc.pair_as_inviter(services, rsv)
    return services


def _hello(caps: list[str]) -> dict:
    return {"name": "Beta", "version": "4.2.0", "caps": list(caps), "gen": 0, "ports": [45871], "seen": "",
            "bot": "beta_vpn_bot", "gw": True}


# ── урезанное слово несёт id1 ───────────────────────────────────────────────

def test_the_trimmed_st_carries_the_capability_within_the_ceiling(paired):
    body = floor.st_below_floor({**rm.peer_st(caps=list(NEW) + [pairid1.TG_PATH]), "in": "idle"})
    assert body["caps"][-1] == pairid1.CAP and "quo1" not in body["caps"]
    assert len(body["caps"]) <= pairid1.CAPS_MAX


def test_a_trimmed_st_from_a_side_of_the_new_form_does_not_put_her_below_the_floor(paired):
    paired.reserve_st_in(floor.st_below_floor(rm.peer_st(caps=list(NEW))))
    assert paired.reserve_peer_below_floor() is False
    assert "quo1" in paired.reserve_st_body()["caps"], "в ответ на урезанное — снова урезанное"


# ── слушатель: hello до первого подписанного слова ──────────────────────────

async def test_a_hello_into_an_unfinished_session_changes_nothing_the_pair_knows(services, server):
    below._peer(services, NEW)                             # прошлая сессия — новая форма
    gw = _Gw(*await asyncio.open_connection(*server._bound), key=plc.channel_key(services.reserve_channel_secret()))
    await gw.send("hello", _hello(PRIOR))                  # повтор прежнего hello: подписанного слова за ним нет
    first = await gw.recv()
    assert first["t"] == "st" and "quo1" not in first["caps"], "первое st — не по возможностям этого hello"
    await gw.close()
    assert await _until(lambda: server._pending is None)
    assert services.reserve_peer_state()["caps"] == NEW, "возможности незавершённой сессии записаны в пару"
    assert "quo1" in services.reserve_st_body()["caps"], "живой сессии ушло бы урезанное st"


# ── клиент: первое st второй стороны ────────────────────────────────────────

class _Listener:
    """Слушатель второй стороны моделью: на hello — своё st, затем читает st клиента."""

    def __init__(self, st: dict):
        self.key = plc.channel_key(SECRET)
        self.st = st
        self.back: dict = {}
        self.done = asyncio.Event()
        self.hold = asyncio.Event()

    async def serve(self, reader, writer):
        hello = gwlink.unpack(self.key, await reader.readline())
        sess = plc._Session(writer, self.key, listener=True)
        sess.cn = gwlink.nonce_from(hello["nonce"])
        await plc.send_line(sess, "st", self.st)
        self.back = gwlink.unpack(self.key, await reader.readline(), nonce=sess.sn)
        self.done.set()
        await self.hold.wait()
        writer.close()


async def test_the_client_knows_her_caps_before_the_session_is_open(services, rsv, monkeypatch):
    rc.pair_row(services, listener=False)
    below._peer(services, PRIOR)                           # прошлая сессия — прежний выпуск, её обновили
    side = _Listener(rm.peer_st(caps=list(NEW)))
    srv = await asyncio.start_server(side.serve, "127.0.0.1", 0)
    port = srv.sockets[0].getsockname()[1]
    monkeypatch.setattr(services, "reserve_connect_address", lambda: ("127.0.0.1", port))
    monkeypatch.setattr(services, "reserve_channel_secret", lambda: SECRET)
    at_open: list = []
    real = services.reserve_session_opened

    def opened(hello):
        # окно «на связи до разбора её первого st»: слово такта собиралось бы здесь
        at_open.append((services.reserve_peer_below_floor(), list(services.reserve_st_body()["caps"])))
        return real(hello)
    monkeypatch.setattr(services, "reserve_session_opened", opened)
    from awgbot.runtime.pairlink.client import PairClient
    cl = PairClient(services)
    cl.start()
    try:
        await asyncio.wait_for(side.done.wait(), 5)
        assert at_open and at_open[0][0] is False, at_open
        assert "quo1" in at_open[0][1], "в окне до разбора её st слово собиралось бы урезанным"
        assert "quo1" in side.back["caps"], side.back
    finally:
        side.hold.set()
        await cl.stop()
        srv.close()


# ── пакет без записи ─────────────────────────────────────────────────────────

def test_a_bare_package_takes_away_her_former_package_and_store(paired):
    path = package.guest_pkg_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(b"DUMMY-former-package")
    paired.rsv_put("rsv_pkg_in", {"gen": 4, "fp": "DUMMY-fp4", "at": "2026-11-01T10:00:00+03:00"})
    paired.rsv_put("rsv_jrn_in", {"line": "fedcba9876543210", "e": 2})
    below._peer(paired, PRIOR)
    assert paired.reserve_pkg_in_bare(5, "DUMMY-fp5") == ("pkg_ok", "")
    assert not os.path.exists(path), "прежний пакет второй стороны остался на диске"
    assert not paired.rsv_get("rsv_jrn_in"), "её хранилище событий осталось"
    assert set(paired.rsv_get("rsv_pkg_in")) == {"bare"} and paired.reserve_st_body()["pkg"] == {"gen": 5, "fp": "DUMMY-fp5"}


# ── слова причины ────────────────────────────────────────────────────────────

def test_the_notice_names_the_second_server_once_and_the_card_keeps_the_name(paired):
    eventkit.take(paired)
    assert not eventkit.of(paired.reserve_st_in(rm.peer_st(version="4.2.0", caps=PRIOR)), ev.evt_reservePair_direction_off)
    told = eventkit.queued(paired, ev.evt_reservePair_direction_off)
    assert len(told) == 1, eventkit.said(paired)
    text = rm.shown(told[0])                              # слова — шаблоном на полях события, как покажет интерфейс
    assert text.count("Beta") == 1, text
    assert f"v{compat.PAIR_FLOOR_RELEASE}" in text and f"v{compat.PAIR_FLOOR} " not in text
    why = paired.reserve_directions()["out"][1]
    assert "Beta" in why and f"v{compat.PAIR_FLOOR_RELEASE}" in why, why

"""Пометка устройства шлюзом — слово `claim` обычной сессии (`LinkPart.words`): токен `GW1:` подписан
ключом линка ЭТОГО слота, нонс не повторяется, ключ аплинка — устройство администратора; устройство уже в слоте
(или запись его пары) — «уже отмечено». Ответных слов нет, слот не меняется; всё, что не сошлось, — одна строка
журнала, а сессия живёт дальше (сбой на слове закрыл бы её).

Цена ошибки: токен, подписанный чужим ключом или повторённый, перевешивает слот на чужое устройство; устройство
не администратора становится аплинком шлюза; кривой токен роняет сессию, и шлюз теряет документ до следующего
подключения; верная пометка засоряет журнал на каждом подключении.
"""
from __future__ import annotations

import logging

import pytest

from awgbot.agent.wire.gwchan import sign
from tests5.slots._pipe import wait

LOGGER = "awgbot.agent.slots"


@pytest.fixture
def log(caplog):
    caplog.set_level(logging.INFO, logger=LOGGER)
    return caplog


def _pub(w, device) -> str:
    return next(str(x.public_key) for x in w.devices.wire() if x.device == device)


def _listened(w, log) -> bool:
    """Слушатель каждого слота стенда уже назвался в журнале. Первый подъём слушателей идёт своим потоком, и строка
    слушателя пишется после того, как он встал: подключение к первому слоту может пройти раньше, чем назовётся
    слушатель соседнего, и его строка попала бы в окно разбора слова."""
    want = {(str(w.srv_side(n)), int(w.port)) for n in w.gws}
    said = {(str(r.args[0]), int(r.args[1])) for r in log.records
            if r.name == LOGGER and r.module == "server" and isinstance(r.args, tuple) and len(r.args) == 2}
    return want <= said


def _open(w, log, n=1, device=None):
    """Слот `n` на `device` (по умолчанию — новое устройство администратора) и его открытая сессия, разобранная
    сервером до конца. Прочие слоты заводятся до неё, и окно разбора слова открывается только после того, как
    слушатели всех слотов назвались (`_listened`): их строки журнала в окно не попадают."""
    device = w.admin_device(f"Pi{n}") if device is None else device
    gw = w.usable_slot(n, device)
    conn = w.connect(n, gw)
    conn.open()
    conn.end.read()
    assert wait(lambda: _listened(w, log)), "слушатели слотов не назвались"
    w.trail.clear()
    return gw, conn, device


def _claim(w, log, gw, conn, pub: str, *, priv: str | None = None, token: str | None = None) -> list:
    """Шлюз шлёт `claim`; ответ — строки журнала слотов, оставленные разбором слова (сервер разобрал его и стоит
    в чтении)."""
    token = token or sign.sign(priv or gw.priv, pub, now=w.clock.now().timestamp())
    log.clear()
    assert conn.send(gw.word("claim", {"token": token})), "сервер закрыл соединение до слова"
    assert conn.end.read() == [], "на claim сервер ответил словом"
    return [r for r in log.records if r.name == LOGGER]


def _calm(w, n, device) -> None:
    assert w.slots.channel_alive(n), "слово claim закрыло сессию"
    assert w.slots.get(n).device == device, "claim перевесил слот на другое устройство"
    assert w.events("slots").of("evt_gateway_link_port_changed_outside") == []
    steps = [name for name in w.trail.names("core") if name != "link.slot_side"]
    assert steps == [], f"claim звал службу хоста: {steps}"


def test_a_claim_of_the_slot_device_is_already_marked_and_silent(w, log):
    gw, conn, d = _open(w, log)
    assert _claim(w, log, gw, conn, _pub(w, d)) == [], "верная пометка засорила журнал"
    _calm(w, 1, d)


def test_a_replayed_claim_is_refused(w, log):
    gw, conn, d = _open(w, log)
    token = sign.sign(gw.priv, _pub(w, d), now=w.clock.now().timestamp())
    assert _claim(w, log, gw, conn, "", token=token) == []
    assert len(_claim(w, log, gw, conn, "", token=token)) == 1, "повтор нонса принят"
    _calm(w, 1, d)


def test_a_claim_signed_by_another_link_key_is_refused(w, log):
    """Подпись сверяется ключом линка этого слота: токен, подписанный ключом линка соседнего слота, не годится."""
    other = w.usable_slot(2)                     # до сессии: слушатель второго слота встаёт до окна
    gw, conn, d = _open(w, log)
    assert len(_claim(w, log, gw, conn, _pub(w, d), priv=other.priv)) == 1, "чужая подпись принята"
    _calm(w, 1, d)


def test_a_damaged_token_is_refused_and_the_session_lives_on(w, log):
    gw, conn, d = _open(w, log)
    good = sign.sign(gw.priv, _pub(w, d), now=w.clock.now().timestamp())
    assert len(_claim(w, log, gw, conn, "", token=good[:-4] + "AAAA")) == 1
    _calm(w, 1, d)


def test_a_claim_of_an_unknown_key_is_refused(w, log):
    gw, conn, d = _open(w, log)
    assert len(_claim(w, log, gw, conn, "DUMMY" + "A" * 38 + "=")) == 1
    _calm(w, 1, d)


def test_a_claim_of_a_device_not_of_the_admin_is_refused(w, log):
    gw, conn, d = _open(w, log)
    profile = w.user(7)
    with w.admin_acts():
        phone = w.devices.add(profile, "Phone").id
    assert len(_claim(w, log, gw, conn, _pub(w, phone))) == 1, "устройство не администратора принято аплинком"
    _calm(w, 1, d)


def test_a_claim_naming_the_device_of_another_slot_leaves_both_slots(w, log):
    d2 = w.admin_device("Pi2")
    w.usable_slot(2, d2)
    gw, conn, d = _open(w, log)
    got = _claim(w, log, gw, conn, _pub(w, d2))
    assert len(got) == 1, [(r.module, r.threadName, r.getMessage()) for r in got]
    _calm(w, 1, d)
    assert w.slots.get(2).device == d2


def test_a_claim_of_an_admin_device_out_of_slots_does_not_move_the_slot(w, log):
    """Шлюз подключён заново другим устройством, а аплинк ещё на прежнем: слот не перевешивается — отметка придёт,
    когда шлюз примет аплинк из документа."""
    gw, conn, d = _open(w, log)
    spare = w.admin_device("Spare")
    w.trail.clear()
    assert len(_claim(w, log, gw, conn, _pub(w, spare))) == 1
    _calm(w, 1, d)


def test_a_claim_of_the_twin_of_the_slot_device_is_already_marked(w, log):
    """Запись пары устройства слота (двойник окна переезда) — то же устройство: «уже отмечено»."""
    from awgbot.proto.types import IfName
    from tests5.people.devices._make import NEXT
    gw, conn, d = _open(w, log)
    w.wires.window()
    twin = w.devices.twin_add(d, IfName(NEXT))
    w.trail.clear()
    assert _claim(w, log, gw, conn, _pub(w, twin)) == []
    _calm(w, 1, d)

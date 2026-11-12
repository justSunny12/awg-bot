"""Канал пары со второй стороной без новой формы канала (`id1`): точка отправки
(`send` слушателя и клиента) и точка разбора входящих (`InboundMixin._handle`).

Сторож полноты по словарю канала: каждый вид из перечня молчания
(`pairid1.BELOW_FLOOR_SILENT`) такой стороне не уходит и от неё не действует,
каждый из перечня речи (`BELOW_FLOOR_SPOKEN`) идёт и разбирается как прежде; сторона с
`id1` и сторона, ещё не назвавшая возможностей, — всё как прежде. Отправка запрещённого
слова для вызывающего — «ушло»: иначе исполнитель действий снимает отметку
«отправлено», и такт собирает слово снова каждые несколько секунд.

Цена ошибки: пакет, журнал или голоса новой схемы, ушедшие прежнему выпуску, — он их не
прочтёт, а его ответы здесь сочтут фактами; голос или переезд с ним — решение по
данным, которых у второй стороны нет. Заглушённое слово возврата — эпизод, начатый
до обновления, не кончается никогда.
"""
from __future__ import annotations

import logging

import pytest

from awgbot.common import pairid1, pairproto
from awgbot.runtime import rsvactions
from awgbot.runtime.pairlink import common as plc
from awgbot.runtime.pairlink.client import PairClient
from awgbot.runtime.pairlink.server import PairServer
from awgbot.util import gwlink

pytestmark = pytest.mark.unit

KEY = b"k" * 32
PRIOR = list(pairid1.CAPS_PRIOR) + list(pairid1.JOURNAL_CAPS_PRIOR)    # сервер 4.2.0: без id1
NEW = PRIOR + [pairid1.CAP]
MODES = {"prior": PRIOR, "new": NEW, "unknown": []}

# что зовёт точка разбора у стороны без id1 вместо обработчика вида
HELD_CALLS = {"reserve_pkg_in_bare", "reserve_st_body", "reserve_below_floor_refusal", "reserve_refused_here",
              "reserve_go_refused", "reserve_out"}


class _Writer:
    def __init__(self):
        self.lines: list[bytes] = []

    def write(self, line: bytes) -> None:
        self.lines.append(line)

    async def drain(self) -> None:
        pass

    def close(self) -> None:
        pass

    async def wait_closed(self) -> None:
        pass


class _Svc:
    """Сервисы, которые только записывают вызовы: что точка разбора сделала с вида словом."""

    DEFAULTS = {"reserve_pkg_in": ("pkg_ok", ""), "reserve_pkg_in_bare": ("pkg_ok", ""), "reserve_st_body": {},
                "reserve_below_floor_refusal": "DUMMY", "reserve_go_req_in": "", "reserve_go_in": "",
                "reserve_slots_in": {"slots": []}, "reserve_hosting": False}

    def __init__(self, out: str = "home"):
        self.calls: list[str] = []
        self.out = out

    def __getattr__(self, name: str):
        if not name.startswith("reserve_"):
            raise AttributeError(name)

        def fn(*_a, **_k):
            self.calls.append(name)
            if name == "reserve_out":
                return self.out
            return self.DEFAULTS.get(name, [])
        return fn


def _session(caps: list[str], *, listener: bool = True) -> plc._Session:
    sess = plc._Session(_Writer(), KEY, listener=listener)
    sess.cn = gwlink.new_nonce()
    sess.hello = True
    sess.ready.set()
    plc.caps_in(sess, caps)
    return sess


def _sent(sess: plc._Session) -> list[str]:
    return [gwlink.unpack(KEY, line, nonce=sess.cn)["t"] for line in sess.writer.lines]


def _body(kind: str) -> dict:
    """Тело вида, проходящее словарь канала: каждое обязательное поле — пустым значением своего типа."""
    if kind == "pkg":
        return {"gen": 1, "fp": "DUMMY", "i": 0, "n": 1, "blob": "00"}
    if kind == "released":
        return {"gen": 1, "i": 0, "n": 1, "blob": ""}
    _who, fields = pairproto.PAIR_KINDS[kind]
    empty = {str: "", int: 0, list: [], dict: {}, bool: False}
    return {name: empty[typ] for name, (typ, _cap) in fields.items()
            if name not in pairproto.OPTIONAL.get(kind, ()) and name not in pairproto.PAIR_OPTIONAL.get(kind, ())}


async def _inbound(kind: str, caps: list[str], *, out: str = "home") -> tuple[list[str], list[str], bool]:
    svc = _Svc(out)
    srv = PairServer(svc)
    sess = _session(caps)
    ok = await srv._handle_safe(sess, {"t": kind, **_body(kind)})
    return svc.calls, _sent(sess), ok


def test_every_kind_of_the_channel_is_named_in_exactly_one_list():
    """Условие сторожа: словарь канала разложен по двум перечням без остатка."""
    kinds = set(pairproto.PAIR_KINDS)
    assert pairid1.BELOW_FLOOR_SILENT | pairid1.BELOW_FLOOR_SPOKEN == kinds
    assert not pairid1.BELOW_FLOOR_SILENT & pairid1.BELOW_FLOOR_SPOKEN


@pytest.mark.parametrize("kind", sorted(pairid1.BELOW_FLOOR_SILENT))
async def test_a_silent_word_from_a_side_without_id1_does_not_act(kind):
    calls, sent, ok = await _inbound(kind, PRIOR)
    assert ok, f"«{kind}» от стороны без id1 порвал сессию"
    assert set(calls) <= HELD_CALLS, f"«{kind}» от стороны без id1 дошёл до обработчика: {calls}"
    new_calls, _sent_new, _ok = await _inbound(kind, NEW)
    assert set(new_calls) - HELD_CALLS, f"условие теста: у стороны с id1 «{kind}» доходит до обработчика"


@pytest.mark.parametrize("kind", sorted(pairid1.BELOW_FLOOR_SPOKEN))
async def test_a_spoken_word_from_a_side_without_id1_is_handled_as_before(kind):
    seen = {mode: await _inbound(kind, caps) for mode, caps in MODES.items()}
    assert seen["prior"] == seen["new"] == seen["unknown"], seen


@pytest.mark.parametrize("kind", sorted(pairid1.BELOW_FLOOR_SILENT))
async def test_with_id1_or_unknown_caps_a_silent_word_is_handled_as_before(kind):
    assert await _inbound(kind, NEW) == await _inbound(kind, [])


async def test_the_package_of_a_side_without_id1_is_confirmed_without_its_parts_in_memory():
    svc = _Svc()
    srv = PairServer(svc)
    sess = _session(PRIOR)
    for i in range(3):
        await srv._handle(sess, {"t": "pkg", "gen": 7, "fp": "DUMMY-fp", "i": i, "n": 3, "blob": "ab" * 64})
        if i < 2:
            assert all(isinstance(v, tuple) and isinstance(v[1], set) for v in sess.parts.values()), sess.parts
    assert svc.calls == ["reserve_pkg_in_bare", "reserve_st_body"], svc.calls
    assert _sent(sess) == ["pkg_ok", "st"] and sess.parts == {}


async def test_a_refused_package_of_a_side_without_id1_gets_pkg_bad():
    svc = _Svc()
    svc.DEFAULTS = {**_Svc.DEFAULTS, "reserve_pkg_in_bare": ("pkg_bad", "DUMMY")}
    sess = _session(PRIOR)
    await PairServer(svc)._handle(sess, {"t": "pkg", **_body("pkg")})
    assert _sent(sess) == ["pkg_bad"]


@pytest.mark.parametrize("kind,want", [("go_req", ["down"]), ("released", ["down"])])
async def test_a_move_to_me_from_a_side_without_id1_is_refused_with_down(kind, want):
    _calls, sent, _ok = await _inbound(kind, PRIOR)
    assert sent == want


async def test_released_of_my_return_from_a_side_without_id1_is_taken_as_before():
    """Мои пользователи у неё, возврат начат до обновления: её реплика — слово эпизода."""
    calls, sent, ok = await _inbound("released", PRIOR, out="returning")
    assert ok and "reserve_released_in" in calls and sent == [], calls
    new_calls, new_sent, new_ok = await _inbound("released", NEW, out="returning")
    acting = [c for c in calls if c != "reserve_out"]                 # точка разбора лишний раз читает состояние
    assert (acting, sent, ok) == ([c for c in new_calls if c != "reserve_out"], new_sent, new_ok)


async def test_a_released_split_in_parts_is_refused_once():
    svc = _Svc()
    sess = _session(PRIOR)
    srv = PairServer(svc)
    for i in range(3):
        await srv._handle(sess, {"t": "released", "gen": 1, "i": i, "n": 3, "blob": ""})
    assert _sent(sess) == ["down"]


async def test_a_skipped_word_is_logged_once_per_kind_in_a_session(caplog):
    srv = PairServer(_Svc())
    sess = _session(PRIOR)
    caplog.set_level(logging.INFO, logger=plc.log.name)
    for _ in range(3):
        await srv._handle(sess, {"t": "qview"})
        await srv._handle(sess, {"t": "jev"})
    held = [r for r in caplog.records if "(id1)" in r.getMessage()]
    assert len(held) == 2, [r.getMessage() for r in held]


async def test_st_of_the_peer_updates_the_session_caps():
    """Вторая сторона обновилась посреди сессии: её `st` с `id1` снимает запреты сессии."""
    srv = PairServer(_Svc())
    sess = _session(PRIOR)
    st = {**_body("st"), "caps": NEW}
    await srv._handle(sess, {"t": "st", **st})
    assert not plc.below_floor(sess)
    await srv._handle(sess, {"t": "qview", **_body("qview")})
    assert "reserve_quorum_pair_in" in srv.services.calls


# ── точка отправки ───────────────────────────────────────────────────────────

def _link(side: str, sess: plc._Session, svc: _Svc):
    if side == "server":
        srv = PairServer(svc)
        srv._sess = sess
        return srv
    cl = PairClient(svc)
    cl._sess = sess
    return cl


@pytest.mark.parametrize("side", ["server", "client"])
@pytest.mark.parametrize("kind", sorted(pairproto.PAIR_KINDS))
async def test_the_send_point_holds_silent_words_and_says_they_went(side, kind):
    for mode, caps in MODES.items():
        svc = _Svc()
        sess = _session(caps, listener=side == "server")
        ok = await _link(side, sess, svc).send(kind, {})
        assert ok is True, f"{mode}: «{kind}» — отправка сказала «не ушло»"
        held = mode == "prior" and kind in pairid1.BELOW_FLOOR_SILENT and kind != "released"
        assert _sent(sess) == ([] if held else [kind]), f"{mode}: «{kind}»"


@pytest.mark.parametrize("out,held", [("leaving", True), ("home", False), ("returning", False)])
async def test_released_is_held_only_when_i_hand_my_bot_over(out, held):
    """Переезд кнопкой (я отдаю бота) — не уходит; возврат её пользователей — реплика эпизода."""
    sess = _session(PRIOR)
    assert await _link("server", sess, _Svc(out)).send("released", {}) is True
    assert _sent(sess) == ([] if held else ["released"])


async def test_a_held_word_keeps_the_sent_mark(monkeypatch):
    """Исполнитель действий: «ушло» — отметка «отправлено» не снимается, такт слово не собирает."""
    from awgbot.runtime import pairlink
    svc = _Svc()
    srv = _link("server", _session(PRIOR), svc)
    monkeypatch.setattr(pairlink, "_link", srv)
    monkeypatch.setitem(rsvactions._ctx, "services", svc)
    await rsvactions.run([("send", "qmem", {"l": "a"}), ("send", "jev", {}), ("send", "ask_no", {"reason": "x"})])
    assert "reserve_pair_unsent" not in svc.calls
    assert pairlink._outbox.get("ask_no") is None, "задержанное слово легло в очередь следующей сессии"
    monkeypatch.setattr(pairlink, "_link", None)
    await rsvactions.run([("send", "qmem", {"l": "a"})])
    assert "reserve_pair_unsent" in svc.calls, "условие теста: без канала отметка снимается"


async def test_a_held_word_is_logged_once_per_kind_in_a_session(caplog):
    sess = _session(PRIOR)
    srv = _link("server", sess, _Svc())
    caplog.set_level(logging.INFO, logger=plc.log.name)
    for _ in range(5):
        await srv.send("qprobe", {})
    assert len([r for r in caplog.records if "(id1)" in r.getMessage()]) == 1

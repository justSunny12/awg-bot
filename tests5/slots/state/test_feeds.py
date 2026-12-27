"""Фиды локальной сети у слотов (слова `lists*`, `feeds_put`, `feeds`, файл фидов): фиды качает маршрутизация и отдаёт слотам `feeds_put`; слоты хранят их файлом, считают отпечаток
`link.feeds_hash` и доставляют шлюзам с VPN-транзитом (`lists`, большое — частями `lists_part`); тот же
отпечаток — только отметка сверки и `lists_ok`; не записались — отказ, прежние остаются. Похода за фидами у слотов
нет.

Цена ошибки: шлюзы с VPN-транзитом не получают свежих фидов (российские адреса уходят в туннель); шлюз отвергает
каждую доставку из-за другого отпечатка и качает фиды сам; неудачная запись оставляет полфайла, и после
перезапуска шлюзам уходит мусор; маршрутизация не видит, что сверка удалась, и публикует неполный сбор.
"""
from __future__ import annotations

import os
import stat

import pytest

from awgbot.agent.slots import model as m
from awgbot.agent.wire import envelope
from awgbot.agent.wire.gwchan import link
from awgbot.agent.wire.gwchan.reasons import Reason, pack_reason
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Net4

from .._make import moment, why
from ..cfg._make import Sess, first_doc, settled, zblob_of

DOMAINS = "ipset=/a.example.org/awg_lan\nipset=/b.example.org/awg_lan\n"
NETS = [Net4("198.51.100.0/24"), Net4("203.0.113.0/25")]


def _checked(w):
    return moment(w.clock.now())


def _gw(w, n=1, lan_mode=True, **hello):
    w.usable_slot(n, lan=[f"192.168.{40 + n}.0/24"], lan_mode=lan_mode)
    return Sess(w, n, **hello)


def _lists(words):
    return [m for m in words if m.kind in ("lists", "lists_part", "lists_ok")]


# ── хранение ─────────────────────────────────────────────────────────────────

def test_without_feeds_the_print_is_empty(w):
    """Пустой отпечаток — «фидов нет»: маршрутизация идёт за ними сразу (так и после восстановления копии)."""
    held = w.slots.feeds()
    assert (held.hash, held.at, held.checked_at) == ("", None, None)


def test_new_feeds_are_held_with_their_print_and_times(w):
    at = _checked(w)
    assert w.slots.feeds_put(DOMAINS, NETS, at) is True
    held = w.slots.feeds()
    assert len(held.hash) == 64 and all(c in "0123456789abcdef" for c in held.hash)
    assert (held.at, held.checked_at) == (moment(w.clock.now()), at)
    assert w.feeds_file.exists(), "фиды не легли файлом"


def test_the_same_feeds_again_only_mark_the_check(w):
    w.slots.feeds_put(DOMAINS, NETS, _checked(w))
    first = w.slots.feeds()
    w.clock.shift(hours=6)
    later = _checked(w)
    assert w.slots.feeds_put(DOMAINS, NETS, later) is False, "те же фиды названы сменой"
    held = w.slots.feeds()
    assert (held.hash, held.at, held.checked_at) == (first.hash, first.at, later)


def test_an_incomplete_collection_publishes_without_counting_the_check(w):
    """`checked_at = None` — сбор неполный, прежних фидов нет: публикуется, сверка не засчитана."""
    assert w.slots.feeds_put(DOMAINS, NETS, None) is True
    held = w.slots.feeds()
    assert held.hash and held.checked_at is None


def test_other_feeds_replace_the_former(w):
    w.slots.feeds_put(DOMAINS, NETS, _checked(w))
    first = w.slots.feeds().hash
    assert w.slots.feeds_put(DOMAINS + "ipset=/c.example.org/awg_lan\n", NETS, _checked(w)) is True
    assert w.slots.feeds().hash not in ("", first)


def test_a_failed_write_is_a_refusal_and_the_former_feeds_stay(w):
    w.slots.feeds_put(DOMAINS, NETS, _checked(w))
    before = w.slots.feeds()
    text = w.feeds_file.read_bytes()
    mode = w.feeds_dir.stat().st_mode
    os.chmod(w.feeds_dir, stat.S_IRUSR | stat.S_IXUSR)
    try:
        with pytest.raises(ApiError):
            w.slots.feeds_put("ipset=/z.example.org/awg_lan\n", NETS, _checked(w))
    finally:
        os.chmod(w.feeds_dir, mode)
    assert w.slots.feeds() == before, "отказ записи сдвинул отпечаток"
    assert w.feeds_file.read_bytes() == text, "прежний файл фидов испорчен"


def test_a_failed_write_is_the_write_code_with_the_system_text(w):
    """Отказ записи — `failed{why: write, os}`: код для слов, текст системы отдельно; шлюзам ничего не уходит."""
    w.slots.feeds_put(DOMAINS, NETS, _checked(w))
    s = _gw(w, lists_hash=w.slots.feeds().hash)
    s.settle()
    start = len(s.got)
    mode = w.feeds_dir.stat().st_mode
    os.chmod(w.feeds_dir, stat.S_IRUSR | stat.S_IXUSR)
    try:
        with pytest.raises(ApiError) as e:
            w.slots.feeds_put("ipset=/z.example.org/awg_lan\n", NETS, None)
    finally:
        os.chmod(w.feeds_dir, mode)
    assert why(e) == ("failed", m.WRITE) and e.value.data.get("os"), e.value.data
    assert [msg for msg in _lists(s.got[start:] + s.settle()) if msg.kind != "lists_ok"] == []


# ── доставка ─────────────────────────────────────────────────────────────────

def test_new_feeds_go_to_a_gateway_with_transit_with_the_shared_print(w):
    """Отпечаток в слове — `link.feeds_hash` от того, что лежит в теле: то же правило считает шлюз."""
    s = _gw(w)
    s.settle()
    start = len(s.got)
    w.slots.feeds_put(DOMAINS, NETS, _checked(w))
    sent = [m for m in _lists(s.got[start:] + s.settle()) if m.kind == "lists"]
    assert sent, "фиды не ушли шлюзу с VPN-транзитом"
    blob = zblob_of(sent[-1].body["z"])
    assert blob["domains"] == DOMAINS
    assert sent[-1].body["hash"] == link.feeds_hash(blob["domains"], blob["nets"]) == w.slots.feeds().hash
    assert all(str(n) in blob["nets"] for n in NETS)


def test_the_same_feeds_give_lists_ok_to_a_gateway_on_line(w):
    w.slots.feeds_put(DOMAINS, NETS, _checked(w))
    s = _gw(w, lists_hash=w.slots.feeds().hash)
    s.settle()
    start = len(s.got)
    w.clock.shift(hours=6)                           # новая удачная сверка (та же — подтверждена при подключении)
    w.slots.feeds_put(DOMAINS, NETS, _checked(w))
    got = _lists(s.got[start:] + s.settle())
    assert [m.kind for m in got] == ["lists_ok"], "те же фиды ушли шлюзу целиком"
    assert got[0].body["hash"] == w.slots.feeds().hash


def test_a_gateway_that_holds_the_feeds_is_not_sent_them(w):
    """Приветствие с тем же `lists_hash` — у шлюза уже это: фиды не едут."""
    w.slots.feeds_put(DOMAINS, NETS, _checked(w))
    s = _gw(w, lists_hash=w.slots.feeds().hash)
    assert [m for m in s.heard() if m.kind in ("lists", "lists_part")] == []


def test_a_gateway_with_other_feeds_gets_them_at_the_session(w):
    w.slots.feeds_put(DOMAINS, NETS, _checked(w))
    s = _gw(w, lists_hash="ab" * 32)
    sent = [m for m in s.heard() if m.kind == "lists"]
    assert sent and sent[-1].body["hash"] == w.slots.feeds().hash


def test_a_gateway_without_transit_gets_no_feeds(w):
    s = _gw(w, lan_mode=False)
    w.slots.feeds_put(DOMAINS, NETS, _checked(w))
    assert _lists(s.heard()) == []


def test_big_feeds_go_in_parts(w):
    """Тело больше `envelope.CHUNK` — частями `lists_part{i, n}`; собранные части — те же фиды."""
    big = "".join(f"ipset=/h{i:06d}-{os.urandom(12).hex()}.example.org/awg_lan\n" for i in range(12000))
    s = _gw(w)
    s.settle()
    start = len(s.got)
    w.slots.feeds_put(big, NETS, _checked(w))
    parts = [m for m in s.got[start:] + s.settle() if m.kind == "lists_part"]
    assert len(parts) >= 2, "большие фиды ушли одним словом"
    assert [p.body["i"] for p in parts] == list(range(parts[0].body["n"]))
    assert len({p.body["hash"] for p in parts}) == 1 and parts[0].body["hash"] == w.slots.feeds().hash
    assert zblob_of("".join(p.body["z"] for p in parts))["domains"] == big
    assert all(len(p.body["z"]) <= envelope.CHUNK for p in parts)


def test_the_ack_of_the_gateway_is_the_delivery_of_the_feeds(w):
    s = _gw(w)
    w.slots.feeds_put(DOMAINS, NETS, _checked(w))
    s.settle()
    h = w.slots.feeds().hash
    s.send("lists_ack", {"hash": h, "ok": True})
    s.settle()
    assert w.slots.lan(1).lists.state == "ok"
    s.send("lists_ack", {"hash": h, "ok": False, "why": pack_reason("lists", Reason("damaged"))})
    s.settle()
    dl = w.slots.lan(1).lists
    assert dl.state == "failed" and dl.why is not None and (dl.why.family, dl.why.code) == ("lists", "damaged")


def test_an_applied_env_wakes_the_feeds_again_once_per_document(w):
    """Правило 23: после `cfg_ack` с применённым `env` фиды будятся заново — один раз на отпечаток документа."""
    w.slots.feeds_put(DOMAINS, NETS, _checked(w))
    s = _gw(w, lists_hash=w.slots.feeds().hash)
    d = first_doc(s)
    start = len(s.got)
    settled(s, d)
    s.ack(d, applied=["env"])
    s.settle()
    again = [m for m in s.got[start:] if m.kind in ("lists", "lists_ok")]
    assert len(again) == 1, f"после применённого env фиды: {[m.kind for m in again]}"


def test_the_liveness_tick_catches_up_the_deliveries(w):
    """Каждый четвёртый такт живости — досверка доставок шлюзу: VPN-транзит включили, а документ шлюз ещё не
    применил — фиды уезжают тактом, не дожидаясь его ответа."""
    w.slots.feeds_put(DOMAINS, NETS, _checked(w))
    s = _gw(w, lan_mode=False)
    # первое слово сервера уходит раньше, чем части канала узнают о сессии: VPN-транзит включаем после открытия
    # сессии частями (ответ на точку сверки идёт только из цикла слов, а он начинается после открытия)
    s.settle()
    w.live(1)
    with w.admin_acts():
        w.slots.lan_mode(1, True)
    assert _lists(s.heard()) == [], "фиды ушли шлюзу без VPN-транзита"
    start = len(s.got)
    for _ in range(4):
        w.tick("slots.liveness")
    sent = [msg for msg in s.got[start:] + s.settle() if msg.kind == "lists"]
    assert sent and sent[-1].body["hash"] == w.slots.feeds().hash, "досверка доставок тактом живости не идёт"


def test_an_applied_env_wakes_the_own_lists_again(w):
    """Правило 23: после применённого `env` будятся и свои списки — канон уходит снова (шлюз мог отвергнуть
    прежний, пока VPN-транзит у него не стоял)."""
    s = _gw(w)
    s.send("own_ev", {"run": "run-a", "ev": [[1, "a.example.org", "vpn", False]]})
    s.settle()
    d = first_doc(s)
    start = len(s.got)
    settled(s, d)
    assert [msg.kind for msg in s.got[start:]].count("own_set") == 1, "канон после применённого env не ушёл"


def test_the_card_of_another_line_gets_no_feeds(w):
    """Правило 47: фиды слоту чужой линии не идут — доставка «не было»."""
    w.transfer_slot(2, lan=["192.168.60.0/24"], lan_mode=True)
    w.slots.feeds_put(DOMAINS, NETS, _checked(w))
    assert w.slots.lan(2).lists.state == "none"


def test_after_an_applied_env_the_print_of_the_hello_is_not_trusted(w):
    """Раздел env мог выключить транзит и включить снова: принятое прежде стёрто, и «у тебя уже это» — неправда."""
    w.slots.feeds_put(DOMAINS, NETS, _checked(w))
    s = _gw(w, lists_hash=w.slots.feeds().hash)
    d = first_doc(s)
    s.settle()
    start = len(s.got)
    settled(s, d)
    s.ack(d, applied=["env"])
    s.settle()
    assert [m.kind for m in s.got[start:] if m.kind.startswith("lists")] == ["lists"]

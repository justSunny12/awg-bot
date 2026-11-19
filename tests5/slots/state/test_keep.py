"""Копия настроек шлюза на сервере (`slots.md` I.2, I.4 `hello.keep_*`, слова `keep`, `keep_ok`, `keep_none`,
`keep_back`; II.3 `keep`, `keep_block`, `keep_device_moved`; правило 31): сервер хранит блок шлюза в форме
`wire/gwchan/keep` и возвращает его — той же машине молча, другому устройству в слоте вопросом; без полей `keep_*`
в приветствии копией не обмениваются; слот чужой линии копию не теряет.

Цена ошибки: переустановленный шлюз теряет настройки администратора; блок одной машины молча ложится на другую
(чужие правила файервола и ящик); мусор из блока шлюза хранится и возвращается на другие установки; переезд
профилей делает «ту же машину» чужой и шлюз спрашивает то, что должен был вернуть молча.
"""
from __future__ import annotations

import json

import pytest

from awgbot.agent.wire.gwchan import keep
from awgbot.proto.errors import ApiError

from .._make import key, why
from ..cfg._make import Sess, knock

ITEMS = keep.Items(conf={"notify.quiet": True, "monitor.cpu_limit": 90}, fw={"SSH_FILTER": "1"}, mail=None)
AT = "2026-11-19T12:00:00+03:00"


def _block(items=ITEMS):
    return keep.block(items, at=AT)


def _saved(w, n=1):
    """Шлюз со своим блоком: приветствие с отпечатком, ответ сервера, блок — серверу."""
    w.usable_slot(n)
    s = Sess(w, n, keep_hash=keep.print_(ITEMS), keep_new=False, keep_fresh=False)
    s.send("keep", _block())
    s.settle()
    return s


def _keep_words(words):
    return [m for m in words if m.kind in ("keep_ok", "keep_none", "keep_back")]


def test_nothing_is_kept_before_the_gateway_sends_its_block(w):
    w.usable_slot(1)
    assert w.slots.keep_block(1) is None
    k = w.slots.keep(1)
    assert (k.state, k.at, k.asked) == ("none", None, "")


def test_the_block_of_the_gateway_is_kept_with_its_print_and_time(w):
    _saved(w)
    b = w.slots.keep_block(1)
    assert b is not None and b.hash == keep.print_(ITEMS)
    assert b.at is not None and b.device_pub, "блок без происхождения: «та же машина» не узнаётся"
    k = w.slots.keep(1)
    assert (k.state, k.asked) == ("saved", "")


def test_the_server_answers_the_block_with_its_print(w):
    w.usable_slot(1)
    s = Sess(w, 1, keep_hash=keep.print_(ITEMS), keep_new=False, keep_fresh=False)
    s.send("keep", _block())
    got = _keep_words(s.settle())
    assert [(m.kind, m.body.get("hash")) for m in got][-1:] == [("keep_ok", keep.print_(ITEMS))]


def test_a_hello_without_the_keep_fields_exchanges_no_copy(w):
    """Сессия сопряжения и первый старт шлюза — полей `keep_*` нет: сервер ничего о копии не шлёт."""
    _saved(w)
    s = Sess(w, 1)
    assert _keep_words(s.heard()) == [], "копией обменялись без полей keep_* в приветствии"


def test_the_same_print_on_a_new_session_is_just_confirmed(w):
    _saved(w)
    s = Sess(w, 1, keep_hash=keep.print_(ITEMS), keep_new=False, keep_fresh=False)
    got = _keep_words(s.heard())
    assert [m.kind for m in got] == ["keep_ok"], "тот же блок вернули или спросили заново"


def test_the_same_machine_installed_anew_gets_its_block_back_silently(w):
    """Правило 31: та же машина (ключ устройства тот же) после переустановки — блок назад молча (`why: same`),
    карточка не говорит «спрошено»."""
    _saved(w)
    s = Sess(w, 1, keep_hash="", keep_new=True, keep_fresh=True)
    back = [m for m in s.heard() if m.kind == "keep_back"]
    assert len(back) == 1 and back[0].body["why"] == "same"
    assert back[0].body["hash"] == keep.print_(ITEMS) and back[0].body["items"] == _block()["items"]
    assert w.slots.keep(1).state == "saved"


def test_another_device_in_the_slot_is_asked(w):
    """Другое устройство в слоте (переезд слота на другую запись) — блок вопросом (`why: device`), карточка —
    «спрошено: другое устройство»."""
    _saved(w)
    w.slots.device_put(1, w.admin_device("Pi-new"))
    s = Sess(w, 1, keep_hash="", keep_new=True, keep_fresh=True)
    back = [m for m in s.heard() if m.kind == "keep_back"]
    assert [m.body["why"] for m in back] == ["device"], "блок одной машины молча лёг на другую"
    k = w.slots.keep(1)
    assert (k.state, k.asked) == ("asked", "device")


def test_a_moved_device_key_stays_the_same_machine(w):
    """`keep_device_moved`: ключ устройства сменился переездом профилей — блок остаётся блоком «той же машины»."""
    _saved(w)
    old = w.slots.keep_block(1).device_pub
    new = key(0x77)
    w.slots.keep_device_moved(1, old, new)
    assert w.slots.keep_block(1).device_pub == new


def test_a_block_is_kept_in_its_wire_form_only(w):
    """Блок шлюза недоверенный: ключ не по форме, лишний ключ файервола и значение не того вида отброшены —
    хранится и возвращается только форма `keep.clean`."""
    w.usable_slot(1)
    dirty = {"conf": {"notify.quiet": True, "BAD KEY": 1, "x.list": [1, 2]},
             "fw": {"SSH_FILTER": "1", "SSH_PORT": "22"}, "mail": None}
    clean = keep.clean(dirty)
    s = Sess(w, 1, keep_hash=keep.print_(clean), keep_new=False, keep_fresh=False)
    s.raw("keep", {"v": keep.V, "hash": keep.print_(clean), "at": AT, "items": dirty})
    s.settle()
    b = w.slots.keep_block(1)
    assert b is not None and b.hash == keep.print_(clean)
    s2 = Sess(w, 1, keep_hash="", keep_new=True, keep_fresh=True)
    back = [m for m in s2.heard() if m.kind == "keep_back"]
    assert back and back[0].body["items"] == {"conf": dict(clean.conf), "fw": dict(clean.fw), "mail": None}


def test_more_than_the_ceiling_of_keys_is_cut(w):
    w.usable_slot(1)
    many = keep.Items(conf={f"k{i:03d}": i for i in range(keep.CONF_KEYS_MAX + 6)}, fw={}, mail=None)
    s = Sess(w, 1, keep_hash=keep.print_(many), keep_new=False, keep_fresh=False)
    s.raw("keep", {"v": keep.V, "hash": keep.print_(many), "at": AT,
                   "items": {"conf": dict(many.conf), "fw": {}, "mail": None}})
    s.settle()
    s2 = Sess(w, 1, keep_hash="", keep_new=True, keep_fresh=True)
    back = [m for m in s2.heard() if m.kind == "keep_back"]
    assert back and len(back[0].body["items"]["conf"]) <= keep.CONF_KEYS_MAX


def test_the_card_of_another_line_keeps_the_block(w):
    """Слот чужой линии: копия настроек не трогается и читается последней известной."""
    _saved(w)
    knock(w, 1)
    assert w.slots.get(1).usable is False
    b = w.slots.keep_block(1)
    assert b is not None and b.hash == keep.print_(ITEMS)
    assert w.slots.keep(1).state == "saved"


def test_keep_of_a_missing_slot_is_no_slot(w):
    with pytest.raises(ApiError) as e:
        w.slots.keep(6)
    assert why(e) == ("failed", "no_slot")
    with pytest.raises(ApiError) as e:
        w.slots.keep_device_moved(6, key(0x10), key(0x11))
    assert why(e) == ("failed", "no_slot")


# ── ответ на приветствие, когда блока нет ────────────────────────────────────

def test_a_new_install_without_a_block_on_the_server_gets_keep_none(w):
    """Шлюз поставлен с чистого листа (`keep_new`), а блока у сервера нет — `keep_none`: возвращать нечего."""
    w.usable_slot(1)
    s = Sess(w, 1, keep_hash="", keep_new=True, keep_fresh=True)
    assert [(m.kind, dict(m.body)) for m in _keep_words(s.heard())] == [("keep_none", {})]


def test_a_running_gateway_without_a_block_on_the_server_gets_an_empty_confirmation(w):
    """Шлюз со своими настройками (без `keep_new`), а блока у сервера нет — `keep_ok` с пустым отпечатком: шлюз
    пришлёт свой блок."""
    w.usable_slot(1)
    s = Sess(w, 1, keep_hash=keep.print_(ITEMS), keep_new=False, keep_fresh=False)
    assert [(m.kind, dict(m.body)) for m in _keep_words(s.heard())] == [("keep_ok", {"hash": ""})]


def test_the_block_time_is_the_gateway_time_of_taking_it(w):
    """`KeepBlock.at` — момент снятия блока по часам шлюза (поле `at` слова `keep`), а не момент приёма."""
    _saved(w)
    assert w.slots.keep_block(1).at == AT


def test_the_same_machine_not_from_a_clean_slate_is_asked_without_a_kind(w):
    """Та же машина, поставленная не с чистого листа (`keep_fresh = false`), — блок назад вопросом без вида:
    карточка «спрошено», вид пуст."""
    _saved(w)
    s = Sess(w, 1, keep_hash="", keep_new=True, keep_fresh=False)
    back = [m for m in s.heard() if m.kind == "keep_back"]
    assert [m.body["why"] for m in back] == ["same"]
    k = w.slots.keep(1)
    assert (k.state, k.asked) == ("asked", "")


# ── после восстановления сервера ─────────────────────────────────────────────

def _restored(w, n=1, offer_from="2026-11-01T03:00:00+03:00"):
    """Отметка «предложить шлюзу блок из копии» — так её кладёт восстановление копии сервера: `offer = "restore"`
    и момент копии `offer_from` в блоке слота, вопрос снят."""
    from awgbot.agent.kernel.state import State
    with w.kernel.tx(immediate=True, owner="slots"):
        st = State(w.kernel, "st_slots", owner="slots", strict=True)
        block = json.loads(st.get(f"gwkeep_{n}") or "{}")
        block.pop("asked", None)
        block.update(offer="restore", offer_from=offer_from)
        st.put(f"gwkeep_{n}", json.dumps(block))


def test_after_a_restore_the_block_from_the_copy_is_offered_as_a_question(w):
    """Правило 31: после восстановления сервера блок из копии — шлюзу вопросом (`why: restore`, `from` — момент
    копии), карточка «спрошено: после восстановления»."""
    s = _saved(w)
    s.close()
    _restored(w)
    s2 = Sess(w, 1, keep_hash="ab" * 8, keep_new=False, keep_fresh=False)
    back = [m for m in s2.heard() if m.kind == "keep_back"]
    assert [(m.body["why"], m.body["hash"], m.body["from"]) for m in back] == [
        ("restore", keep.print_(ITEMS), "2026-11-01T03:00:00+03:00")]
    assert back[0].body["other"] is False, "та же машина названа другим устройством"
    k = w.slots.keep(1)
    assert (k.state, k.asked) == ("asked", "restore")


def test_after_a_restore_the_same_block_on_the_gateway_is_just_confirmed(w):
    """Шлюз уже держит блок из копии (тот же отпечаток) — `keep_ok`, отметка восстановления снята."""
    s = _saved(w)
    s.close()
    _restored(w)
    s2 = Sess(w, 1, keep_hash=keep.print_(ITEMS), keep_new=False, keep_fresh=False)
    assert [(m.kind, dict(m.body)) for m in _keep_words(s2.heard())] == [("keep_ok", {"hash": keep.print_(ITEMS)})]
    assert w.slots.keep(1).state == "saved"


# ── вопрос о копии шлюзу без бота ────────────────────────────────────────────

def _saved_without_bot(w, *, adapters=()):
    """Шлюз со своим блоком и снимком без адаптеров Telegram (своего бота нет — спросить в чате шлюза некому);
    `adapters` — адаптеры снимка (бот у шлюза есть)."""
    s = _saved(w)
    s.snap(adapters=list(adapters))
    s.settle()
    s.close()
    return s


def _awaited(w):
    return [e for e in w.events("slots").of("evt_gateway_answer_awaited")]


def _asked_by_another_device(w, *, moved=True):
    """Устройство слота сменилось (`moved`), шлюз пришёл чистой установкой: блок прежней машины — вопросом."""
    if moved:
        w.slots.device_put(1, w.admin_device("Pi-new"))
    s = Sess(w, 1, keep_hash="", keep_new=True, keep_fresh=True)
    back = [m for m in s.heard() if m.kind == "keep_back"]
    assert [m.body["why"] for m in back] == ["device"], "блок прежней машины не пришёл вопросом"
    return s


def test_a_gateway_without_a_bot_asked_about_the_copy_is_said_once(w):
    """Правило 28: у шлюза без бота вопрос о копии настроек ждёт человека на самом шлюзе — сервер говорит одним
    событием `answer_awaited{keep}` со ссылкой на слот; без него администратор не узнает, что шлюз ждёт ответа."""
    _saved_without_bot(w)
    _asked_by_another_device(w)
    got = _awaited(w)
    assert [(e.variant, e.fields["slot"]) for e in got] == [("keep", {"id": 1, "name": w.slots.get(1).name})], got


def test_the_same_question_again_is_silent(w):
    """Шлюз переподключился с тем же вопросом (та же чистая установка, тот же блок) — второго события нет."""
    _saved_without_bot(w)
    _asked_by_another_device(w).close()
    _asked_by_another_device(w, moved=False)
    assert [e.variant for e in _awaited(w)] == ["keep"], "один и тот же вопрос сказан дважды"


def test_the_answer_of_the_gateway_withdraws_the_waiting_question(w):
    """Человек ответил на шлюзе — шлюз шлёт серверу свой блок (`keep`), сервер отвечает `keep_ok`: вопрос снят,
    ждущее событие отозвано своей нитью, копия — «сохранена»."""
    _saved_without_bot(w)
    s = _asked_by_another_device(w)
    assert w.slots.keep(1).state == "asked"
    w.events("slots").withdrawn.clear()
    s.send("keep", _block())
    got = _keep_words(s.settle())
    assert [m.kind for m in got] == ["keep_ok"]
    threads = [t for t, _ in w.events("slots").withdrawn]
    assert "gateway_answer:1:keep" in threads, f"ответ шлюза не снял ждущий вопрос: {threads}"
    assert w.slots.keep(1).state == "saved"
    assert [e.variant for e in _awaited(w)] == ["keep"], "ответ шлюза породил новое событие ожидания"


def test_a_gateway_with_its_bot_is_not_said_about_the_copy(w):
    """У шлюза со своим ботом вопрос задаёт его бот — сервер молчит, карточка всё равно «спрошено»."""
    from ..cfg._make import ADAPTERS
    _saved_without_bot(w, adapters=ADAPTERS)
    _asked_by_another_device(w)
    assert _awaited(w) == [], "сервер продублировал вопрос бота шлюза"
    assert w.slots.keep(1).state == "asked"


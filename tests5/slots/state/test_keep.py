"""Копия настроек шлюза на сервере (`hello.keep_*`, слова `keep`, `keep_ok`, `keep_none`,
`keep_back`; `keep`, `keep_block`, `keep_device_moved`): сервер хранит блок шлюза в форме
`wire/gwchan/keep` и возвращает его новой установке (той же машине и другому устройству в слоте; переносить ли на
другое — решено при выдаче команды замены); блока с настройками нет — `keep_none` со счётом месяца линка; без полей
`keep_*` в приветствии копией не обмениваются; приветствие блок не пишет; слот чужой линии копию не теряет.

Цена ошибки: переустановленный шлюз теряет настройки администратора; мусор из блока шлюза хранится и возвращается на
другие установки; переезд профилей делает «ту же машину» чужой; новое устройство без перенесённых настроек начинает
счёт месяца линка с нуля; приветствие оставляет в блоке метку, которую никто не снимет.
"""
from __future__ import annotations

import pytest

from awgbot.agent.wire.gwchan import keep
from awgbot.proto.errors import ApiError

from .._make import key, why
from ..cfg._make import Sess, knock

ITEMS = keep.Items(fw={"SSH_FILTER": "1", "ADMIN_IPS_EXTRA": "192.0.2.7"})
AT = "2026-11-19T12:00:00+03:00"


def _block(items=ITEMS):
    return keep.block(items, at=AT)


def _saved(w, n=1):
    """Шлюз со своим блоком: приветствие с отпечатком, ответ сервера, блок — серверу."""
    w.usable_slot(n)
    s = Sess(w, n, keep_hash=keep.print_(ITEMS), keep_new=False)
    s.send("keep", _block())
    s.settle()
    return s


COUNT = keep.Traffic(month="2026-11", rx=500, tx=200)
COUNT_WIRE = {"month": "2026-11", "rx": 500, "tx": 200}


def _ctx(w):
    return w.built.api._ctx


def _raw(w, n=1):
    return _ctx(w).store.state.text("gwkeep", n)


def _raw_put(w, block, n=1):
    ctx = _ctx(w)
    with ctx.store.tx():
        ctx.store.state.put_json("gwkeep", block, n)


def _saved_with_count(w, n=1):
    w.usable_slot(n)
    s = Sess(w, n, keep_hash=keep.print_(ITEMS), keep_new=False)
    s.send("keep", keep.block(ITEMS, at=AT, traffic=COUNT))
    s.settle()
    s.close()
    return s


def _keep_words(words):
    return [m for m in words if m.kind in ("keep_ok", "keep_none", "keep_back")]


def test_nothing_is_kept_before_the_gateway_sends_its_block(w):
    w.usable_slot(1)
    assert w.slots.keep_block(1) is None
    k = w.slots.keep(1)
    assert (k.state, k.at) == ("none", None)


def test_the_block_of_the_gateway_is_kept_with_its_print_and_time(w):
    _saved(w)
    b = w.slots.keep_block(1)
    assert b is not None and b.hash == keep.print_(ITEMS)
    assert b.at is not None and b.device_pub, "блок без происхождения: «та же машина» не узнаётся"
    k = w.slots.keep(1)
    assert k.state == "saved"


def test_the_server_answers_the_block_with_its_print(w):
    w.usable_slot(1)
    s = Sess(w, 1, keep_hash=keep.print_(ITEMS), keep_new=False)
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
    s = Sess(w, 1, keep_hash=keep.print_(ITEMS), keep_new=False)
    got = _keep_words(s.heard())
    assert [m.kind for m in got] == ["keep_ok"], "тот же блок вернули или спросили заново"


def test_the_same_machine_installed_anew_gets_its_block_back_silently(w):
    """Правило 31: та же машина (ключ устройства тот же) после переустановки — блок назад молча (`why: same`),
    копия остаётся «сохранена»."""
    _saved(w)
    s = Sess(w, 1, keep_hash="", keep_new=True)
    back = [m for m in s.heard() if m.kind == "keep_back"]
    assert len(back) == 1 and back[0].body["why"] == "same"
    assert "from" not in back[0].body, "момент резервной копии в слове, которое о ней не говорит"
    assert back[0].body["hash"] == keep.print_(ITEMS) and back[0].body["items"] == _block()["items"]
    assert w.slots.keep(1).state == "saved"


def test_another_device_in_the_slot_gets_the_block_of_the_former_one(w):
    """Другое устройство в слоте (переезд слота на другую запись; замена с выбором «перенести») — блок назад
    (`why: device`), копия остаётся «сохранена»."""
    _saved(w)
    w.slots.device_put(1, w.admin_device("Pi-new"))
    s = Sess(w, 1, keep_hash="", keep_new=True)
    back = [m for m in s.heard() if m.kind == "keep_back"]
    assert [m.body["why"] for m in back] == ["device"]
    assert "from" not in back[0].body, "момент резервной копии в слове, которое о ней не говорит"
    assert w.slots.keep(1).state == "saved"


def test_a_moved_device_key_stays_the_same_machine(w):
    """`keep_device_moved`: ключ устройства сменился переездом профилей — блок остаётся блоком «той же машины»."""
    _saved(w)
    old = w.slots.keep_block(1).device_pub
    new = key(0x77)
    w.slots.keep_device_moved(1, old, new)
    assert w.slots.keep_block(1).device_pub == new


def test_a_block_is_kept_in_its_wire_form_only(w):
    """Блок шлюза недоверенный: прежние поля настроек и почты, лишний ключ файервола и значение не по форме
    отброшены — хранится и возвращается только форма `keep.clean`."""
    w.usable_slot(1)
    dirty = {"conf": {"notify.quiet": True}, "fw": {"SSH_FILTER": "1", "SSH_PORT": "22", "SSH_ALLOW": "a;b"},
             "mail": {"login": "box@example.org", "password": "DUMMY-mail-password"}}
    clean = keep.clean(dirty)
    s = Sess(w, 1, keep_hash=keep.print_(clean), keep_new=False)
    s.raw("keep", {"v": keep.V, "hash": keep.print_(clean), "at": AT, "items": dirty})
    s.settle()
    b = w.slots.keep_block(1)
    assert b is not None and b.hash == keep.print_(clean)
    s2 = Sess(w, 1, keep_hash="", keep_new=True)
    back = [m for m in s2.heard() if m.kind == "keep_back"]
    assert back and back[0].body["items"] == {"fw": dict(clean.fw)} == {"fw": {"SSH_FILTER": "1"}}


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
    s = Sess(w, 1, keep_hash="", keep_new=True)
    assert [(m.kind, dict(m.body)) for m in _keep_words(s.heard())] == [("keep_none", {})]


def test_a_running_gateway_without_a_block_on_the_server_gets_an_empty_confirmation(w):
    """Шлюз со своими настройками (без `keep_new`), а блока у сервера нет — `keep_ok` с пустым отпечатком: шлюз
    пришлёт свой блок."""
    w.usable_slot(1)
    s = Sess(w, 1, keep_hash=keep.print_(ITEMS), keep_new=False)
    assert [(m.kind, dict(m.body)) for m in _keep_words(s.heard())] == [("keep_ok", {"hash": ""})]


def test_the_block_time_is_the_gateway_time_of_taking_it(w):
    """`KeepBlock.at` — момент снятия блока по часам шлюза (поле `at` слова `keep`), а не момент приёма."""
    _saved(w)
    assert w.slots.keep_block(1).at == AT


def test_the_same_machine_with_another_print_gets_its_block_back_with_the_count(w):
    """Та же машина, новая установка с другим отпечатком (поставлена не с чистого листа или правлена) — блок назад
    (`why: same`) со счётом месяца: применять ли настройки, решает шлюз по своей чистоте, счёт едет всегда."""
    _saved_with_count(w)
    s = Sess(w, 1, keep_hash=keep.print_(keep.Items(fw={"SSH_FILTER": "0"})), keep_new=True)
    back = [m for m in s.heard() if m.kind == "keep_back"]
    assert [(m.body["why"], m.body.get("traffic")) for m in back] == [("same", COUNT_WIRE)]


def test_the_same_machine_with_the_same_print_is_just_confirmed(w):
    _saved(w)
    s = Sess(w, 1, keep_hash=keep.print_(ITEMS), keep_new=True)
    assert [(m.kind, dict(m.body)) for m in _keep_words(s.heard())] == [("keep_ok", {"hash": keep.print_(ITEMS)})]


def test_a_block_with_only_the_count_answers_a_new_install_with_keep_none_and_the_count(w):
    """Замена без переноса оставила в блоке только счёт месяца — новая установка получает `keep_none` с ним."""
    w.usable_slot(1)
    _raw_put(w, {"traffic": COUNT_WIRE})
    s = Sess(w, 1, keep_hash="", keep_new=True)
    assert [(m.kind, dict(m.body)) for m in _keep_words(s.heard())] == [("keep_none", {"traffic": COUNT_WIRE})]
    assert w.slots.keep(1).state == "none"


@pytest.mark.parametrize("fields", [
    {"keep_hash": "", "keep_new": True},
    {"keep_hash": "", "keep_new": True, "moved": True},
    {"keep_hash": keep.print_(ITEMS), "keep_new": False},
])
def test_the_hello_writes_nothing_into_the_block(w, fields):
    fields = dict(fields)
    _saved_with_count(w)
    if fields.pop("moved", False):
        w.slots.device_put(1, w.admin_device("Pi-new"))
    before = _raw(w)
    Sess(w, 1, **fields).heard()
    assert _raw(w) == before, "приветствие записало в блок"


def test_a_block_with_a_former_question_mark_reads_as_saved(w):
    """Ключ `asked` в блоке (4.2 и сборки до 5.0.0) не читается."""
    _saved(w)
    _raw_put(w, {**_ctx(w).store.state.obj("gwkeep", 1), "asked": "device"})
    assert w.slots.keep(1).state == "saved"


# ── после восстановления сервера ─────────────────────────────────────────────

def test_a_block_from_the_server_copy_is_confirmed_and_the_own_block_of_the_gateway_replaces_it(w):
    """Блок слота, который восстановление сервера оставило из копии (без пометок), на приветствие шлюза с другим
    отпечатком — `keep_ok` с отпечатком блока, а не вопрос; присланное шлюзом своё сервер сохраняет."""
    s = _saved(w)
    s.close()
    own = keep.Items(fw={"SSH_FILTER": "0"})
    s2 = Sess(w, 1, keep_hash=keep.print_(own), keep_new=False)
    assert [(m.kind, dict(m.body)) for m in _keep_words(s2.heard())] == [("keep_ok", {"hash": keep.print_(ITEMS)})]
    assert w.slots.keep(1).state == "saved"
    s2.send("keep", _block(own))
    got = _keep_words(s2.settle())
    assert [(m.kind, m.body.get("hash")) for m in got][-1:] == [("keep_ok", keep.print_(own))]
    b = w.slots.keep_block(1)
    assert b is not None and b.hash == keep.print_(own), "своё шлюза не легло поверх блока из копии"

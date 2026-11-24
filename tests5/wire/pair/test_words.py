"""Слова канала пары серверов (`agent/wire/pair/words.py`, `st.py`, `jrn.py`): тип на вид, кто вправе слать,
строгий разбор, постоянная часть первого слова и `need_release`.

Цена ошибки: вид, который одна сторона собирает, а вторая не разбирает, — переезд или журнал стоят; принятое
лишнее поле или не тот тип — стороны одной линии говорят разными словами, и порча идёт в автоматы резерва;
слово, принятое не с той стороны (`pair_ok` от принявшего), — сопряжение под чужие ключи; первое слово другой
линии, которое разбирается целиком, — новая линия не вправе менять ничего, кроме постоянной части, а сервер
старой линии рвётся на её словах вместо ответа «нужен выпуск».
"""
from __future__ import annotations

import dataclasses
import typing

import pytest

from awgbot.agent.wire.pair import words as w
from awgbot.agent.wire.quorum import words as qw
from tests5.wire.pair import _make as M

WORDS = M.pair_words()
KINDS = tuple(w.KINDS)


def _sender_side(kind: str) -> str:
    snd = w.SENDER[kind]
    return "inviter" if snd == "both" else snd


def _other_side(kind: str) -> str:
    return "acceptor" if w.SENDER[kind] == "inviter" else "inviter"


# ── словарь ──────────────────────────────────────────────────────────────────

def test_dictionary_is_closed_and_every_kind_has_a_sample():
    assert len(w.KINDS) == 52
    assert set(w.KINDS) == set(w.SENDER) == set(WORDS)
    assert set(typing.get_args(w.Word)) == set(w.KINDS.values())


@pytest.mark.parametrize("kind", KINDS)
def test_kind_constant_matches_the_wire_name(kind):
    assert w.KINDS[kind].KIND == kind


def test_who_sends_what():
    assert {k for k, v in w.SENDER.items() if v == "acceptor"} == {"hello", "pair_hello", "pair_admin"}
    assert {k for k, v in w.SENDER.items() if v == "inviter"} == {"pair_eph", "pair_wrong", "pair_ok"}


def test_episode_and_journal_sets():
    assert w.EPISODE == {"go_req", "open_eph", "go", "up", "down", "released", "taken", "back_req", "back", "relay",
                         "wiped", "evict", "resume", "pult_back"}
    for k in w.EPISODE:
        names = {f.name for f in dataclasses.fields(w.KINDS[k])}
        assert {"ep", "n"} <= names, f"эпизодное слово {k} без ep и n"
    assert w.JRN == {"jev", "jcnt", "jack", "jneed", "jstale", "jcack", "jtail", "jtail_ok", "jc9none"}
    assert not w.JRN & w.EPISODE and not {k for k in w.KINDS if k.startswith("q") or k.startswith("ask")} & w.EPISODE


def test_quorum_words_are_the_quorum_types():
    for k in ("qmem", "qmem_ok", "qprobe", "qkeys", "qkeys_ok", "qview", "qstate", "qpause"):
        assert w.KINDS[k] is qw.QKINDS[k]


def test_no_capability_flags_or_prior_forms():
    for name in ("OPTIONAL", "PAIR_OPTIONAL", "kinds_for", "CAPS_PRIOR", "BELOW_FLOOR", "PAIR_FLOOR", "GUEST_EXTRA",
                 "prior_caps", "speaks"):
        assert not hasattr(w, name), f"прежняя форма {name} в проводе пары"
    assert "caps" not in {f.name for f in dataclasses.fields(w.Hello)}
    assert "caps" not in {f.name for f in dataclasses.fields(w.PairHello)}
    assert "floor" not in {f.name for f in dataclasses.fields(w.KINDS["st"])}


# ── круговой проход ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("kind", KINDS)
def test_every_kind_round_trips_with_all_fields(kind):
    word = WORDS[kind]
    k, body = w.encode(word)
    assert k == kind
    assert w.decode(k, body, _sender_side(kind)) == word


@pytest.mark.parametrize("kind", KINDS)
def test_every_kind_round_trips_without_optional_fields_and_none_is_not_on_the_wire(kind):
    word = M.bare(WORDS[kind])
    k, body = w.encode(word)
    assert None not in body.values(), f"{kind}: поле None легло на провод"
    assert w.decode(k, body, _sender_side(kind)) == word


def test_wire_names_of_renamed_fields():
    _, st = w.encode(WORDS["st"])
    assert "self" in st and "host" not in st and "in" in st and "inn" not in st
    _, jev = w.encode(WORDS["jev"])
    assert "from" in jev and "frm" not in jev
    _, jneed = w.encode(WORDS["jneed"])
    assert jneed["from"] == 5


def test_envelope_names_are_not_used_by_fields():
    """`t`, `seq`, `ts`, «_» заняты конвертом: ни одно поле слова их не занимает (порог многочлена — `thr`)."""
    for kind, word in WORDS.items():
        _, body = w.encode(word)
        assert not {"t", "seq", "ts", "_"} & set(body), f"{kind}: поле занимает имя конверта"
    _, qk = w.encode(WORDS["qkeys"])
    assert qk["thr"] == 2


# ── отказы разбора ───────────────────────────────────────────────────────────

def test_unknown_kind_is_unknown():
    with pytest.raises(w.WireError) as e:
        w.decode("zz_future", {}, "inviter")
    assert e.value.code == "unknown"


@pytest.mark.parametrize("kind", [k for k in KINDS if w.SENDER[k] != "both"])
def test_a_kind_from_the_wrong_side_is_side(kind):
    _, body = w.encode(WORDS[kind])
    with pytest.raises(w.WireError) as e:
        w.decode(kind, body, _other_side(kind))
    assert e.value.code == "side" and e.value.kind == kind


@pytest.mark.parametrize("kind", [k for k in KINDS if k != "gone"])
def test_an_extra_field_is_extra(kind):
    _, body = w.encode(WORDS[kind])
    with pytest.raises(w.WireError) as e:
        w.decode(kind, {**body, "zz": 1}, _sender_side(kind))
    assert e.value.code == "extra" and e.value.field == "zz"


def test_an_extra_field_on_gone_is_extra():
    with pytest.raises(w.WireError) as e:
        w.decode("gone", {"zz": 1}, "inviter")
    assert e.value.code == "extra"


RENAMED = {"host": "self", "inn": "in", "frm": "from"}       # имена провода (`encode`: «from», «in», «self»)


def _required(kind: str) -> list[str]:
    """Обязательные поля вида — поля типа без умолчания, именами провода (по договору, без вызова тела)."""
    return [RENAMED.get(f.name, f.name) for f in dataclasses.fields(w.KINDS[kind])
            if f.default is dataclasses.MISSING and f.default_factory is dataclasses.MISSING]


@pytest.mark.parametrize("kind,field", [(k, f) for k in KINDS for f in _required(k)])
def test_a_missing_required_field_is_missing(kind, field):
    _, body = w.encode(M.bare(WORDS[kind]))
    body.pop(field)
    with pytest.raises(w.WireError) as e:
        w.decode(kind, body, _sender_side(kind))
    assert e.value.code == "missing" and e.value.field == field


@pytest.mark.parametrize("kind,field", [(k, f) for k in KINDS for f in _required(k)])
def test_a_field_of_the_wrong_type_is_type(kind, field):
    _, body = w.encode(M.bare(WORDS[kind]))
    v = body[field]
    body[field] = {"x": 1} if not isinstance(v, dict) else "x"
    with pytest.raises(w.WireError) as e:
        w.decode(kind, body, _sender_side(kind))
    assert e.value.code in ("type", "value") and e.value.field.split(".")[0] in (field, ""), (e.value.code,
                                                                                         e.value.field)


def test_bool_is_not_an_int_and_int_is_not_a_bool():
    _, body = w.encode(WORDS["pair_wrong"])
    with pytest.raises(w.WireError) as e:
        w.decode("pair_wrong", {**body, "left": True}, "inviter")
    assert e.value.code == "type"
    _, body = w.encode(WORDS["pair_hello"])
    with pytest.raises(w.WireError) as e:
        w.decode("pair_hello", {**body, "gw": 1}, "acceptor")
    assert e.value.code == "type"


@pytest.mark.parametrize("kind,field,limit", [("pair_hello", "name", 64), ("hello", "version", 24),
                                              ("pair_ok", "sealed", 4096), ("go", "sealed", 384),
                                              ("relay", "until", 32)])
def test_a_string_over_its_ceiling_is_long(kind, field, limit):
    _, body = w.encode(WORDS[kind])
    body[field] = "a" * (limit + 1)
    with pytest.raises(w.WireError) as e:
        w.decode(kind, body, _sender_side(kind))
    assert e.value.code == "long" and e.value.field == field


def test_a_list_over_its_ceiling_is_long():
    _, body = w.encode(WORDS["pair_hello"])
    body["ports"] = [1, 2, 3, 4, 5]
    with pytest.raises(w.WireError) as e:
        w.decode("pair_hello", body, "acceptor")
    assert e.value.code == "long"


@pytest.mark.parametrize("kind,field,value", [("pair_refused", "code", "version"), ("ask", "kind", "button"),
                                              ("ask_no", "reason", "quorum_off"), ("pkg_bad", "code", "zz"),
                                              ("go_req", "kind", "zz"), ("ack", "ep", "0123"), ("ack", "n", 0),
                                              ("ack", "ep", "0123456789abcdef0")])
def test_a_value_outside_its_form_is_refused(kind, field, value):
    _, body = w.encode(WORDS[kind])
    body[field] = value
    with pytest.raises(w.WireError) as e:
        w.decode(kind, body, _sender_side(kind))
    assert e.value.code in ("value", "long"), e.value.code


def test_wire_error_has_no_text():
    e = w.WireError("extra", "st", "zz")
    assert (e.code, e.kind, e.field) == ("extra", "st", "zz")


# ── закрытые перечни кодами (правило 5: причины — кодами, не текстом) ────────

def test_reasons_are_codes():
    assert set(typing.get_args(w.PairRefusal)) == {"expired", "own", "not_ready", "awg_gen", "same_base", "form",
                                                   "busy", "cancel", "code", "nogw"}
    assert set(typing.get_args(w.PkgFault)) == {"parts", "size", "print", "format", "store", "busy", "other"}
    assert set(typing.get_args(w.AskNoCode)) == {"quorum", "busy"}
    assert "reason" not in {f.name for f in dataclasses.fields(w.Down)}, "down.reason текстом"
    assert {f.name for f in dataclasses.fields(w.Down)} >= {"code", "sub", "detail", "rec"}
    assert "k" not in {f.name for f in dataclasses.fields(w.Go)}, "ключ пакета открытым в go"


# ── первое слово: постоянная часть ───────────────────────────────────────────

@pytest.mark.parametrize("kind", ["hello", "pair_hello"])
def test_peek_line_reads_release_and_line_of_the_first_word(kind):
    _, body = w.encode(WORDS[kind])
    assert w.peek_line(kind, body) == ("5.0.0", "5.0.0")


def test_peek_line_of_a_guest_hello():
    from awgbot.agent.wire.pair import guest
    _, body = guest.encode(M.guest_words()["hello"])
    assert w.peek_line("hello", body) == ("5.0.0", "5.0.0")


def test_peek_line_does_not_parse_the_rest():
    """Другая линия вправе менять всё, кроме `version` и `line`: остальное тело peek не трогает."""
    body = {"version": "6.0.0", "line": "6.0.0", "brand_new": [1, 2], "nonce": 5}
    assert w.peek_line("hello", body) == ("6.0.0", "6.0.0")
    assert w.peek_line("pair_hello", body) == ("6.0.0", "6.0.0")


@pytest.mark.parametrize("kind,body", [
    ("st", {"version": "5.0.0", "line": "5.0.0"}), ("ping", {"version": "5.0.0", "line": "5.0.0"}),
    ("hello", {"version": "5.0.0"}), ("hello", {"line": "5.0.0"}), ("hello", {"version": 5, "line": "5.0.0"}),
    ("hello", {"version": "5.0.0", "line": "x" * 25}), ("hello", {}),
    ("hello", {"nonce": "ab", "caps": ["pair1", "id1"], "version": "4.2.0"})])
def test_peek_line_of_not_a_first_word_or_without_the_constant_part_is_none(kind, body):
    assert w.peek_line(kind, body) is None


def test_need_release_constant_form():
    """Форма `need_release{need, line}` — постоянная часть провода всех линий 5.x: этот эталон не меняется
    между линиями (сторона другой линии обязана её прочесть)."""
    assert [f.name for f in dataclasses.fields(w.NeedRelease)] == ["need", "line"]
    assert w.encode(w.NeedRelease(need="5.1.0", line="5.0.0")) == ("need_release", {"need": "5.1.0", "line": "5.0.0"})
    assert w.decode("need_release", {"need": "5.1.0", "line": "5.0.0"}, "acceptor") == \
        w.NeedRelease(need="5.1.0", line="5.0.0")
    assert w.SENDER["need_release"] == "both"
    assert [f.name for f in dataclasses.fields(w.Hello)] == ["version", "line"]


def test_decode_does_not_compare_lines():
    """Сверка линий — дело сеанса: `decode` слова другой линии не отвергает."""
    word = w.Hello(version="9.9.9", line="9.0.0")
    assert w.decode(*w.encode(word), "acceptor") == word


# ── прочее ───────────────────────────────────────────────────────────────────

def test_constants():
    assert (w.PROTO, w.DEFAULT_PORT, w.CHUNK_BYTES, w.MAX_CHUNKS, w.MAX_LINE) == ("pair", 8788, 65536, 256, 262144)
    assert w.MAX_BLOB == 2 * w.CHUNK_BYTES


@pytest.mark.parametrize("cidr,want", [("10.99.1.0/30", ("10.99.1.1", "10.99.1.2")), ("10.99.1.0/29", ("", "")),
                                       ("garbage", ("", "")), ("fd00::/126", ("", ""))])
def test_pair_hosts(cidr, want):
    got = w.pair_hosts(cidr)
    assert got == want, f"{got} (4.2.0: util/pairproto.pair_hosts — принявший .1, пригласивший .2)"


def test_chunks():
    blob = "ab" * (w.MAX_BLOB + 10)
    parts = w.chunks(blob)
    assert "".join(parts) == blob and all(len(p) <= w.MAX_BLOB for p in parts)
    with pytest.raises(w.WireError) as e:
        w.chunks("a" * (w.MAX_BLOB * w.MAX_CHUNKS + 1))
    assert e.value.code == "long"


# ── нонс сессии — поле конверта ──────────────────────────────────────────────

@pytest.mark.parametrize("kind", ["hello", "pair_hello", "st", "pair_eph", "pair_refused", "need_release"])
def test_the_first_word_of_either_side_may_carry_the_session_nonce(kind):
    """Нонс стороны едет в её первом слове, каким бы оно ни было: словарь поля не знает и не отвергает — иначе
    ответившая сторона не смогла бы назвать свой нонс, и слова начавшего шли бы без привязки к сессии."""
    _, body = w.encode(WORDS[kind])
    assert "nonce" not in body, "нонс кладёт сеанс, а не словарь"
    assert w.decode(kind, {**body, "nonce": "DUMMY"}, _sender_side(kind)) == WORDS[kind]


@pytest.mark.parametrize("kind", ["hello", "state", "addr", "need_release"])
def test_the_first_word_of_either_side_of_the_guest_channel_may_carry_the_nonce(kind):
    from awgbot.agent.wire.pair import guest
    words = M.guest_words()
    _, body = guest.encode(words[kind])
    assert "nonce" not in body
    side = "gateway" if guest.SENDER[kind] in ("gateway", "both") else "reserve"
    assert guest.decode(kind, {**body, "nonce": "DUMMY"}, side) == words[kind]



def test_an_integer_beyond_64_bits_is_refused():
    """Целое провода ляжет в базу: значение вне 64 бит — отказ формы, а не исключение при записи."""
    _, body = w.encode(WORDS["pair_wrong"])
    for huge in (2 ** 63, -(2 ** 63) - 1, 2 ** 70):
        with pytest.raises(w.WireError) as e:
            w.decode("pair_wrong", {**body, "left": huge}, _sender_side("pair_wrong"))
        assert e.value.code == "value" and e.value.field == "left"


def test_the_spare_route_reasons_keep_the_one_about_the_peer_using_my_gateways():
    """Причина «сама ходит через шлюзы второй стороны» была в 4.2.0 и видна человеку — в перечне провода она есть."""
    from awgbot.agent.wire.pair import st
    assert set(typing.get_args(st.RfWhy)) == {"off", "no_gw", "rt_off", "down", "peer"}


def test_peek_name_is_best_effort():
    assert w.peek_name({"name": "gamma"}) == "gamma"
    assert w.peek_name({"name": 5}) == "" and w.peek_name({}) == "" and w.peek_name({"name": "x" * 65}) == ""

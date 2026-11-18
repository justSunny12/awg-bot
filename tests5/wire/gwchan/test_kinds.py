"""Словарь слов канала шлюза (`agent/wire/gwchan/kinds.py`): каждое слово собирается и разбирается, первое слово
стороны читается до разбора тела, чужая форма — `None`, закрытая строка `u42`.

Цена ошибки: слово, которое одна сторона собирает, а другая не разбирает, — доставка стоит молча; обязательное
поле без проверки формы — мусор в применении; лишнее поле, ставшее отказом, — более ранний выпуск той же линии
рвёт сессию с более поздним; чужая форма, принятая за другую линию, — сервер отвечает шлюзу 4.2.x словом своей
формы, и тот стучится каждые несколько секунд (Н-20); слово другой линии, принятое за чужую форму, — шлюз не
узнаёт, что ему нужен выпуск.
"""
from __future__ import annotations

import typing

import pytest

from awgbot.agent.wire.gwchan import forms, kinds
from tests5.wire import _vectors as V
from tests5.wire.gwchan import _make as M

ALL = tuple(kinds.WORDS)


def _required(kind: str) -> list[str]:
    return [f for f, spec in kinds.WORDS[kind].fields.items() if spec.need and f != "*"]


def _optional(kind: str) -> list[str]:
    return [f for f, spec in kinds.WORDS[kind].fields.items() if not spec.need]


def _raw(kind: str, body: dict) -> dict:
    """Тело после `envelope.unpack`: вид, номер и время конверта рядом с полями."""
    return {"t": kind, "seq": 5, "ts": V.NOW, **body}


# ── словарь как данные ───────────────────────────────────────────────────────

def test_kind_literal_and_words_are_the_same_closed_list():
    assert set(typing.get_args(kinds.Kind)) == set(kinds.WORDS), "вид без строки словаря или строка без вида"


def test_every_word_has_a_sample_in_the_tests():
    assert set(M.KINDS_WITH_BODY) == set(kinds.WORDS), "у слова словаря нет образца тела в тестах"


def test_form_names_are_exactly_the_forms_named_by_the_words():
    named = {spec.form for w in kinds.WORDS.values() for spec in w.fields.values()}
    assert named <= set(forms.FORM_NAMES), f"форма без имени: {named - set(forms.FORM_NAMES)}"
    assert set(forms.FORM_NAMES) <= named, f"имя формы, которое не называет ни одно слово: {set(forms.FORM_NAMES) - named}"
    assert len(forms.FORM_NAMES) == len(set(forms.FORM_NAMES))


def test_take_knows_exactly_the_form_names():
    with pytest.raises(KeyError):
        forms.take("no_such_form", 1)


def test_kinds_by_side_split_the_dictionary():
    gw, srv = set(kinds.kinds("gateway")), set(kinds.kinds("server"))
    assert gw | srv == set(kinds.WORDS) and not gw & srv
    assert gw == {k for k, w in kinds.WORDS.items() if w.side == "gateway"}
    assert {"hello", "snap", "delta", "cfg_ack", "qview", "u42_state", "rst_part", "claim"} <= gw
    assert {"role", "need_release", "cfg", "join_eph", "join_refused", "qask", "u42_wait", "u42_back"} <= srv


@pytest.mark.parametrize("kind", ALL)
def test_family_of_every_kind(kind):
    assert kinds.family(kind) == kinds.WORDS[kind].family


def test_padding_of_snapshot_document_and_view():
    assert kinds.WORDS["snap"].pad == 512 and kinds.WORDS["cfg"].pad == 512
    assert kinds.WORDS["delta"].pad == 256 and kinds.WORDS["qview"].pad == 256


def test_first_words_of_the_sides():
    assert "first" in kinds.WORDS["hello"].phase and "join" in kinds.WORDS["hello"].phase
    for k in ("role", "need_release", "join_eph"):
        assert "first" in kinds.WORDS[k].phase and kinds.WORDS[k].side == "server"


def test_value_lists():
    assert kinds.JOIN_WHY == ("gone", "bad", "sessions", "code", "cancel", "expired")
    assert "version" not in kinds.JOIN_WHY, "отказ «версия» сопряжения заменён словом need_release"
    assert kinds.KEEP_WHY == ("same", "device", "restore") and kinds.ASK_WHAT == ("snap",)
    assert kinds.REKEY_ACK == ("asked", "ready", "declined") and kinds.REKEY_KEYS == ("new", "old")
    assert kinds.UPD_WHY == ("fleet", "catchup") and kinds.REKEY_AUTO == ("i1", "join")


def test_no_capability_flags_in_the_first_words():
    """Возможностей-флагов нет: ни `caps` в `hello`, ни поля `u42` в приветствии."""
    for k in ("hello", "role", "join_eph"):
        assert "caps" not in kinds.WORDS[k].fields and "u42" not in kinds.WORDS[k].fields
    assert "u42" not in typing.get_args(kinds.HelloPart)
    assert set(typing.get_args(kinds.HelloPart)) <= set(kinds.WORDS["hello"].fields)


# ── круговой проход каждого слова ────────────────────────────────────────────

@pytest.mark.parametrize("kind", ALL)
def test_every_word_builds_and_parses_back_with_all_fields(kind):
    body = M.body(kind)
    built = kinds.build(kind, body)
    msg = kinds.parse(kinds.WORDS[kind].side, _raw(kind, built))
    assert isinstance(msg, kinds.Message) and msg.kind == kind
    for f in kinds.WORDS[kind].fields:
        if f == "*":
            continue
        if f in body:
            assert f in built, f"{kind}: поле {f} не собралось"
            assert msg.body.get(f) == built[f], f"{kind}.{f}: {msg.body.get(f)!r} ≠ {built[f]!r}"


@pytest.mark.parametrize("kind", ALL)
def test_every_word_parses_without_its_optional_fields(kind):
    body = {k: v for k, v in M.body(kind).items() if k not in _optional(kind)}
    msg = kinds.parse(kinds.WORDS[kind].side, _raw(kind, kinds.build(kind, body)))
    assert msg.kind == kind
    for f in _optional(kind):
        assert f not in msg.body, f"{kind}: необязательного поля {f} нет — «не знаю», а не значение"


@pytest.mark.parametrize("kind,field", [(k, f) for k in ALL for f in _required(k)])
def test_a_missing_required_field_refuses_the_word(kind, field):
    body = kinds.build(kind, M.body(kind))
    body.pop(field, None)
    with pytest.raises(kinds.WordError) as e:
        kinds.parse(kinds.WORDS[kind].side, _raw(kind, body))
    assert e.value.why == "missing" and e.value.field == field


@pytest.mark.parametrize("kind,field", [(k, f) for k in ALL for f in _required(k)])
def test_a_required_field_not_of_its_form_refuses_the_word(kind, field):
    body = kinds.build(kind, M.body(kind))
    body[field] = M.bad_value(kinds.WORDS[kind].fields[field].form)
    with pytest.raises(kinds.WordError) as e:
        kinds.parse(kinds.WORDS[kind].side, _raw(kind, body))
    assert e.value.why == "form" and e.value.field == field


@pytest.mark.parametrize("kind,field", [(k, f) for k in ALL for f in _optional(k)
                                        if not kinds.WORDS[k].fields[f].form.startswith("reason_")])
def test_an_optional_field_not_of_its_form_is_dropped_not_fatal(kind, field):
    body = kinds.build(kind, M.body(kind))
    body[field] = M.bad_value(kinds.WORDS[kind].fields[field].form)
    msg = kinds.parse(kinds.WORDS[kind].side, _raw(kind, body))
    assert field not in msg.body, f"{kind}.{field} не по форме дошло до тела"


@pytest.mark.parametrize("kind", ALL)
def test_a_field_outside_the_dictionary_is_skipped_silently(kind):
    """Развитие внутри линии: более поздний выпуск той же линии шлёт поле, которого этот не знает."""
    body = kinds.build(kind, M.body(kind))
    if "*" in kinds.WORDS[kind].fields:
        pytest.skip("тело слова — одна составная форма; лишнее в ней — правило формы")
    msg = kinds.parse(kinds.WORDS[kind].side, _raw(kind, {**body, "zz_new_field": [1, 2]}))
    assert "zz_new_field" not in msg.body


@pytest.mark.parametrize("kind", ALL)
def test_build_refuses_a_required_field_not_of_its_form(kind):
    req = _required(kind)
    if not req:
        pytest.skip("обязательных полей нет")
    body = M.body(kind)
    body[req[0]] = M.bad_value(kinds.WORDS[kind].fields[req[0]].form)
    with pytest.raises(kinds.WordError) as e:
        kinds.build(kind, body)
    assert e.value.why == "form"


def test_an_unknown_kind_is_unknown_kind():
    with pytest.raises(kinds.WordError) as e:
        kinds.parse("gateway", {"t": "zz_future", "seq": 1})
    assert e.value.why == "unknown_kind"


@pytest.mark.parametrize("kind", ALL)
def test_a_kind_from_the_wrong_side_is_refused(kind):
    other = "server" if kinds.WORDS[kind].side == "gateway" else "gateway"
    with pytest.raises(kinds.WordError) as e:
        kinds.parse(other, _raw(kind, kinds.build(kind, M.body(kind))))
    assert e.value.why == "side"


def test_join_refused_why_closed_list():
    for why in kinds.JOIN_WHY:
        assert kinds.parse("server", _raw("join_refused", {"why": why})).body["why"] == why
    with pytest.raises(kinds.WordError):
        kinds.parse("server", _raw("join_refused", {"why": "version"}))


def test_role_lan_virtual_only_inside_the_tunnel_space():
    """Форма `nets_space`: подсети только внутри `SPACE_RANGES`; список с негодной записью — пустой список (адреса
    только для показа: слово `role` не рвёт сессию), не список — не по форме."""
    body = kinds.build("role", M.body("role"))
    body["lan_virtual"] = ["192.168.0.0/24"]
    assert kinds.parse("server", _raw("role", body)).body["lan_virtual"] == []
    body["lan_virtual"] = ["10.200.3.0/24", "10.200.3.0/24", "172.16.4.0/22"]
    assert kinds.parse("server", _raw("role", body)).body["lan_virtual"] == ["10.200.3.0/24", "172.16.4.0/22"]
    body["lan_virtual"] = "10.200.3.0/24"
    with pytest.raises(kinds.WordError) as e:
        kinds.parse("server", _raw("role", body))
    assert e.value.why == "form" and e.value.field == "lan_virtual"


def test_role_adapters_list_is_strict():
    body = kinds.build("role", M.body("role"))
    body["adapters"] = [{"p": "telegram", "handle": "x_bot", "name": "X", "extra": 1}]
    with pytest.raises(kinds.WordError) as e:
        kinds.parse("server", _raw("role", body))
    assert e.value.field == "adapters"
    body["adapters"] = []
    assert kinds.parse("server", _raw("role", body)).body["adapters"] == [], "пусто — бот сервера не поднят"


# ── первое слово: выпуск и линия ─────────────────────────────────────────────

def test_first_of_a_gateway_hello_names_release_and_line():
    got = kinds.first("gateway", _raw("hello", M.body("hello")))
    assert got == kinds.First(kind="hello", version="5.0.0", line="5.0.0")


@pytest.mark.parametrize("kind,ver_field", [("role", "server"), ("join_eph", "server"), ("need_release", "need")])
def test_first_of_server_first_words(kind, ver_field):
    body = M.body(kind)
    got = kinds.first("server", _raw(kind, body))
    assert got == kinds.First(kind=kind, version=body[ver_field], line=body["line"])


def test_first_of_another_line_is_a_first_word_not_foreign():
    """Форма 5.x другой линии — постоянная часть на месте: `first` её отдаёт, сравнивает транспорт."""
    body = dict(M.body("hello"), agent="5.1.2", line="5.1.0")
    assert kinds.first("gateway", _raw("hello", body)) == kinds.First("hello", "5.1.2", "5.1.0")


def test_first_reads_only_the_constant_part():
    """Остальное тело первого слова может быть чем угодно: другая линия вправе его менять."""
    body = {"agent": "6.0.0", "line": "6.0.0", "nonce": V.NONCE_B64, "brand_new": {"x": 1}, "proto": "three"}
    assert kinds.first("gateway", _raw("hello", body)) == kinds.First("hello", "6.0.0", "6.0.0")


def test_first_of_a_42_hello_is_foreign():
    """`hello` 4.2.0 (без `line`, с `caps`) — чужая форма, а не порча и не другая линия."""
    assert kinds.first("gateway", dict(V.HELLO_42)) is None


@pytest.mark.parametrize("change", [
    {"line": None}, {"agent": None}, {"line": "5.0"}, {"agent": "five"}, {"line": 5}, {"agent": ""},
    {"line": "5.0.0.0.0"}])
def test_first_without_the_constant_part_is_foreign(change):
    body = dict(M.body("hello"))
    for k, v in change.items():
        if v is None:
            body.pop(k)
        else:
            body[k] = v
    assert kinds.first("gateway", _raw("hello", body)) is None


@pytest.mark.parametrize("sender,kind", [("gateway", "snap"), ("gateway", "role"), ("server", "hello"),
                                         ("server", "cfg"), ("gateway", "zz"), ("server", "u42_wait")])
def test_first_of_a_kind_that_is_not_a_first_word_of_that_side_is_foreign(sender, kind):
    body = {"agent": "5.0.0", "server": "5.0.0", "need": "5.0.0", "line": "5.0.0", "nonce": V.NONCE_B64}
    assert kinds.first(sender, _raw(kind, body)) is None


@pytest.mark.parametrize("why", [*kinds.JOIN_WHY, "line", "older", "zz_future"])
def test_a_gateway_of_another_line_reads_the_join_refusal(why):
    """Отказ сопряжения доходит до шлюза любой линии: постоянная часть `join_refused` — вид и код причины, без
    выпуска и линии; код, которого этот выпуск не знает (более новая линия), тоже отдаётся."""
    body = {"why": why, "nonce": V.NONCE_B64, "zz_new": {"x": 1}}
    assert kinds.first("server", _raw("join_refused", body)) == kinds.First("join_refused", "", "", why=why)


@pytest.mark.parametrize("why", [None, "", 5, "Code", "x" * 33, "a b"])
def test_a_join_refusal_without_a_reason_code_is_foreign(why):
    body = {} if why is None else {"why": why}
    assert kinds.first("server", _raw("join_refused", body)) is None


def test_a_join_refusal_from_the_gateway_side_is_foreign():
    assert kinds.first("gateway", _raw("join_refused", {"why": "code"})) is None


def test_first_of_a_server_word_without_line_is_foreign():
    body = M.body("role")
    body.pop("line")
    assert kinds.first("server", _raw("role", body)) is None


# ── закрытая строка u42 ──────────────────────────────────────────────────────

def test_u42_is_a_closed_row_of_five_words():
    names = {k for k, w in kinds.WORDS.items() if w.family == "u42"}
    assert names == {"u42_state", "u42_wait", "u42_ok", "u42_check", "u42_back"}
    assert {k for k in kinds.WORDS if k.startswith("u42")} == names
    assert kinds.WORDS["u42_state"].side == "gateway"
    assert all(kinds.WORDS[k].side == "server" for k in names - {"u42_state"})
    assert all(dict(kinds.WORDS[k].fields) == {"*": kinds.F("u42")} for k in names)


def test_u42_body_passes_as_is_up_to_the_limit():
    body = {"stage": "x", "n": 3, "l": [1, {"a": None}]}
    msg = kinds.parse("gateway", _raw("u42_state", kinds.build("u42_state", body)))
    assert {k: msg.body[k] for k in body} == body, "поля семейства u42 проверяет исполнитель, канал их возит как есть"


def test_u42_body_over_the_limit_is_not_of_the_form():
    big = {"x": "a" * forms.U42_MAX}
    with pytest.raises(kinds.WordError):
        kinds.build("u42_wait", big)
    with pytest.raises(kinds.WordError) as e:
        kinds.parse("server", _raw("u42_wait", big))
    assert e.value.why == "form"

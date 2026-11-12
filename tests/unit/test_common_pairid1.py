"""Формы провода пары серверов новой формы (возможность `id1`): возможности и то, что
от них остаётся второй стороне без неё, конверты сопряжения с описателем
администратора, поля слова `st`, перечень частей пакета.

Цена ошибки: возможность переезда, названная стороне прежнего выпуска, — она
примет пакет новой схемы базы и не прочтёт его; конверт сопряжения с лишним
полем, принятый молча, — канал, по которому вторая сторона везёт то, чего
договор не знает; описатель, принятый не по форме, — администратор второго
сервера с чужой привязкой; номер основной привязки, не доехавший стороне
прежнего выпуска, — её слово `st` не разберётся, и пара «потеряет связь».
"""
from __future__ import annotations

import base64

import pytest

from awgbot.common import idwire, pairid1 as p

pytestmark = pytest.mark.unit

KEY = base64.b64encode(b"\xab" * 32).decode()
OBF = {"JC": "4", "JMIN": "40", "JMAX": "70", "S1": "15", "S2": "20", "S3": "25", "S4": "30",
       "H1": "1-9", "H2": "10-19", "H3": "20-29", "H4": "30-39"}


def tg(n: int, handle: str = "") -> dict:
    return {"p": idwire.PROVIDER, "s": str(n), **({"h": handle} if handle else {})}


def _ok(**over) -> dict:
    box = {"psk": KEY, "priv": KEY, "peer_pub": KEY, "obf": dict(OBF), "admin": [tg(500, "anna")],
           "self_host": "203.0.113.7", "line": "DUMMY-line_1"}
    box.update(over)
    return box


# ── возможности ──────────────────────────────────────────────────────────────

def test_the_new_form_names_one_package_format_and_the_capability():
    assert p.CAP in p.CAPS and p.PKG in p.CAPS and not set(p.PKG_FORMATS_PRIOR) & set(p.CAPS)
    assert set(p.CAPS) - {p.PKG, p.CAP} == set(p.CAPS_PRIOR) - {"pkg2"}, "остальные возможности — прежние"
    assert len(p.CAPS) + 2 <= p.CAPS_MAX, "с журналом и выходом в Telegram через зону — в потолке слова"
    assert p.PKG_FORMATS == (p.PKG,)


def test_both_sides_must_name_the_capability_to_speak_the_new_form():
    assert p.spoken(p.CAPS, p.CAPS)
    assert not p.spoken(p.CAPS, p.CAPS_PRIOR) and not p.spoken(p.CAPS_PRIOR, p.CAPS) and not p.spoken((), ())


def test_a_side_without_the_capability_is_told_nothing_that_needs_the_new_base():
    mine = list(p.CAPS) + [p.JOURNAL, p.TG_PATH]
    told = p.prior_caps(mine)
    assert told == ["pair1", "keys1", "peer1", "hook1", "seal1", "ret1", "pult1", p.TG_PATH], "порядок — свой"
    assert not {"zone1", "guest1", "quo1", p.JOURNAL, p.PKG, p.CAP, "pkg2", "pkg3"} & set(told)
    assert p.prior_caps(["pair1", "zone1"]) == ["pair1"]


@pytest.mark.parametrize("kind,silent", [
    ("pkg", True), ("go_req", True), ("go", True), ("released", True), ("jev", True), ("jcnt", True),
    ("jtail", True), ("jc9none", True), ("qmem", True), ("qpause", True),
    ("st", False), ("ping", False), ("slots", False), ("slots_ok", False), ("pkg_bad", False), ("hello", False),
])
def test_the_words_of_the_move_do_not_go_to_a_side_without_the_capability(kind, silent):
    assert p.silent_below_floor(kind) is silent


def test_every_word_of_the_pair_channel_is_decided_for_a_side_without_the_capability():
    """Каждый вид слова канала пары стоит ровно в одном перечне: молчим или говорим. Новый вид без решения
    ушёл бы стороне прежнего выпуска — а она по слову новой схемы поднимет зонд или примет состав."""
    from awgbot.common import pairproto
    kinds = set(pairproto.PAIR_KINDS)
    assert p.BELOW_FLOOR_SILENT | p.BELOW_FLOOR_SPOKEN == kinds, (
        sorted(kinds - p.BELOW_FLOOR_SILENT - p.BELOW_FLOOR_SPOKEN), sorted((p.BELOW_FLOOR_SILENT | p.BELOW_FLOOR_SPOKEN) - kinds))
    assert not p.BELOW_FLOOR_SILENT & p.BELOW_FLOOR_SPOKEN
    assert p.BELOW_FLOOR_RETURN_WORDS == {"released"} and p.BELOW_FLOOR_RETURN_WORDS <= p.BELOW_FLOOR_SILENT
    # журнал, голосование и опрос взглядов — целиком в запрете
    assert {k for k in kinds if k[0] in "jq"} | {"ask", "ask_no", "pkg", "go", "go_req", "released"} == set(p.BELOW_FLOOR_SILENT)


@pytest.mark.parametrize("caps,want", [((), None), (None, None), (["pair1", "quo1"], False),
                                      (["pair1", p.CAP], True), ([p.CAP], True)])
def test_whether_the_peer_speaks_the_new_form_is_known_only_from_its_named_capabilities(caps, want):
    assert p.speaks(caps) is want


def test_the_package_parts_are_a_closed_list():
    assert p.PKG_RECORD == 3 and set(p.PKG_PARTS_OPTIONAL) <= set(p.PKG_PARTS)
    assert len(set(p.PKG_PARTS)) == len(p.PKG_PARTS) and "env" not in p.PKG_PARTS


# ── конверты сопряжения ──────────────────────────────────────────────────────

def test_the_inviters_envelope_carries_the_keys_and_the_admin_by_the_descriptor():
    got = p.check_pair_ok(_ok())
    assert got["admin"] == [tg(500, "anna")] and got["obf"] == OBF and got["line"] == "DUMMY-line_1"
    assert p.check_pair_ok(_ok(admin=[], self_host="", line=""))["admin"] == []
    assert p.check_pair_ok(_ok(obf={k: int(v) if v.isdigit() else v for k, v in OBF.items()}))["obf"] == OBF


@pytest.mark.parametrize("box", [
    None, [], {}, {k: v for k, v in _ok().items() if k != "line"}, {**_ok(), "admin_id": 500},
    _ok(psk="DUMMY"), _ok(priv=KEY[:-2]), _ok(peer_pub=None),
    _ok(obf={}), _ok(obf={**OBF, "X": "1"}), _ok(obf={k: v for k, v in OBF.items() if k != "H4"}),
    _ok(obf={**OBF, "JC": "4; rm"}), _ok(obf={**OBF, "JC": True}), _ok(obf=None),
    _ok(admin=None), _ok(admin=[{"p": "cli", "s": "root"}]), _ok(admin=[tg(1), tg(1)]),
    _ok(admin=[tg(i) for i in range(1, 6)]),
    _ok(self_host="a b"), _ok(self_host=7), _ok(line="x" * 65), _ok(line=None),
])
def test_an_inviters_envelope_out_of_form_is_refused(box):
    with pytest.raises(p.PairFormError):
        p.check_pair_ok(box)


def test_the_acceptors_envelope_carries_the_admin_and_the_own_address_only():
    assert p.check_pair_admin({"admin": [tg(7)], "self_host": "198.51.100.9"}) == \
        {"admin": [tg(7)], "self_host": "198.51.100.9"}
    for bad in (None, {}, {"admin": [tg(7)]}, {"admin_id": 7, "self_host": ""},
                {"admin": [tg(7)], "self_host": "", "extra": 1}, {"admin": "7", "self_host": ""},
                {"admin": [tg(7)], "self_host": "a/b"}):
        with pytest.raises(p.PairFormError):
            p.check_pair_admin(bad)


def test_the_refusal_names_the_reason_by_a_code_word():
    for box, word in ((None, "not_dict"), ({**_ok(), "x": 1}, "extra_key"), ({}, "missing"),
                      (_ok(psk=""), "key"), (_ok(obf={}), "obf"), (_ok(self_host="a b"), "host"),
                      (_ok(line="a b"), "line"), (_ok(admin=[tg(1), tg(1)]), "admin duplicate")):
        with pytest.raises(p.PairFormError) as e:
            p.check_pair_ok(box)
        assert str(e.value) == word


# ── слово st ─────────────────────────────────────────────────────────────────

def test_the_status_word_names_the_admin_by_the_descriptor_and_the_main_number_for_the_window():
    assert p.st_admin([tg(500, "anna"), tg(600)]) == {"admin": [tg(500, "anna"), tg(600)], "admin_id": 500}
    assert p.st_admin([]) == {"admin": [], "admin_id": 0}
    assert "admin" in p.BELOW_FLOOR_ST_DROPPED and "admin_id" not in p.BELOW_FLOOR_ST_DROPPED


def test_the_module_takes_nothing_but_the_standard_library_and_the_descriptor():
    import ast
    from pathlib import Path
    tree = ast.parse(Path(p.__file__).read_text(encoding="utf-8"))
    mods = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | \
           {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert mods <= {"__future__", "re", "typing", "awgbot.common"}, mods

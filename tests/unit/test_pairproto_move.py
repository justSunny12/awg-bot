"""Сообщения переезда и возврата в словаре канала пары (util/pairproto.py):
`go_req`, `open_eph`, `go` (ключ пакета конвертом `sealed`+`oid` или, от
основы прежнего выпуска, открытым `k`), `up`, `down`, `released`, `taken`,
`blocks`, `back_req`, `back`, `relay`, `wiped`, `evict` и необязательные
признаки здоровья в `st`.

Цена ошибки: `st` без необязательных полей, который словарь отвергает, —
сессия с резервом старого выпуска рвётся при каждом сообщении и пара
«недоступна»; `st` с признаком не того типа, который принимается, —
кнопка возврата у резерва зажигается от строки; реплика длиннее потолка
части — сессия падает на возврате, когда пользователи уже у резерва; `go` старого
вида, который словарь отвергает, — основа прежнего выпуска не переедет на
новый резерв; конверт без потолка — строка любой длины под видом ключа.
"""
from __future__ import annotations

import pytest

from awgbot.util import pairproto as pp
from awgbot.util.gwlink import ProtocolError

pytestmark = pytest.mark.unit

OID = "0123456789abcdef"
SEALED = "ab" * 140                                            # конверт SealedBox: 32 + 16 + JSON ≈ 140 байт

KINDS = {
    "go_req": {"gen": 7, "kind": "button", "ttl": 0},
    "open_eph": {"gen": 7, "eph": "cd" * 32, "oid": OID},
    "go": {"gen": 7, "kind": "button", "ttl": 0, "sealed": SEALED, "oid": OID},
    "up": {},
    "down": {"reason": "порт занят"},
    "released": {"gen": 7, "i": 0, "n": 1, "blob": "00ff"},
    "taken": {},
    "blocks": {"addrs": ["10.8.1.2"]},
    "back_req": {},
    "back": {},
    "relay": {"until": "2026-10-28T00:00:00+05:00"},
    "wiped": {},
    "evict": {},
}


@pytest.mark.parametrize("kind", sorted(KINDS))
@pytest.mark.parametrize("side", [pp.INVITER, pp.ACCEPTOR])
def test_every_move_message_passes_from_either_side(kind, side):
    assert pp.check(pp.PAIR_PROTO, kind, dict(KINDS[kind]), side) == KINDS[kind]


@pytest.mark.parametrize("kind", [k for k, b in sorted(KINDS.items()) if b])
def test_a_move_message_without_its_required_field_is_a_protocol_error(kind):
    optional = pp.OPTIONAL.get(kind, frozenset())
    required = [n for n in KINDS[kind] if n not in optional]
    assert required, f"у {kind} нет ни одного обязательного поля — проверять нечего"
    for name in required:
        body = {k: v for k, v in KINDS[kind].items() if k != name}
        with pytest.raises(ProtocolError):
            pp.check(pp.PAIR_PROTO, kind, body, pp.INVITER)


def test_go_of_the_old_kind_with_an_open_key_still_passes():
    """Основа прежнего выпуска шлёт `go{k}` без конверта — словарь его
    пропускает; что с ним делать, решает сервис, не словарь."""
    out = pp.check(pp.PAIR_PROTO, "go", {"k": "ab" * 32, "gen": 7, "kind": "button"}, pp.INVITER)
    assert out["k"] == "ab" * 32 and "sealed" not in out and "oid" not in out


def test_go_without_any_key_passes_the_dictionary_and_is_left_to_the_service():
    """`go` без `k` и без конверта — не ошибка словаря (оба поля
    необязательны); отказ даёт сервис резерва («конверт не ждёт»)."""
    assert pp.check(pp.PAIR_PROTO, "go", {"gen": 7, "kind": "button"}, pp.INVITER) == {"gen": 7, "kind": "button"}


def test_the_key_in_go_has_a_ceiling_so_a_foreign_string_cannot_pose_as_the_package_key():
    with pytest.raises(ProtocolError):
        pp.check(pp.PAIR_PROTO, "go", {"k": "a" * 65, "gen": 1, "kind": "button"}, pp.INVITER)


def test_the_envelope_and_the_opening_id_have_ceilings_and_types():
    with pytest.raises(ProtocolError):
        pp.check(pp.PAIR_PROTO, "go", {"gen": 1, "kind": "button", "sealed": "a" * 385, "oid": OID}, pp.INVITER)
    pp.check(pp.PAIR_PROTO, "go", {"gen": 1, "kind": "button", "sealed": "a" * 384, "oid": OID}, pp.INVITER)
    with pytest.raises(ProtocolError):
        pp.check(pp.PAIR_PROTO, "go", {"gen": 1, "kind": "button", "sealed": SEALED, "oid": "0" * 17}, pp.INVITER)
    with pytest.raises(ProtocolError):
        pp.check(pp.PAIR_PROTO, "go", {"gen": 1, "kind": "button", "sealed": 5, "oid": OID}, pp.INVITER)
    with pytest.raises(ProtocolError):
        pp.check(pp.PAIR_PROTO, "open_eph", {"gen": 1, "eph": "c" * 65, "oid": OID}, pp.INVITER)
    with pytest.raises(ProtocolError):
        pp.check(pp.PAIR_PROTO, "open_eph", {"gen": 1, "eph": "cd" * 32, "oid": "0" * 17}, pp.INVITER)


def test_go_req_without_ttl_from_an_older_primary_passes():
    assert pp.check(pp.PAIR_PROTO, "go_req", {"gen": 7, "kind": "button"}, pp.INVITER) == {"gen": 7, "kind": "button"}


def test_a_bool_is_not_a_generation():
    with pytest.raises(ProtocolError):
        pp.check(pp.PAIR_PROTO, "go", {"k": "ab" * 32, "gen": True, "kind": "button"}, pp.INVITER)
    with pytest.raises(ProtocolError):
        pp.check(pp.PAIR_PROTO, "released", {"gen": 7, "i": False, "n": 1, "blob": ""}, pp.INVITER)


def test_the_blocks_list_and_the_down_reason_have_ceilings():
    with pytest.raises(ProtocolError):
        pp.check(pp.PAIR_PROTO, "blocks", {"addrs": ["10.8.1.2"] * 4097}, pp.INVITER)
    pp.check(pp.PAIR_PROTO, "blocks", {"addrs": ["10.8.1.2"] * 4096}, pp.INVITER)
    with pytest.raises(ProtocolError):
        pp.check(pp.PAIR_PROTO, "down", {"reason": "x" * (pp.MAX_REASON + 1)}, pp.INVITER)


def test_a_replica_part_longer_than_the_ceiling_is_refused():
    with pytest.raises(ProtocolError):
        pp.check(pp.PAIR_PROTO, "released", {"gen": 7, "i": 0, "n": 1, "blob": "0" * (pp.MAX_BLOB + 1)}, pp.INVITER)


def test_a_replica_is_cut_into_parts_within_the_ceiling_and_glues_back():
    blob = "ab" * (pp.CHUNK_BYTES * 2 + 5)
    parts = pp.chunks(blob)
    assert len(parts) == 3 and all(len(p) <= pp.MAX_BLOB for p in parts) and "".join(parts) == blob
    assert pp.chunks("") == [""], "пустая реплика — одна пустая часть, иначе released не уйдёт вовсе"


def _st(**over) -> dict:
    body = {"ready": True, "name": "Бета", "version": "4.0.0", "caps": ["pair1"], "gen": 0, "ports": [45871],
            "self": "198.51.100.7", "out": "home", "in": "idle", "pkg": {}, "voters": [], "admin_id": 1,
            "admin_opened": False, "gw": True}
    body.update(over)
    return body


def test_an_st_without_the_health_flags_still_passes_because_an_older_peer_does_not_send_them():
    out = pp.check(pp.PAIR_PROTO, "st", _st(), pp.INVITER)
    assert "healthy" not in out and "can_return" not in out


def test_an_st_with_the_health_flags_carries_them():
    out = pp.check(pp.PAIR_PROTO, "st", _st(healthy=True, can_return=False), pp.ACCEPTOR)
    assert out["healthy"] is True and out["can_return"] is False


@pytest.mark.parametrize("field", ["healthy", "can_return"])
@pytest.mark.parametrize("value", ["yes", 1, None])
def test_a_health_flag_of_a_wrong_type_is_refused(field, value):
    with pytest.raises(ProtocolError):
        pp.check(pp.PAIR_PROTO, "st", _st(**{field: value}), pp.INVITER)


def test_the_optional_fields_are_only_the_listed_ones_of_st_and_state():
    """Необязательные поля — только перечисленные (их нет у стороны прежней
    версии внутри линии); остальное по-прежнему обязательно."""
    assert pp.OPTIONAL == {"st": frozenset({"healthy", "can_return", "in_kind", "mem_free", "online", "in_by", "zone",
                                            "jrn", "quo", "rfp", "exposed",   # exposed — ключ основы известен без её K
                                            "in_tg",   # in_tg — бот второй стороны у меня: forced | wait
                                            "in_keep",   # in_keep — приём сорвался после смены записи
                                            "tg_pult",   # tg_pult — Telegram моего бота у меня, пользователи у второй (пульт)
                                            "floor",   # floor — линия совместимости стороны; 4.2.0 её не называет
                                            "admin",   # admin — администратор описателем; стороне прежнего выпуска не идёт
                                            "you"}),   # you — где я тебя вижу; стороне прежнего выпуска не идёт
                           "pair_eph": frozenset({"floor"}),
                           "down": frozenset({"rec"}),   # rec — запись на резерве, основе вернуть её себе
                           "ask": frozenset({"kind"}),
                           # ret1: к какому открытию слово — у стороны прежнего выпуска поля нет
                           "up": frozenset({"oid"}), "taken": frozenset({"oid"}),
                           # кворум (4.2.0): состав в st, эпоха в state, справка в qview
                           "state": frozenset({"reason", "e"}), "qview": frozenset({"i"}),
                           "go": frozenset({"ttl", "k", "sealed", "oid"}), "go_req": frozenset({"ttl"}),
                           # отпечаток M (mf) рядом с номером поколения и размер базы (db_size) — у
                           # прежней стороны их нет
                           "pkg": frozenset({"jrn", "mf", "db_size"}),
                           # unmoved — непереданные записи хвоста из открытия гостя; стороне прежнего выпуска не идёт
                           "released": frozenset({"epoch", "last", "unmoved"}),
                           # часть многочлена в qkeys — пока кворум линии решает (с сопряжения — только ящик кода)
                           # qf — отпечаток многочлена рядом с q_gen (после копии основы номера не уникальны)
                           "qkeys": frozenset({"q_gen", "thr", "y", "qbox", "mf", "qf"}),
                           "qkeys_ok": frozenset({"mf", "qf"}), "qneed": frozenset({"qf"}), "qshare": frozenset({"qf"}),
                           # точка расхождения в jstale — у выпуска с хвостом старой эпохи
                           "jstale": frozenset({"F"}),
                           # длительность паузы лидера — у отправителя, знающего расход часов сторон
                           "qpause": frozenset({"dur"}),
                           "hello": frozenset({"pair", "eph", "name", "version", "caps", "gen", "ports", "seen",
                                               "bot", "gw"})}
    # линия в `hello` сопряжения — необязательна только в канале пары: у гостевого канала свой `hello`
    assert pp.PAIR_OPTIONAL == {"hello": frozenset({"floor"})}
    body = _st()
    del body["admin_id"]
    with pytest.raises(ProtocolError):
        pp.check(pp.PAIR_PROTO, "st", body, pp.INVITER)


def test_in_kind_is_optional_and_carries_the_kind_of_the_move():
    assert "in_kind" not in pp.check(pp.PAIR_PROTO, "st", _st(), pp.INVITER)
    assert pp.check(pp.PAIR_PROTO, "st", _st(in_kind="dead"), pp.INVITER)["in_kind"] == "dead"
    with pytest.raises(ProtocolError):
        pp.check(pp.PAIR_PROTO, "st", _st(in_kind=5), pp.INVITER)

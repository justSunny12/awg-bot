"""Договор модуля backups: каждая операция переносима проводом, копии и восстановление
ведёт только администратор, такты, события соседей, итог восстановления и слияние
возврата закрыты с провода, ключевая фраза не входит ни в один ответ.

Цена ошибки: восстановление, открытое пользователю, — чужая рука возвращает всех на
неделю назад; такт копии или слияние возврата с провода — копия или запись в базу
мимо условий, которые их сторожат; фраза в ответе — она уходит клиенту, в исход под
ключом повтора и в чат, куда приезжают сами копии, и шифрование теряет смысл; тип,
который кодек не переносит, — договор нельзя вынести за процесс.
"""
from __future__ import annotations

import dataclasses
import typing

import pytest

from awgbot.agent.access.policy import ADMINS, POLICY
from awgbot.agent.backups import api as backups_api
from awgbot.agent.backups import model as bm
from awgbot.common import timeouts
from awgbot.proto import codec
from awgbot.proto.codec import MethodCodec
from awgbot.proto.errors import ApiError
from awgbot.proto.ops import kind_of, ops_of, time_ms

pytestmark = pytest.mark.unit

OWN = {"backups.restore_done", "backups.event_mark", "backups.event_tick", "backups.monthly",
       "backups.copy_delivered", "backups.missed_told",
       "backups.restore_wait_start", "backups.restore_wait_hello", "backups.restore_wait_tick",
       "backups.merge_return"}
READS = {"backups.state", "backups.open", "backups.restore_ready"}
# копия, архив, запуск восстановления, слияние баз — дольше применения
SCRIPT = {"backups.make", "backups.mail", "backups.inspect", "backups.restore_prepare", "backups.restore_start",
          "backups.event_tick", "backups.monthly", "backups.merge_return"}
SECRET_FIELDS = {"phrase", "passphrase", "secret", "key", "password", "enc_kwargs"}


def _ops() -> dict[str, typing.Callable[..., object]]:
    return {f"backups.{name}": fn for name, fn in ops_of(backups_api.Api, "backups").items()}


def _dataclasses_in(tp: object, seen: set[type]) -> None:
    if dataclasses.is_dataclass(tp) and isinstance(tp, type):
        if tp in seen:
            return
        seen.add(tp)
        for hint in typing.get_type_hints(tp, include_extras=True).values():
            _dataclasses_in(hint, seen)
        return
    for arg in typing.get_args(tp):
        _dataclasses_in(arg, seen)


def _answer_types() -> set[type]:
    seen: set[type] = set()
    for fn in _ops().values():
        _dataclasses_in(typing.get_type_hints(fn, include_extras=True).get("return"), seen)
    return seen


@pytest.mark.parametrize("name", sorted(_ops()))
def test_every_operation_goes_over_the_wire(name):
    MethodCodec(_ops()[name], owner="backups")


def test_every_operation_has_a_policy_record_and_no_record_is_left_without_an_operation():
    named = {n for n in POLICY if n.startswith("backups.")}
    assert named == set(_ops()), sorted(named ^ set(_ops()))


@pytest.mark.parametrize("name", sorted(set(_ops()) - OWN))
def test_the_copies_are_for_the_administrator_only(name):
    rule = POLICY[name]
    assert rule.roles == ADMINS and not rule.anyone and not rule.unclaimed, name


@pytest.mark.parametrize("name", sorted(OWN))
def test_the_steps_for_the_neighbours_and_the_ticks_are_closed_on_the_wire(name):
    rule = POLICY[name]
    assert not rule.roles and not rule.anyone and not rule.unclaimed, name


def test_the_reads_and_the_actions_are_told_apart():
    assert {n for n, fn in _ops().items() if kind_of(fn) == "read"} == READS


def test_what_takes_a_script_time_is_marked_so_and_the_rest_is_not():
    script = timeouts.CLASS_MS["script"]
    assert {n for n, fn in _ops().items() if time_ms(fn) == script} == SCRIPT


def test_the_file_goes_in_and_out_as_a_descriptor():
    assert MethodCodec(_ops()["backups.open"], owner="backups").fd_result
    assert MethodCodec(_ops()["backups.inspect"], owner="backups").fd_params == ("blob",)


def test_no_answer_carries_the_phrase_or_the_key_of_the_copies():
    found = _answer_types()
    assert bm.BackupsState in found and bm.MergeReport in found, "обход не дошёл до ответов"
    for cls in found:
        names = {f.name for f in dataclasses.fields(cls)}
        assert not names & SECRET_FIELDS, (cls.__name__, names & SECRET_FIELDS)
        assert not any("phrase" in n for n in names), (cls.__name__, names)


def test_the_phrase_is_only_taken_and_nothing_is_given_back():
    fn = _ops()["backups.phrase_set"]
    hints = typing.get_type_hints(fn, include_extras=True)
    assert hints["return"] is type(None)
    assert hints["phrase"] == bm.Phrase


def test_the_fact_kinds_are_the_ones_the_callers_build_words_from():
    assert set(typing.get_args(bm.CopyFactKind)) == {"made", "mailed", "missed", "busy"}
    assert set(typing.get_args(bm.WaitKind)) == {"back", "not_back"}
    assert set(typing.get_args(bm.EventKind)) == {"rekey", "assign", "replace", "remove", "token", "chport",
                                                  "host", "reserve", "keep"}


def _made() -> bm.Made:
    gw = bm.GatewayRef(slot=2, name="DUMMY", label="DUMMY")
    return bm.Made(names=["awg-bot-backup-main-20261112_120000.tgz.enc"], partial=True,
                   made_at="2026-11-12T12:00:00+03:00",
                   caption=bm.Caption(gateways=[gw],
                                      offline=[bm.Offline(gateway=gw, seen="2026-11-10T08:00:00+03:00",
                                                          keep_at="2026-11-09T08:00:00+03:00")],
                                      why=[bm.EventWhy(kind="rekey", gateway=gw),
                                           bm.EventWhy(kind="host", gateway=None),
                                           bm.EventWhy(kind="remove",
                                                       gateway=bm.GatewayRef(slot=3, name="DUMMY", label="",
                                                                             live=False))]))


def _plan() -> bm.RestorePlan:
    return bm.RestorePlan(line="foreign", empty=False,
                          slots=[bm.SlotPlan(slot=1, case="rekeyed", name="DUMMY", label="", link_if="awggw1"),
                                 bm.SlotPlan(slot=4, case="removed")],
                          replaced_profiles=3, replaced_devices=5, expired_now=1,
                          host_copy="vpn.example.org", host_cur="192.0.2.10", first_slot_back=False,
                          created_at="2026-11-01T12:00:00+03:00",
                          release=bm.ReleaseStep(kind="down", tag="v4.2.0", version="4.2.0", installed="4.9.0",
                                                 digest="sha256:" + "ab" * 32, withdrawn="DUMMY"))


def test_the_answers_make_a_round_trip():
    merge = bm.RestoreMerge(line="same", empty=True, created_at="2026-11-01T12:00:00+03:00",
                            slots=[bm.SlotPlan(slot=1, case="restored", link_if="awggw1")],
                            lost=[bm.LostDevice(device="DUMMY", profile="DUMMY", address="198.51.100.7")], expired=2)
    samples: list[object] = [
        bm.BackupsState(encryption=True, channel="email", has_slots=True, last_month="2026-11",
                        slots=[bm.SlotRow(slot=1, name="DUMMY", label="DUMMY", state="offline",
                                          seen="2026-11-10T08:00:00+03:00", keep_at=None)],
                        busy=bm.Busy(kind="pair", slot=None, name=""), event_at="2026-11-12T11:50:00+03:00"),
        bm.BackupsState(encryption=False, channel="telegram", has_slots=False, last_month="", slots=[],
                        busy=None, event_at=None),
        _made(),
        bm.CopyFact(kind="made", copy=_made(), mail_failed=True, month="2026-11"),
        bm.CopyFact(kind="made", copy=_made(), event_at="2026-11-12T11:50:00+03:00"),
        bm.CopyFact(kind="busy", busy=bm.Busy(kind="rekey", slot=2, name="DUMMY")),
        bm.CopyFact(kind="missed", has_slots=True, month="2026-11", told=True),
        bm.Inspection(fp="0123456789ab", created_at="2026-11-01T12:00:00+03:00", plan=_plan()),
        bm.Prepared(created_at="", release=None),
        bm.RestoreDone(failed=bm.RestoreFailed(detail="DUMMY", release="4.2.0", installed="4.9.0"),
                       done=bm.RestoreReport(created_at="2026-11-01T12:00:00+03:00", source="DUMMY.tgz.enc",
                                             version="", merge=merge), code="merge"),
        bm.RestoreDone(failed=None, done=bm.RestoreReport(created_at="", source="", version="4.2.0", merge=None)),
        bm.WaitFact(kind="not_back", gateway=bm.GatewayRef(slot=1, name="DUMMY", label="", live=False),
                    empty=True, link_if="awggw1", bot="DUMMY_bot"),
        bm.WaitFact(kind="not_back", gateway=bm.GatewayRef(slot=2, name="DUMMY", label=""), no_bot=True),
        bm.WaitFact(kind="back", gateway=bm.GatewayRef(slot=1, name="DUMMY", label="")),
        bm.MergeReport(inserted={"clients": 1, "devices": 2}, deleted={}, updated={"client_subscription": 1},
                       remapped={"devices": 1}, appended={"client_block_histories": 3},
                       lost=[bm.LostRow(kind="conflict", table="devices", id=7, name="DUMMY", column="address",
                                        value="198.51.100.7"),
                             bm.LostRow(kind="orphan", table="devices", id=8, name="DUMMY", owner="DUMMY")],
                       month_archived=0),
    ]
    for sample in samples:
        assert codec.decode(type(sample), codec.encode(type(sample), sample)) == sample, sample


def test_the_arguments_make_a_round_trip():
    mc = MethodCodec(_ops()["backups.merge_return"], owner="backups")
    kwargs = {"cur": "/DUMMY/cur.db", "base": "/DUMMY/base.db", "rep": "/DUMMY/rep.db", "no_delete": True,
              "mark": bm.MergeMark(key="DUMMY", value="12")}
    assert mc.decode_params(mc.encode_params(kwargs)) == kwargs
    mark = MethodCodec(_ops()["backups.event_mark"], owner="backups")
    assert mark.decode_params({"kind": "host"}) == {"kind": "host"}
    done = MethodCodec(_ops()["backups.copy_delivered"], owner="backups")
    kwargs = {"made_at": "2026-11-12T12:00:00+03:00", "event_at": "2026-11-12T11:50:00+03:00", "refused": True}
    assert done.decode_params(done.encode_params(kwargs)) == kwargs
    told = MethodCodec(_ops()["backups.missed_told"], owner="backups")
    assert told.decode_params(told.encode_params({"month": "2026-11"})) == {"month": "2026-11"}


@pytest.mark.parametrize("cls, wire", [
    (bm.CopyFact, {"kind": "refused"}),                                       # такого факта нет
    (bm.WaitFact, {"kind": "back", "gateway": {"slot": 0, "name": "", "label": ""}}),   # слота 0 нет
    (bm.Busy, {"kind": "rekey", "slot": 1, "name": "", "why": "x"}),          # лишнее поле
    (bm.SlotRow, {"slot": 1, "name": "", "label": "", "state": "gone", "seen": None, "keep_at": None}),
    (bm.Offline, {"gateway": {"slot": 1, "name": "", "label": ""}, "seen": "12.11 08:00",
                  "keep_at": "2026-11-09T08:00:00+03:00"}),                   # момент не по форме
    (bm.RestoreDone, {"failed": None, "done": None, "code": "lunch"}),        # кода вне перечня нет
])
def test_a_value_out_of_form_is_refused(cls, wire):
    with pytest.raises(ApiError):
        codec.decode(cls, wire)


def test_a_fingerprint_of_another_length_is_refused():
    good = codec.encode(bm.Inspection, bm.Inspection(fp="0123456789ab", created_at="", plan=_plan()))
    assert codec.decode(bm.Inspection, good).fp == "0123456789ab"
    with pytest.raises(ApiError):
        codec.decode(bm.Inspection, {**good, "fp": "0123"})


@pytest.mark.parametrize("op, params", [
    ("backups.event_mark", {"kind": "lunch"}),                                # события такого вида нет
    ("backups.phrase_set", {"phrase": ""}),                                   # пустая фраза
    ("backups.open", {"name": ""}),                                           # без имени
    ("backups.restore_prepare", {"fp": "0123456789abcdef"}),                  # отпечаток не той длины
    ("backups.merge_return", {"cur": "", "base": "b", "rep": "r", "no_delete": False}),
    ("backups.copy_delivered", {"made_at": "12.11 12:00"}),                  # момент не по форме
    ("backups.copy_delivered", {"made_at": "2026-11-12T12:00:00+03:00", "event_at": ""}),   # пустая отметка
    ("backups.missed_told", {"month": "2026-11-12"}),                         # не месяц
])
def test_arguments_out_of_form_are_refused(op, params):
    with pytest.raises(ApiError):
        MethodCodec(_ops()[op], owner="backups").decode_params(params)

"""Договор модуля updates: каждая операция переносима проводом, выпуски, своя установка
и набор — только администратору, ступень, такты и номера сообщений за бота закрыты с
провода (кроме сообщения «бот перезапускается»: его ставит администратор из «🔧 Сервис» перед
перезапуском, — и живого сообщения хода: его ставит администратор кнопкой «⬆️ Обновить»); ответы, включая все виды фактов набора, проходят кодек туда и обратно.

Цена ошибки: ступень или фиксация с провода — установка выпуска мимо кнопки и мимо
порядка набора; такт набора с провода — команды шлюзам вне хода и двойное «откачено»;
отметка жизни с провода — сторож обновления снят у процесса, который не вышел на связь;
действие набора, открытое пользователю, — обновление всех хостов по его нажатию; вид
факта, не переносимый кодеком, — уведомление набора теряется на краю процесса.
"""
from __future__ import annotations

import typing

import pytest

from awgbot.agent.access.policy import ADMINS, POLICY
from awgbot.agent.reserve import model as rm
from awgbot.agent.updates import api as updates_api
from awgbot.agent.updates import model as um
from awgbot.proto import codec
from awgbot.proto.codec import MethodCodec
from awgbot.proto.errors import ApiError
from awgbot.common.timeouts import CLASS_MS
from awgbot.proto.ops import kind_of, ops_of, time_ms

pytestmark = pytest.mark.unit

OWN = {"updates.apply", "updates.tick_check", "updates.on_start", "updates.fleet_tick", "updates.fleet_hello",
       "updates.fleet_ack", "updates.fleet_delivered", "updates.prev_sweep", "updates.alive", "updates.slot_drop",
       "updates.after_restore", "updates.release_plan", "updates.release_fetch", "updates.reports_put",
       "updates.reports_pop", "updates.restart_wait_pop"}
READS = {"updates.state", "updates.available", "updates.fleet_plan", "updates.fleet_progress", "updates.fleet_card",
         "updates.fleet_running", "updates.fleet_release", "updates.fleet_gw_target"}
# в сеть или к установщику: потолок времени — по самому долгому
SCRIPT = {"updates.check", "updates.apply", "updates.tick_check", "updates.on_start", "updates.prev_sweep",
          "updates.release_plan", "updates.release_fetch"}

SHA = "ab" * 32
MOMENT = "2026-11-05T14:05:00+03:00"


def _ops() -> dict[str, typing.Callable[..., object]]:
    return {f"updates.{name}": fn for name, fn in ops_of(updates_api.Api, "updates").items()}


@pytest.mark.parametrize("name", sorted(_ops()))
def test_every_operation_goes_over_the_wire(name):
    MethodCodec(_ops()[name], owner="updates")


def test_every_operation_has_a_policy_record_and_no_record_is_left_without_an_operation():
    named = {n for n in POLICY if n.startswith("updates.")}
    assert named == set(_ops()), sorted(named ^ set(_ops()))


@pytest.mark.parametrize("name", sorted(set(_ops()) - OWN))
def test_the_updates_are_for_the_administrator_only(name):
    rule = POLICY[name]
    assert rule.roles == ADMINS and not rule.anyone and not rule.unclaimed, name


@pytest.mark.parametrize("name", sorted(OWN))
def test_the_steps_for_the_neighbours_and_the_ticks_are_closed_on_the_wire(name):
    rule = POLICY[name]
    assert not rule.roles and not rule.anyone and not rule.unclaimed, name


def test_the_reads_and_the_actions_are_told_apart():
    assert {n for n, fn in _ops().items() if kind_of(fn) == "read"} == READS


def test_what_goes_to_the_network_or_the_installer_gets_the_longest_time():
    assert {n for n, fn in _ops().items() if time_ms(fn) == CLASS_MS["script"]} == SCRIPT


def _release() -> um.ReleaseRef:
    return um.ReleaseRef(tag="v4.2.0", asset_url="https://example.org/DUMMY.tgz", sha256=SHA,
                         sig_url="https://example.org/DUMMY.tgz.sig", generation=2)


def _reason(why: um.FleetWhy) -> um.Reason:
    return um.Reason(why=why, detail="DUMMY", minutes=10, peer="DUMMY")


def _facts() -> list[um.FleetFact]:
    """По факту каждого вида: ни один вид уведомления набора не теряется на проводе."""
    return [um.FleetFact(kind=kind, slot=2, version="v4.2.0", prev="v4.1.0", reason=_reason("gateway"), tries=1,
                         minutes=10, mark=MOMENT)
            for kind in typing.get_args(um.FleetFactKind)]


def _out() -> um.FleetOut:
    return um.FleetOut(
        send=[um.Send(slot=2, what="upd", body=um.UpdBody(id="DUMMY", target="v4.2.0", digest=f"sha256:{SHA}",
                                                         why="catchup", hold=True, tries=1)),
              um.Send(slot=3, what="upd_commit", body=um.UpdBody(id="DUMMY")),
              um.Send(slot=4, what="upd_revert", body=um.UpdBody(id="DUMMY", to="v4.1.0"))],
        server="apply", step=_release(), facts=_facts(), live=True, final=False)


def _run() -> um.FleetRun:
    return um.FleetRun(id="DUMMY", tag="v4.2.0", prev="v4.1.0", state="rolling_back", at=MOMENT,
                       steps=[um.RunStep(slot=None, tag="v4.2.0"), um.RunStep(slot=2, tag="v4.2.0")], undo=1,
                       failed_main=False, failed_slot=2, reason=_reason("gw_no_answer"), revert_failed_main=True,
                       revert_failed=[3], reason_main=_reason("server_held_away"), main_undone=False,
                       server_step="revert", message=um.MessageRef(chat=1, message=2))


def _gw() -> um.FleetGw:
    step = um.GwStep(run="DUMMY", target="v4.2.0", prev="v4.1.0", state="failed", step="DUMMY",
                     error=_reason("gateway"), why="fleet", hold=True, tries=2, next_at=MOMENT, final=False)
    return um.FleetGw(slot=2, name="DUMMY", label="", version="v4.1.0", online=True, seen=MOMENT, active=False,
                      device=True, upd=True, release=True, participant=True, bot="DUMMY_bot", want="v4.2.0",
                      step=step)


def test_the_answers_make_a_round_trip():
    after = rm.AfterVersion(out=True, inn=False, line=True, back=False, peer="DUMMY", version="4.2.0",
                            floor="4.1.0", peer_version="4.1.0", peer_floor="4.0.0")
    target = um.Target(tag="v4.2.0", body="DUMMY")
    samples = [
        um.UpdatesState(available="v4.2.0", target="v4.2.0", muted=False, checked=MOMENT,
                        blocked=um.Blocked(why="migration_generation", tag="v4.2.0", generation=2,
                                           release_generation=3),
                        skipped=[um.Skipped(tag="v4.3.0", why="meta_bad", detail="DUMMY"),
                                 um.Skipped(tag="v4.3.1", why="no_meta")]),
        um.UpdatesState(available="", target="", muted=True, checked=None, blocked=None, skipped=[]),
        um.Checked(target=target, failed=False),
        um.Checked(target=None, failed=True),
        um.CheckFacts(found=target, failed=False, announce=target),
        um.StartFacts(applied=um.Applied(tag="v4.2.0", ok=True, installed="4.2.0", changes="DUMMY", how="own"),
                      fleet=_out()),
        um.StartFacts(applied=None, fleet=um.FleetOut(send=[], server="", step=None, facts=[], live=False,
                                                      final=False)),
        um.PrevSwept(dropped=True, version=""),
        um.MessageRef(chat=-1, message=1),
        _out(),
        um.FleetPlan(release="v4.1.0", tag="v4.2.0", body="DUMMY", server="v4.1.0", server_want="v4.2.0",
                     gw_changes=True, needs_gw=True, needs_gw_ver="v4.2.0", gateways=[_gw()], run=_run(),
                     pair_after=after, settled=False, wait=um.Wait(why="outside", slot=2, target="v4.2.0"),
                     expect=um.Expect(slots=[2, 3], until=MOMENT)),
        um.RunProgress(tag="v4.2.0", n=1, total=3),
        um.FleetCard(row=_gw(), release="v4.1.0", run=None),
        um.ReleasePlan(kind="down", tag="v4.1.0", version="4.1.0", installed="4.2.0", digest=f"sha256:{SHA}",
                       withdrawn="DUMMY", release=_release()),
        um.ReleasePlan(kind="same", tag="v4.2.0", version="4.2.0", installed="4.2.0", digest="", withdrawn="",
                       release=None),
        um.Fetched(path="/DUMMY/restore-pending.release.tgz", sig="DUMMY"),
        um.Ack(id="DUMMY", state="done", step="DUMMY", error=""),
    ]
    for sample in samples:
        assert codec.decode(type(sample), codec.encode(type(sample), sample)) == sample, sample


def test_every_reason_of_the_set_makes_a_round_trip():
    for why in typing.get_args(um.FleetWhy):
        sample = _reason(why)
        assert codec.decode(um.Reason, codec.encode(um.Reason, sample)) == sample, why


def test_the_kinds_of_facts_are_the_notifications_of_the_set():
    assert set(typing.get_args(um.FleetFactKind)) == {
        "gw_caught_up", "gw_followed_up", "gw_followed_down", "gw_catchup_failed", "gw_catchup_given_up",
        "server_rolled_back"}


def test_the_operations_carry_their_arguments():
    ops = _ops()
    MethodCodec(ops["updates.apply"], owner="updates").encode_params({"target": _release(), "hold": "DUMMY"})
    delivered = MethodCodec(ops["updates.fleet_delivered"], owner="updates")
    params = {"slot": 2, "what": "upd_commit", "body": um.UpdBody(id="DUMMY")}
    assert delivered.decode_params(delivered.encode_params(params)) == params


_FACT = {"kind": "server_rolled_back"}


@pytest.mark.parametrize("tp, wire", [
    (um.FleetFact, {"kind": "gw_lost"}),                             # такого вида факта нет
    (um.FleetFact, {**_FACT, "slot": 0}),                            # слоты — с первого
    (um.FleetFact, {**_FACT, "minutes": 61}),                        # окно сторожа — до часа
    (um.Reason, {"why": "network"}),                                 # такой причины нет
    (um.UpdBody, {"id": "DUMMY", "why": "manual"}),                  # и такого повода команды
    (um.Send, {"slot": 2, "what": "upd_drop", "body": {"id": "DUMMY"}}),   # и такой команды
    (um.Target, {"tag": "v4.2.0", "body": "x", "notes": ""}),        # лишнее поле
    (um.ReleaseRef, {"tag": "v4.2.0", "asset_url": None, "sha256": "ab", "sig_url": None, "generation": 0}),
    (um.MessageRef, {"chat": 1, "message": 0}),                      # сообщений с номером 0 нет
    (um.Expect, {"slots": [2], "until": "2026-11-05 14:05"}),        # момент не по форме
])
def test_a_value_out_of_form_is_refused(tp, wire):
    with pytest.raises(ApiError):
        codec.decode(tp, wire)

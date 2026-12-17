"""Места портов сервера: каждое создано функцией роли, передано ровно одной сборке и привязано исполнением того
класса, который ему положен; исполнение — класс `serves.py` модуля выше владельца порта.

Цена ошибки: два исполнения одного протокола тип не различает — у кода завершения (`identity.Completes`) их два,
приглашение в профиль и передача устройства; переставленные, они уводят принятое приглашение в передачу устройства, и
на живом сервере не работает ни то, ни другое. Своё исполнение того же протокола вместо исполнения верхнего, класс
не из `serves.py`, место, созданное мимо записи, — тоже зелёный тип.
"""
from __future__ import annotations

import pytest

from awgbot.agent.backups import serves as backups_serves
from awgbot.agent.blocks import serves as blocks_serves
from awgbot.agent.channels.telegram import serves as telegram_serves
from awgbot.agent.devices import serves as devices_serves
from awgbot.agent.firewall import serves as firewall_serves
from awgbot.agent.identity import serves as identity_serves
from awgbot.agent.kernel.wiring import Solo
from awgbot.agent.migration import serves as migration_serves
from awgbot.agent.notify.eventq import serves as eventq_serves
from awgbot.agent.notify.mail import serves as mail_serves
from awgbot.agent.people import serves as people_serves
from awgbot.agent.peers import serves as peers_serves
from awgbot.agent.routing import serves as routing_serves
from awgbot.agent.settings import serves as settings_serves
from awgbot.agent.slots import serves as slots_serves
from awgbot.agent.sshaccess import serves as sshaccess_serves
from awgbot.agent.subscription import serves as subscription_serves
from awgbot.agent.traffic import serves as traffic_serves
from awgbot.agent.updates import serves as updates_serves
from awgbot.agent.users import serves as users_serves

from ._make import Rig, assemble, bind_calls, executors, handed, rank

# место (сборка, получившая его, и аргумент) → классы исполнения по порядку
TABLE: dict[str, tuple[type, ...]] = {
    "kernel.writes": (Solo,),
    "access.actors": (identity_serves.Actors,),
    "access.owners": (devices_serves.Owners,),
    "identity.completes.profile": (people_serves.Invites,),
    "identity.completes.holder": (devices_serves.Handovers,),
    "identity.admin_profile": (users_serves.AdminProfile,),
    "settings.owners": (settings_serves.Owners,),
    "notify.eventq.mailer": (mail_serves.Mailer,),
    "notify.eventq.presence": (eventq_serves.Always,),
    "notify.eventq.dialog": (telegram_serves.Dialog,),
    "notify.eventq.sources": (slots_serves.Sources,),
    "notify.mail.egress": (mail_serves.Always,),
    "users.dependents": (devices_serves.Dependents, blocks_serves.Dependents, traffic_serves.Dependents,
                         subscription_serves.Dependents, routing_serves.Dependents),
    "blocks.pauses": (subscription_serves.Pauses,),
    "devices.peering": (peers_serves.Peering,),
    "devices.lifecycle": (blocks_serves.Lifecycle, traffic_serves.Lifecycle, slots_serves.Lifecycle,
                          routing_serves.Lifecycle),
    "devices.relocation": (migration_serves.Relocation,),
    "devices.reserved": (slots_serves.Reserved,),
    "peers.window": (migration_serves.Window,),
    "configs.lan": (slots_serves.Lan,),
    "configs.generation": (migration_serves.Generation,),
    "traffic.links": (routing_serves.Links,),
    "slots.traffic": (routing_serves.Traffic,),
    "slots.policy": (routing_serves.Policy,),
    "slots.filter": (firewall_serves.Filter,),
    "slots.releases": (updates_serves.Releases,),
    "slots.riders": (updates_serves.Rider, backups_serves.Rider),
    "routing.nat": (firewall_serves.Nat,),
    "routing.provisioning": (backups_serves.Provisioning,),
    "firewall.sshd": (sshaccess_serves.Sshd,),
}
# Исполнение своего же модуля законно только там, где верхнего нет по природе: «всегда» очереди событий и почты
# (на сервере присутствие и выход наружу не проверяются) и владельцы настроек — сборка над всеми модулями роли.
SAME_LAYER = frozenset({"notify.eventq.presence", "notify.mail.egress", "settings.owners"})


@pytest.fixture
def rig(tmp_path, monkeypatch) -> Rig:
    return assemble(tmp_path, monkeypatch, role="server")


def test_every_place_is_created_once_handed_to_one_build_and_bound(rig):
    labels = [p.label for p in rig.places]
    assert len(labels) == len(set(labels)), "место порта с одним именем создано дважды"
    assert len(rig.places) == bind_calls("server"), "место создано мимо записи мест — проверка его не видит"
    got = handed(rig)
    assert {id(p) for _, p in got.values()} == {id(p) for p in rig.places}, "место не передано ровно одной сборке"
    assert len(got) == len(rig.places), "одно место передано двум сборкам"
    loose = sorted(p.label for p in rig.places if not p.bound)
    assert not loose, "порт не привязан сборкой — откажет первый вызов на сервере: " + ", ".join(loose)


def test_each_place_holds_the_executor_of_its_row(rig):
    got = {k: tuple(type(x) for x in executors(p.get())) for k, (_, p) in handed(rig).items()}
    assert set(got) == set(TABLE), f"места сервера не те: лишние {sorted(set(got) - set(TABLE))}, " \
                                   f"нет {sorted(set(TABLE) - set(got))}"
    wrong = {k: [c.__qualname__ for c in v] for k, v in got.items() if v != TABLE[k]}
    assert not wrong, f"место исполняет не тот класс: {wrong}"


def test_the_code_completions_are_told_apart_by_their_purpose(rig):
    """Два исполнения одного протокола — по ключу словаря, который получила сборка `identity`, а не по метке места."""
    completes = rig.calls["identity"]["completes"]
    assert isinstance(completes["profile"].get(), people_serves.Invites), "код приглашения ушёл не приглашениям"
    assert isinstance(completes["holder"].get(), devices_serves.Handovers), "код передачи ушёл не устройствам"


def test_each_executor_is_a_serves_class_of_a_module_above_the_owner(rig):
    ranks = rank(rig)
    wrong = []
    for key, (owner, p) in handed(rig).items():
        if key == "kernel.writes":                                  # порт ядра: пары нет — `Solo` ядра
            continue
        for x in executors(p.get()):
            mod = type(x).__module__
            by = mod.removeprefix("awgbot.agent.").removesuffix(".serves")
            if not mod.endswith(".serves") or by not in ranks:
                wrong.append(f"{key} ← {mod}: не `serves.py` модуля роли")
            elif key in SAME_LAYER:
                if by != owner:
                    wrong.append(f"{key} ← {by}: «всегда» — у владельца")
            elif ranks[by] <= ranks[owner]:
                wrong.append(f"{key} ← {by}: не выше владельца {owner}")
    assert not wrong, "исполнение порта не по правилу сборки: " + "; ".join(wrong)


def test_lists_of_executors_come_in_layer_order(rig):
    """Перечни исполнений — модули выше владельца порта в порядке слоёв сервера."""
    got = {key: [type(x).__module__.removeprefix("awgbot.agent.").removesuffix(".serves") for x in p.get()]
           for key, (_, p) in handed(rig).items() if key in ("users.dependents", "devices.lifecycle", "slots.riders")}
    assert got == {"users.dependents": ["devices", "blocks", "traffic", "subscription", "routing"],
                   "devices.lifecycle": ["blocks", "traffic", "slots", "routing"],
                   "slots.riders": ["updates", "backups"]}, got
    assert [r.family for r in handed(rig)["slots.riders"][1].get()] == ["upd", "restore"]

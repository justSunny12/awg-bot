"""Правило `AllowedIPs` конфига линка против подсетей интерфейса шлюза по умолчанию: проверка до первого действия.

Подсети интерфейса — по обходу `gw.host` последнего такта (`gw.host.plumbing().lan_nets`); пересечение с ними —
отказ документа целиком с кодом `link_allowed_ips`, шлюз не тронут. Подсети не узнаны — эта часть правила проходит
мимо: пересечение ловит второй рубеж (скрипт линка при постановке).

Цена ошибки: конфиг линка, чьи `AllowedIPs` накрывают локальную сеть шлюза, уводит его собственную сеть в туннель —
шлюз теряет связь с роутером и с локальной сетью; без проверки до первого действия юнит обвязки уже переписан, когда
скрипт линка откажет, — откат на полпути.
"""
from __future__ import annotations

from awgbot.agent.wire.gwchan import doc

from ._make import REJECTED, Rig, document, link_conf

MOVED = doc.LinkConf(conf=link_conf("vpn2.example.org:51821"))     # отличается от стоящего: линк едет в apply


def test_allowed_ips_over_an_interface_subnet_reject_the_whole_document(rig: Rig) -> None:
    rig.scene.lan_nets = ("10.8.0.0/16",)                 # накрывает подсеть пользователей из AllowedIPs линка
    ack = rig.send(document(link=MOVED))
    assert rig.scene.writes() == [], f"шлюз тронут до отказа: {rig.scene.writes()}"
    assert ack is not None and set(ack.failed) == {"*"}, ack
    assert ack.failed["*"].c == "link_allowed_ips", ack.failed
    [ev] = rig.events.of(REJECTED)
    assert (ev.fields["reason"], ev.fields["section"]) == ("link_allowed_ips", "link"), ev.fields


def test_a_subnet_inside_the_link_net_is_an_overlap_too(rig: Rig) -> None:
    rig.scene.lan_nets = ("192.168.50.0/24", "10.99.0.0/31")
    ack = rig.send(document(link=MOVED))
    assert ack is not None and ack.failed.get("*") is not None and ack.failed["*"].c == "link_allowed_ips", ack
    assert rig.scene.writes() == []


def test_interface_subnets_apart_from_allowed_ips_let_the_document_through(rig: Rig) -> None:
    rig.scene.lan_nets = ("192.168.50.0/24", "172.16.5.0/24")
    ack = rig.send(document(link=MOVED))
    assert ack is not None and "*" not in ack.failed, ack
    assert "gwhost.apply" in rig.scene.writes()
    assert rig.events.of(REJECTED) == []


def test_unknown_interface_subnets_skip_this_part_of_the_rule(rig: Rig) -> None:
    """Не узнать — не «пересекается»: документ идёт дальше, второй рубеж остаётся у скрипта линка."""
    rig.scene.lan_nets = None
    ack = rig.send(document(link=MOVED))
    assert ack is not None and "*" not in ack.failed, ack
    assert "gwhost.apply" in rig.scene.writes()


def test_no_interface_subnets_is_no_overlap(rig: Rig) -> None:
    rig.scene.lan_nets = ()
    ack = rig.send(document(link=MOVED))
    assert ack is not None and "*" not in ack.failed, ack

"""Прежние имена порта входа поверх модуля агента: слова такта — события очереди
с прежними именами, гостевой экземпляр модуля не собирает и отвечает так же,
как отвечал фасад sshd у гостя.

Цена ошибки: событие без имени или с чужим — тревога о запертом сервере
теряется в разборе журнала; гость с собранным модулем — сверка порта трогает
sshd хоста, которым гость не управляет; гость без ответа — экран «🛡 SSH-доступ»
падает вместо «не прочитано».
"""
from datetime import timezone

import pytest

from awgbot.common import config
from awgbot.domain.services import ServiceError
from awgbot.infra import nftguard, sshd
from awgbot.agent.sshaccess.model import SshNote
from awgbot.proto import events as ev
from awgbot.render import events as render
from tests import eventkit
from tests.integration.test_firewall import fw, sshd_owner_fake

__all__ = ["fw", "sshd_owner_fake"]


def test_the_drift_notes_keep_their_event_names(services, fw, sshd_owner_fake, monkeypatch):
    from awgbot.common import settings
    store, _ = fw
    store["app.network.ssh_port"] = 22
    store["app.firewall.enabled"] = True
    monkeypatch.setattr(settings, "get_int", lambda k, d=0: int(store.get(k, d)))
    sshd_owner_fake["listening"] = [2222]
    assert services.ssh_port_drift_notes() == [] and eventkit.said_names(services) == [ev.evt_firewall_ssh_port_locked]
    eventkit.take(services)
    sshd_owner_fake["owner"] = sshd.SshdOwner("omv", "DUMMY-where", 2200, "", ["/etc/ssh/sshd_config"])
    sshd_owner_fake["listening"] = [2200]
    assert services.ssh_port_drift_notes() == []
    (note,) = eventkit.queued(services)
    assert (note.kind, note.variant, note.role, note.urgency) == (ev.evt_firewall_ssh_port_followed, "server",
                                                                  "admin", "normal")
    assert note.fields == {"before": 22, "after": 2200, "owner": "omv"}
    # слова шаблона на полях события — те же, что место говорило прежней функцией
    shown = render.find(note.kind, note.variant, "admin").marked(note.fields, timezone.utc)
    assert shown == services._ssh_text(SshNote("port_followed", conf=22, listening=2200, owner="omv"))


def test_the_open_note_keeps_its_event_name_and_shows_five_names(services, fw, monkeypatch, tmp_path):
    store, _ = fw
    names = [f"n{i}.example.org" for i in range(7)]
    store["app.firewall.enabled"] = True
    store["app.firewall.ssh_allow"] = names
    monkeypatch.setattr(nftguard, "_resolve", lambda h: [])
    monkeypatch.setattr(nftguard, "RULES_FILE", str(tmp_path / "none.nft"))
    assert services.firewall_open_notes() == []
    [note] = eventkit.queued(services, ev.evt_firewall_ssh_open_to_all)
    assert note.fields == {"names": names}
    shown = render.resolve_refs(render.find(note.kind, "", "admin").marked(note.fields, timezone.utc), lambda k, i: None)
    assert all(n in shown for n in names[:5]) and names[5] not in shown and "[+2]" in shown


def test_the_guest_builds_no_module_and_answers_as_the_facade_did(services, monkeypatch):
    monkeypatch.setattr(config, "GUEST", True)
    services.__dict__.pop("agent", None)
    assert services.agent.sshaccess is None
    with pytest.raises(ServiceError) as busy:
        services.ssh_port_busy(2222)
    assert str(busy.value) == sshd.GUEST_REFUSED
    with pytest.raises(ServiceError) as change:
        services.ssh_port_change(2222)
    assert str(change.value) == sshd.GUEST_REFUSED
    with pytest.raises(sshd.SshdError) as owner:
        services.ssh_owner()
    assert str(owner.value) == sshd.GUEST_REFUSED
    drift = services.ssh_port_drift()
    assert (drift["known"], drift["listening"], drift["drift"], drift["ports"]) == (False, None, False, [])
    assert services.ssh_port_drift_notes() == [] and services.firewall_open_notes() == []


def test_a_bad_port_is_refused_before_the_module(services, monkeypatch):
    services.__dict__.pop("agent", None)
    monkeypatch.setattr(type(services), "_ssh", lambda self: pytest.fail("до модуля дошёл порт вне 1…65535"))
    for call in (services.ssh_port_busy, services.ssh_port_change):
        with pytest.raises(ServiceError):
            call(0)

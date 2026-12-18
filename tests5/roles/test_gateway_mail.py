"""Роль шлюза собирает очередь событий без почтового модуля."""
from ._make import assemble


def test_gateway_event_queue_has_no_mailer(tmp_path, monkeypatch):
    rig = assemble(tmp_path, monkeypatch)
    assert "notify.mail" not in rig.calls
    assert "notify.mail" not in {m.name for m in rig.assembled.modules}
    place = next(p for p in rig.places if p.label == "notify.eventq.mailer")
    assert not place.bound
    assert rig.calls["notify.eventq"]["mailer"] is place

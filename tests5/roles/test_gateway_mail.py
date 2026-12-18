"""Роль шлюза собирает очередь событий без почтового модуля."""
from ._make import assemble


def test_gateway_event_queue_has_no_mailer(tmp_path, monkeypatch):
    rig = assemble(tmp_path, monkeypatch)
    assert "notify.mail" not in rig.calls
    assert "notify.mail" not in {m.name for m in rig.assembled.modules}
    assert all(p.label != "notify.eventq.mailer" for p in rig.places)
    assert rig.calls["notify.eventq"].get("mailer") is None

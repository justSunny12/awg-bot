"""Показ приостановки под тихой блокировкой — правило `Closure.shown` на стенде без подписок.

Порт `blocks.Pauses` — подставной (`AdminPauses`): на паузе администратора — те, кого тест назвал.

Цена ошибки: приостановка, поставленная вместе с тихой блокировкой, видна пользователю или держателю —
тихая блокировка выдаёт себя; своя пауза владельца под тихой блокировкой пропадает с его экранов; ручная
причина устройства раскрывает паузу на одной карточке при молчащей главной; порт зовут на каждое чтение.
"""
from __future__ import annotations


def _closed(w, reason="admin_silent"):
    """Профиль с устройством, переданным держателю: ручная причина профиля и приостановка — как их кладут
    подписки (на профиль и на каждое устройство)."""
    p = w.user(700)
    d = w.dev(p)
    holder = w.hand(d, 700, 800)
    w.blocks.profile_block(p, reason)
    w.blocks.profile_put(p, "paused", True)
    w.blocks.device_put(d, "paused", True)
    return p, d, holder


def _shown(w, p, d, holder):
    """`shown` всех пяти чтений: профиль, устройства владельца, устройство, переданные, перечень профилей."""
    return {"profile": w.blocks.profile(p).shown,
            "devices": [c.shown for c in w.blocks.devices(p)],
            "device": w.blocks.device(d).shown,
            "held": [c.shown for c in w.blocks.held(holder)],
            "profiles": [c.shown for c in w.blocks.profiles() if c.profile == p]}


def test_an_admin_pause_under_the_silent_reason_is_hidden_everywhere(w):
    p, d, holder = _closed(w)
    w.ports["pauses"].admin.add(int(p))
    assert _shown(w, p, d, holder) == {"profile": [], "devices": [[]], "device": [], "held": [[]],
                                       "profiles": [[]]}
    assert w.blocks.profile(p).reasons == ["admin_silent", "paused"], "скрыт показ — пропали и сами причины"
    assert w.blocks.device(d).reasons == ["admin_silent", "paused"]


def test_the_owner_pause_under_the_silent_reason_stays_visible(w):
    p, d, holder = _closed(w)
    assert _shown(w, p, d, holder) == {"profile": ["paused"], "devices": [["paused"]], "device": ["paused"],
                                       "held": [["paused"]], "profiles": [["paused"]]}


def test_a_device_manual_reason_does_not_reveal_the_admin_pause(w):
    p, d, _ = _closed(w)
    w.ports["pauses"].admin.add(int(p))
    w.blocks.device_put(d, "admin_notified", True)
    assert w.blocks.device(d).shown == ["admin_notified"], "ручная причина устройства раскрыла паузу"
    assert w.blocks.profile(p).shown == []


def test_the_port_is_asked_only_when_nothing_else_decides(w):
    pauses = w.ports["pauses"]
    p = w.user(700)
    d = w.dev(p)
    w.blocks.profile_block(p, "admin_silent")
    w.blocks.profile(p), w.blocks.device(d), w.blocks.profiles()
    assert pauses.calls == [], "порт спрошен без приостановки на цели"
    w.blocks.profile_block(p, "admin_notified")
    w.blocks.profile_put(p, "paused", True)
    w.blocks.device_put(d, "paused", True)
    pauses.admin.add(int(p))
    assert w.blocks.profile(p).shown == ["admin_notified", "paused"]
    assert w.blocks.device(d).shown == ["admin_notified", "paused"]
    assert pauses.calls == [], "порт спрошен при видимой ручной причине на профиле"
    w.blocks.profile_unblock(p, ["admin_notified"])
    assert w.blocks.profile(p).shown == []
    assert pauses.calls == [int(p)], "решающий вопрос не задан ровно один раз"

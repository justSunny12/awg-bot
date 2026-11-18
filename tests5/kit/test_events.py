"""Самопроверка сбора событий и сигналов и их сверки с каталогом.

Цена ошибки: событие с опечаткой в имени, чужое событие, лишнее или пропущенное поле, значение не
того вида проходят тест модуля и падают только у живого администратора (запасной шаблон вместо
уведомления); событие откатившегося действия засчитано тестом как выпущенное.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.events import EmitError
from awgbot.proto.eventq import To
from tests5.kit import Catalog, EventLog, owner_of
from tests5.kit.events import shipped

CATALOG = Catalog.parse('''
[evt_health_link_down]
owner = "agent.health"
variants = ["plain", "loud"]
audience = ["admin", "user"]
actions = ["open:menu"]
[evt_health_link_down.fields]
n = "int"
addr = "address?"
[evt_health_link_down.variant.loud]
audience = ["admin"]
fields = { since = "moment" }

[evt_peers_alive]
owner = "agent.peers"
audience = ["admin"]

[sig_health_changed]
owner = "agent.health"
[sig_health_changed.fields]
keys = "list<str>"
''')


class _Tx:
    """Подписчик «после коммита» вместо ядра: исполнит отложенное по слову теста."""

    def __init__(self) -> None:
        self.later: list = []

    def after_commit(self, fn) -> None:
        self.later.append(fn)

    def commit(self) -> None:
        for fn in self.later:
            fn()
        self.later.clear()


def log(**kw) -> EventLog:
    return EventLog("health", catalog=CATALOG, **kw)


def test_an_emission_by_the_catalog_is_collected_with_its_fields():
    ev = log()
    assert ev.emit("evt_health_link_down", "plain", {"n": 2, "addr": "192.0.2.10"}) == (1,)
    assert ev.emit("evt_health_link_down", "plain", {"n": 3}, to=[To("admin"), To("user", 7)]) == (2, 3), \
        "номера строк — не по одной на адресата"
    assert ev.kinds() == [("evt_health_link_down", "plain")] * 2
    assert ev.of("evt_health_link_down")[0].fields == {"n": 2, "addr": "192.0.2.10"}


def test_unnamed_addressees_are_recorded_as_the_admin_and_an_empty_list_as_nobody():
    ev = log()
    ev.emit("evt_health_link_down", "plain", {"n": 1})
    ev.emit("evt_health_link_down", "plain", {"n": 2}, to=[To("user", 7)])
    assert ev.emit("evt_health_link_down", "plain", {"n": 3}, to=[]) == ()
    assert [e.to for e in ev.of("evt_health_link_down")] == [(To("admin"),), (To("user", 7),), ()], \
        "запись не несёт адресатов так, как их поймёт очередь ядра"


@pytest.mark.parametrize("kind, variant, fields, why", [
    ("evt_health_link_dwn", "plain", {"n": 1}, "нет в каталоге"),
    ("evt_peers_alive", "", {}, "за 'agent.peers'"),
    ("evt_health_link_down", "", {"n": 1}, "варианта ''"),
    ("evt_health_link_down", "quiet", {"n": 1}, "варианта 'quiet'"),
    ("evt_health_link_down", "plain", {}, "n: обязательное поле"),
    ("evt_health_link_down", "plain", {"n": 1, "extra": 1}, "extra: поля нет"),
    ("evt_health_link_down", "plain", {"n": "1"}, "не вида int"),
    ("evt_health_link_down", "plain", {"n": 1, "addr": "10.0.0.300"}, "не вида address?"),
    ("evt_health_link_down", "loud", {"n": 1}, "since: обязательное поле"),
])
def test_an_emission_out_of_the_catalog_fails_at_the_place_of_emission(kind, variant, fields, why):
    ev = log()
    with pytest.raises(EmitError, match=why):
        ev.emit(kind, variant, fields)
    assert ev.emitted == [], "отвергнутое событие засчитано"


def test_recipients_and_buttons_only_narrow_the_record():
    """Место выпуска сужает адресатов и кнопки записи (варианта), но не расширяет."""
    ev = log()
    with pytest.raises(EmitError, match="адресат 'user'"):
        ev.emit("evt_health_link_down", "loud", {"n": 1, "since": "2026-01-15T12:00:00+03:00"}, to=[To("user", 3)])
    with pytest.raises(EmitError, match="кнопки 'do:extend'"):
        ev.emit("evt_health_link_down", "plain", {"n": 1}, actions=["do:extend"])
    ev.emit("evt_health_link_down", "plain", {"n": 1}, to=[To("user", 3)], actions=["open:menu"])


def test_outside_strict_mode_the_flaw_is_kept_and_nothing_is_raised():
    ev = log(strict=False)
    ev.emit("evt_health_link_down", "plain", {})
    assert ev.flaws and "обязательное" in ev.flaws[0]


def test_an_emission_in_a_transaction_lands_only_with_its_commit():
    tx = _Tx()
    ev = log(kernel=tx)
    ev.emit("evt_health_link_down", "plain", {"n": 1})
    ev.signal("sig_health_changed", {"keys": ["a"]})
    assert ev.emitted == [] and ev.signalled == [], "выпуск виден до коммита"
    tx.commit()
    assert ev.kinds() == [("evt_health_link_down", "plain")] and ev.signals() == ["sig_health_changed"]
    ev.emit("evt_health_link_down", "plain", {"n": 2})
    tx.later.clear()                               # откат: отложенное не исполнится
    assert len(ev.emitted) == 1, "событие откатившейся транзакции засчитано"


def test_a_signal_is_checked_like_an_event():
    ev = log()
    with pytest.raises(EmitError, match="сигнала нет"):
        ev.signal("sig_health_changd", {"keys": []})
    with pytest.raises(EmitError, match="сигнала нет"):
        ev.signal("evt_health_link_down", {"n": 1})
    with pytest.raises(EmitError, match="keys: обязательное"):
        ev.signal("sig_health_changed", {})
    with pytest.raises(EmitError, match="нет в каталоге"):
        ev.emit("sig_health_changed", "", {"keys": []})


def test_owners_are_named_as_in_the_catalog():
    assert owner_of("notify.eventq") == "agent.notify.eventq"
    assert owner_of("kernel") == "agent.kernel"
    assert owner_of("upgrade42") == "upgrade42"


def test_the_shipped_catalog_is_read_and_its_kernel_records_are_the_kernels():
    """Каталог поставки читается обвязкой; два места выпуска ядра — за `agent.kernel`."""
    cat = shipped()
    assert cat.owner("evt_health_startup_remarks") == "agent.kernel"
    assert cat.owner("evt_service_action_log_trimmed") == "agent.kernel"
    assert cat.fields("evt_health_startup_remarks") == {"remarks": "list<remark>"}
    assert cat.owner("sig_settings_changed") == "agent.settings"

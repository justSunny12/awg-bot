"""Линк обвязки маршрутизации записью `base_link_put`: после развёртывания и перезапуска агента слоты развёрнуты.

Цена ошибки: после «Развернуть» и перезапуска линк обвязки пуст — доступ через шлюзы снова «не развёрнут», а
первый слот не находит своего линка; имя не по форме записано в файл и отвергнуто настройкой на старте — то же
без следа; имя не `awglink…` записано, а действия линка слота его не примут; повтор развёртывания переписывает файл настроек человека.
"""
from __future__ import annotations

import pytest

from awgbot.proto.errors import ApiError

KEY = "app.routing.gw_interface"


def _puts(w):
    return [p for p in w.conf().puts if p[0] == KEY]


def test_the_written_link_is_the_base_link_after_a_restart(make):
    w = make(settings={KEY: ""})
    assert w.slots.base_link() is None
    w.slots.base_link_put("awglink")
    assert _puts(w) == [(KEY, "awglink")]
    again = w.restart()
    assert again.slots.base_link() == "awglink"


def test_a_repeat_with_the_same_link_writes_nothing(make):
    w = make(settings={KEY: ""})
    w.slots.base_link_put("awglink")
    w.slots.base_link_put("awglink")
    assert _puts(w) == [(KEY, "awglink")]
    again = w.restart()
    again.slots.base_link_put("awglink")
    assert _puts(again) == [], "линк, уже действующий после перезапуска, записан ещё раз"


@pytest.mark.parametrize("name", ["", " awglink", "awglink ", " ", "a" * 16, "awggw", "a" * 15, "awglink" + "a" * 9,
                                  "awglink/1"])
def test_a_link_name_out_of_form_is_refused_and_not_written(make, name):
    w = make(settings={KEY: ""})
    with pytest.raises(ApiError) as e:
        w.slots.base_link_put(name)
    assert (e.value.name, e.value.data.get("path"), e.value.data.get("why")) == ("invalid", "$.link", "shape")
    assert _puts(w) == []
    assert w.slots.base_link() is None


def test_the_longest_name_the_link_actions_take_is_written(make):
    """Имя линка слота у действий службы хоста — `awglink` и до 8 знаков: длиннее или иное — отказ до записи."""
    w = make(settings={KEY: ""})
    w.slots.base_link_put("awglink" + "a" * 8)
    assert w.restart().slots.base_link() == "awglink" + "a" * 8


def test_a_settings_file_that_is_not_written_is_a_refusal(make, monkeypatch):
    w = make(settings={KEY: ""})

    def boom(decl, value):
        raise OSError("agent/routing.yaml: DUMMY")

    monkeypatch.setattr(w.conf(), "put", boom)
    with pytest.raises(ApiError) as e:
        w.slots.base_link_put("awglink")
    assert (e.value.name, e.value.data.get("why")) == ("failed", "conf")
    assert e.value.data.get("os")
    assert w.slots.base_link() is None

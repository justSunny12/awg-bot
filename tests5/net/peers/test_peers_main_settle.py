"""Дописка настроек основного по требованию уборки прежнего (`main_settle`) и занятость имени прежнего основного.

`main_settle` — как шаг старта, но строка `main` остаётся (её снимает только старт): настройки догнали строку —
`True` без службы хоста; не догнали — дописываются (порт из конфига нового основного); запись не удалась — `False`;
порт не прочитан — отказ службы хоста, ничего не записано. Имя прежнего основного, пока стоит его строка, — и после
гашения — окну не отдаётся: `failed{why: main}` без службы хоста.

Цена ошибки: прежний гаснет, пока файл настроек называет основным его, — скрипты хоста работают с погашенным
интерфейсом; окно с именем прежнего перезаписывает его строку, и адрес резолвера его подсети и записи на нём не
снимутся никогда.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.peers import model as peers_model
from awgbot.proto.errors import ApiError

from ._make import MAIN, MOVING
from .test_peers_promote import _failing_name, _rows, _window
from .test_peers_retired import _promoted

NAME = peers_model.AWG_INTERFACE


def _promoted_without_the_name(tmp_path, monkeypatch):
    """Финал, на котором запись имени оборвалась: строка `main` впереди настройки."""
    st, ports = _window(tmp_path)
    real = _failing_name(st, monkeypatch)
    st.api.iface_promote(MOVING)
    monkeypatch.setattr(st.conf, "put", real)
    assert str(st.conf.get(NAME)) != MOVING, "стенд: имя записалось"
    return st, ports


def test_settings_behind_the_main_row_are_written_and_the_row_stays(tmp_path, monkeypatch):
    st, ports = _promoted_without_the_name(tmp_path, monkeypatch)
    assert st.api.main_settle() is True
    assert str(st.conf.get(NAME)) == MOVING
    assert (MOVING, "main") in _rows(st), "дописка сняла строку main — её снимает только старт"


def test_settings_already_caught_up_are_true_without_the_host(tmp_path, monkeypatch):
    st, ports = _promoted_without_the_name(tmp_path, monkeypatch)
    assert st.api.main_settle() is True
    n = len(ports.scene.calls("iface.params"))
    assert st.api.main_settle() is True
    assert len(ports.scene.calls("iface.params")) == n, "догнавшие настройки спрашивают службу хоста"


def test_a_failed_write_is_false(tmp_path, monkeypatch):
    st, ports = _promoted_without_the_name(tmp_path, monkeypatch)
    _failing_name(st, monkeypatch)
    assert st.api.main_settle() is False


def test_an_unread_port_is_the_host_refusal_and_nothing_is_written(tmp_path, monkeypatch):
    st, ports = _promoted_without_the_name(tmp_path, monkeypatch)
    before = list(st.conf.puts)
    ports.scene.refuse("iface.params")
    with pytest.raises((HostRefused, ApiError)):
        st.api.main_settle()
    assert list(st.conf.puts) == before


def test_the_name_of_the_retired_former_main_is_not_given_to_a_window(tmp_path):
    st, ports = _promoted(tmp_path, retired=True)

    with pytest.raises(ApiError) as e:
        st.api.iface_define(MAIN, "10.8.3", None)
    assert (e.value.name, e.value.data.get("why")) == ("failed", "main"), e.value
    assert ports.scene.calls("iface.define") == [], "заведение окна дошло до службы хоста"
    assert [str(i.name) for i in st.api.former()] == [MAIN], "строка прежнего перезаписана"

"""Часть интерфейса, ждущая бота (`ui_*`), сервер без адаптера как законное состояние и состав договора модуля.

Цена ошибки: часть интерфейса из резервной копии теряется, пока бота нет; бот после перезапуска накатывает
более старое состояние интерфейса поверх нового; копия без бота не снимается; агент отвечает операциями,
которых в выпуске нет.
"""
from __future__ import annotations

import dataclasses
import os

import pytest

from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.agent.channels.telegram.model import UiLoaded
from awgbot.proto.errors import ApiError
from tests5.kit import fake

from . import _make

def _part(tmp_path, text: bytes = b"DUMMY-ui-part") -> int:
    path = tmp_path / f"part-{len(text)}-{os.getpid()}"
    path.write_bytes(text)
    return os.open(path, os.O_RDONLY)


# ── сервер без адаптера ──────────────────────────────────────────────────────

def test_without_a_bot_ui_export_fails_with_no_adapter(tmp_path):
    st = _make.stand_tg(tmp_path)
    with pytest.raises(ApiError) as e:
        st.api.ui_export()
    assert (e.value.name, e.value.data.get("why")) == ("failed", "no_adapter")


def test_without_a_bot_a_ui_part_waits_and_is_given_when_it_comes(tmp_path):
    st = _make.stand_tg(tmp_path)
    part = st.api.ui_put(_part(tmp_path))
    assert st.api.ui_pending() == part, "часть интерфейса без бота потеряна"
    fd = st.api.ui_take(part.print)
    assert os.read(fd, 100) == b"DUMMY-ui-part"
    st.api.ui_taken(part.print, UiLoaded(why=""))
    assert st.api.ui_pending() is None, "принятая часть ждёт снова"


def test_the_ui_result_carries_only_the_refusal_code():
    assert tuple(f.name for f in dataclasses.fields(UiLoaded)) == ("why",), "в итоге приёма поля, которых агент не читает"


def test_a_part_the_bot_refused_by_format_does_not_wait_again(tmp_path):
    st = _make.stand_tg(tmp_path)
    part = st.api.ui_put(_part(tmp_path))
    st.api.ui_take(part.print)
    st.api.ui_taken(part.print, UiLoaded(why="format"))
    assert st.api.ui_pending() is None, "часть не того формата ждёт бота снова"


def test_a_newer_ui_part_replaces_the_waiting_one(tmp_path):
    st = _make.stand_tg(tmp_path)
    st.api.ui_put(_part(tmp_path, b"DUMMY-first"))
    second = st.api.ui_put(_part(tmp_path, b"DUMMY-second-part"))
    assert st.api.ui_pending() == second
    with pytest.raises(ApiError) as e:
        st.api.ui_take("0" * 16)
    assert e.value.data.get("why") == "no_part"


def test_a_waiting_ui_part_is_on_disk_before_it_takes_its_name(tmp_path, monkeypatch):
    """Содержимое — на диск до подмены: иначе после пропажи питания под именем части лежит пустой файл, и бот
    получает его вместо интерфейса из копии."""
    st = _make.stand_tg(tmp_path)
    room = tmp_path / "ui-wait"
    order: list[tuple[str, int]] = []
    real_fsync, real_replace = os.fsync, os.replace

    def fsync(fd: int) -> None:
        order.append(("fsync", os.fstat(fd).st_size))
        real_fsync(fd)

    def replace(src, dst, **kw) -> None:
        if os.path.dirname(os.fspath(dst)) == str(room):
            order.append(("replace", os.stat(src).st_size))
        real_replace(src, dst, **kw)

    part = _part(tmp_path)
    monkeypatch.setattr(os, "fsync", fsync)
    monkeypatch.setattr(os, "replace", replace)
    st.api.ui_put(part)
    size = len(b"DUMMY-ui-part")
    assert order == [("fsync", size), ("replace", size)], "часть получила имя раньше, чем её содержимое легло на диск"


def test_with_a_bot_a_ui_part_is_handed_to_it_at_once(tmp_path):
    ui = fake(telegram_api.Ui)
    ui.answer("ui_import", UiLoaded(why=""))
    st = _make.stand_tg(tmp_path, ui=ui)
    st.api.ui_put(_part(tmp_path))
    assert len(ui.calls_of("ui_import")) == 1, "часть не отдана боту на связи"
    assert st.api.ui_pending() is None, "часть, принятая ботом сразу, ждёт его снова"


def test_a_part_the_bot_took_at_once_drops_the_older_waiting_one(tmp_path):
    """Бот не взял первую часть (отказал), она ждёт; вторую того же вида взял сразу — первая больше не ждёт:
    иначе после перезапуска бот накатил бы более старое состояние интерфейса поверх нового."""
    ui = fake(telegram_api.Ui)
    ui.raises("ui_import", ApiError("unavailable", {"why": "DUMMY"}))
    st = _make.stand_tg(tmp_path, ui=ui)
    first = st.api.ui_put(_part(tmp_path, b"DUMMY-first"))
    assert st.api.ui_pending() == first
    ui.reset("ui_import").answer("ui_import", UiLoaded(why=""))
    st.api.ui_put(_part(tmp_path, b"DUMMY-second-part"))
    assert st.api.ui_pending() is None, "прежняя часть осталась ждать после принятой ботом новой"
    with pytest.raises(ApiError) as e:
        st.api.ui_take(first.print)
    assert e.value.data.get("why") == "no_part"


def test_with_a_bot_ui_export_gives_the_bots_part_by_descriptor(tmp_path):
    ui = fake(telegram_api.Ui)
    ui.answer("identity", _info())
    ui.answer_with("ui_export", lambda: _part(tmp_path, b"DUMMY-export"))
    st = _make.stand_tg(tmp_path, ui=ui)
    st.api.adapter_up()
    assert os.read(st.api.ui_export(), 100) == b"DUMMY-export"
    assert ui.calls_of("ui_export") == [{}]


def test_a_bot_silent_on_export_is_no_adapter_and_not_a_failure_of_the_copy(tmp_path):
    ui = fake(telegram_api.Ui)
    ui.answer("identity", _info())
    ui.refuse("ui_export", "unavailable", {"via": "bot"})
    st = _make.stand_tg(tmp_path, ui=ui)
    st.api.adapter_up()
    with pytest.raises(ApiError) as e:
        st.api.ui_export()
    assert (e.value.name, e.value.data.get("why")) == ("failed", "no_adapter")


# ── состав договора ──────────────────────────────────────────────────────────

ADAPTER_AND_UI = {"adapter_up", "adapter", "adapter_put", "adapter_on", "adapter_off",
                  "ui_pending", "ui_take", "ui_taken", "ui_put", "ui_export"}


def test_only_server_serves_adapter_and_ui_part():
    assert {role: set(ops) for role, ops in telegram_api.SERVED.items()} == \
        {"server": ADAPTER_AND_UI}
    declared = {n for n in vars(telegram_api.Api) if not n.startswith("_")}
    assert declared == ADAPTER_AND_UI, "в договоре операция, которую роль не исполняет, или наоборот"


def test_the_module_ticks_only_to_ask_the_bot_and_its_start_leaves_an_adapter_off_alone(tmp_path):
    from awgbot.agent.channels.telegram.build import ASK_JOB
    st = _make.stand_tg(tmp_path)
    assert list(st.sched.jobs) == [ASK_JOB], "у адаптера появился такт"
    st.start()
    assert st.fakehost.ops() == [] and st.events.signals() == [], "старт модуля ходил к службе хоста или звал бота"


def _info():
    from awgbot.agent.channels.telegram.model import AdapterInfo
    return AdapterInfo(provider="telegram", bot_id=_make.BOT_ID, username="dummy_bot", name="DUMMY", ok=True)

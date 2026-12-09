"""Отпечаток части интерфейса от бота: действует только из перечня ждущих и только по форме.

Цена ошибки: бот (класс `bot` вправе звать `ui_taken`) отпечатком `../bot.db` или абсолютным путём удаляет правами
агента его базу или файл секретов; кодек пропускает к телу строку, которая становится путём.
"""
from __future__ import annotations

import os

import pytest

from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.agent.channels.telegram.model import UiLoaded
from awgbot.agent.channels.telegram.store import UI, Store
from awgbot.proto.codec import MethodCodec
from awgbot.proto.errors import ApiError
from awgbot.proto.types import SHAPES, UiPrint

from . import _make


def _part(tmp_path, text: bytes = b"DUMMY-ui-part") -> int:
    path = tmp_path / f"part-{len(text)}-{os.getpid()}"
    path.write_bytes(text)
    return os.open(path, os.O_RDONLY)


def _bait(tmp_path, name: str):
    path = tmp_path / name
    path.write_bytes(b"DUMMY-bait")
    return path


def _hostile(tmp_path) -> list[str]:
    absolute = str(_bait(tmp_path, "secrets.env"))
    return ["../bot.db", "../" * 8 + "bot.db", absolute, "sub/bot.db", "..", "AB" * 16, "0" * 32]


def _codec(method: str) -> MethodCodec:
    return MethodCodec(getattr(telegram_api.Api, method), owner=telegram_api.__name__)


def _wire(method: str, print: str) -> dict[str, object]:
    return {"print": print} if method == "ui_take" else {"print": print, "loaded": {"why": ""}}


@pytest.mark.parametrize("why", ["", "format"])
def test_a_print_outside_the_waiting_list_removes_nothing(tmp_path, why):
    st = _make.stand_tg(tmp_path)
    waiting = st.api.ui_put(_part(tmp_path))
    bait = _bait(tmp_path, "bot.db")
    for bad in _hostile(tmp_path):
        st.api.ui_taken(bad, UiLoaded(why=why))
    assert bait.read_bytes() == b"DUMMY-bait", "файл вне каталога частей удалён по отпечатку бота"
    assert (tmp_path / "secrets.env").read_bytes() == b"DUMMY-bait", "файл по абсолютному пути удалён"
    assert st.api.ui_pending() == waiting, "чужой отпечаток снял ждущую часть"
    assert (tmp_path / "ui-wait" / waiting.print).is_file(), "чужой отпечаток убрал файл ждущей части"


def test_a_file_in_the_parts_dir_not_in_the_list_is_left_alone(tmp_path):
    st = _make.stand_tg(tmp_path)
    st.api.ui_put(_part(tmp_path))
    stray = tmp_path / "ui-wait" / ("c" * 32)
    stray.write_bytes(b"DUMMY-stray")
    st.api.ui_taken("c" * 32, UiLoaded(why=""))
    assert stray.exists(), "файл каталога, которого нет в перечне ждущих, удалён"


def test_take_by_a_path_like_print_gives_no_part(tmp_path):
    st = _make.stand_tg(tmp_path)
    st.api.ui_put(_part(tmp_path))
    for bad in _hostile(tmp_path):
        with pytest.raises(ApiError) as e:
            st.api.ui_take(bad)
        assert (e.value.name, e.value.data.get("why")) == ("failed", "no_part"), bad


def test_the_regular_take_and_taken_path_is_unchanged_and_a_repeat_is_quiet(tmp_path):
    st = _make.stand_tg(tmp_path)
    part = st.api.ui_put(_part(tmp_path))
    assert SHAPES[UiPrint](part.print), "агент выдал отпечаток не той формы, что требует договор"
    assert os.read(st.api.ui_take(part.print), 100) == b"DUMMY-ui-part"
    st.api.ui_taken(part.print, UiLoaded(why=""))
    assert st.api.ui_pending() is None
    assert not (tmp_path / "ui-wait" / part.print).exists(), "принятая часть осталась файлом"
    st.api.ui_taken(part.print, UiLoaded(why=""))                 # повтор приёма — без отказа
    assert st.api.ui_pending() is None


@pytest.mark.parametrize("method", ["ui_take", "ui_taken"])
@pytest.mark.parametrize("bad", ["../bot.db", "/var/lib/awgbot/bot.db", "ab" * 4, "ab" * 32, "a" * 31, "a" * 33])
def test_the_codec_refuses_a_print_of_another_length_before_the_body(method, bad):
    with pytest.raises(ApiError) as e:
        _codec(method).decode_params(_wire(method, bad))
    assert e.value.name == "invalid"


@pytest.mark.parametrize("method", ["ui_take", "ui_taken"])
def test_the_codec_passes_a_print_of_the_agents_form(method):
    good = "0123456789abcdef" * 2
    assert _codec(method).decode_params(_wire(method, good))["print"] == good


@pytest.mark.parametrize("bad", ["../" * 10 + "db", "/" + "a" * 31, "A" * 32, "g" * 32, "a" * 30 + ".."])
def test_a_print_of_the_right_length_but_not_hex_is_not_a_path(tmp_path, bad):
    assert len(bad) == 32 and not SHAPES[UiPrint](bad)
    st = _make.stand_tg(tmp_path)
    st.api.ui_put(_part(tmp_path))
    with pytest.raises(ApiError) as e:
        st.api.ui_take(bad)
    assert e.value.data.get("why") == "no_part"


@pytest.mark.parametrize("method", ["ui_take", "ui_taken"])
@pytest.mark.parametrize("bad", ["A" * 32, "ABCDEF0123456789" * 2, "g" * 32])
def test_a_print_of_the_right_length_but_not_lower_hex_is_a_shape_refusal_of_the_codec(method, bad):
    with pytest.raises(ApiError) as e:
        _codec(method).decode_params(_wire(method, bad))
    assert (e.value.name, e.value.data.get("why")) == ("invalid", "shape"), e.value


def test_a_print_planted_in_the_own_record_is_no_path(tmp_path):
    """Отпечаток из своей записи кодек не видел: не по форме — части нет, вне каталога ничего не тронуто."""
    st = _make.stand_tg(tmp_path)
    bait = _bait(tmp_path, "bot.db")
    store = Store(st.kernel)
    store.put(UI, {"parts": [{"print": "../bot.db"}, {"print": str(bait)}]})
    assert st.api.ui_pending() is None, "отпечаток из записи стал путём вне каталога частей"
    st.api.ui_put(_part(tmp_path))                     # новая часть снимает прежние — их файлы не трогаются
    assert bait.read_bytes() == b"DUMMY-bait", "файл вне каталога частей удалён по отпечатку из записи"

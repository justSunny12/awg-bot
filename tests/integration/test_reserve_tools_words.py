"""Инструменты терминала при паре серверов — то, что читает базу:
`tools/rsvafter.py` во второй половине обновления («откуда» — прежняя версия,
а не установленный код) и `tools/rsvbusy.py` — причина отказа словами экрана
«🛟 Резерв», а не внутренним именем состояния.

Цена ошибки: вторая половина, сравнившая новый код с самим собой, молчит о
паре, которую обновление только что сломало; «(leaving)» в отказе обновления
человеку ничего не говорит — непонятно, чего ждать и что делать.
"""
from __future__ import annotations

import pytest

from awgbot.common import config
from awgbot.common.compat import COMPAT_FLOOR
from awgbot.domain.services.reserve import state as rsv_state
from tests.integration import _reserve_common as rc

pytestmark = pytest.mark.integration


@pytest.fixture()
def paired(services, tmp_path, monkeypatch):
    """Сервер в паре с «Beta» 4.2.0 той же линии; установлен уже новый код (вторая половина)."""
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "INSTALLED_VERSION", "5.0.0")
    rc.pair_row(services)
    services.rsv_put("rsv_peer_state", {"version": "4.2.0", "name": "Beta", "floor": "4.0.0"})
    return services


def _tool(mod, capsys, *args) -> tuple[int, str, str]:
    code = mod.main(list(args))
    cap = capsys.readouterr()
    return code, cap.out, cap.err


# ── tools/rsvafter.py во второй половине ────────────────────────────────────

def test_the_second_half_compares_with_the_old_version_not_with_the_installed_code(paired, capsys):
    from tools import rsvafter
    assert _tool(rsvafter, capsys, "5.0.0", "5.0.0", "4.2.0", "4.0.0") == (0, (
        "Пара с сервером «Beta» останется, но резерв работать не будет: выпуски серверов окажутся "
        "несовместимы (здесь v5.0.0, там v4.2.0). Заработает, когда «Beta» обновится до v5.0.0\n"), "")
    # прежний вызов (откуда — установленный код, уже 5.0.0): действие будто ничего не меняет
    assert _tool(rsvafter, capsys, "5.0.0", "5.0.0") == (0, "", "")


def test_the_second_half_inside_the_line_has_nothing_to_say(paired, capsys):
    from tools import rsvafter
    paired.rsv_put("rsv_peer_state", {"version": "4.2.0", "name": "Beta", "floor": COMPAT_FLOOR})
    assert _tool(rsvafter, capsys, "4.2.0.1", COMPAT_FLOOR, "4.2.0", COMPAT_FLOOR) == (0, "", "")


# ── tools/rsvbusy.py: слова экрана «🛟 Резерв» ──────────────────────────────

AWAY = {
    "leaving": "пользователи этого сервера сейчас переезжают на резерв «Beta» — сначала их возврат",
    "away": "пользователи этого сервера сейчас у резерва «Beta» — сначала их возврат",
    "returning": "пользователи этого сервера сейчас возвращаются с резерва «Beta» — дождись конца возврата",
}
GUEST = {
    "taking": "сюда сейчас переезжают пользователи и бот «Beta» — сначала их возврат к нему",
    "serving": "здесь сейчас пользователи и бот «Beta» — сначала их возврат к нему",
    "releasing": "пользователи и бот «Beta» сейчас возвращаются отсюда к нему — дождись конца возврата",
}


@pytest.mark.parametrize("key, kind, words", [("rsv_out", "away", AWAY), ("rsv_in", "guest", GUEST)])
def test_the_busy_reason_speaks_the_words_of_the_reserve_screen(paired, capsys, key, kind, words):
    from tools import rsvbusy
    for st, why in words.items():
        paired.rsv_update(key, state=st)
        assert _tool(rsvbusy, capsys, "обновление", "--kind") == (3, f"{kind}\n{why}\n", ""), st
        assert f"({st})" not in why
        paired.rsv_update(key, state="home" if key == "rsv_out" else "idle")


def test_every_busy_state_of_the_reserve_has_its_words():
    """Состояние, добавленное в автомат пары, без слов здесь сторожем не пропускалось бы молча."""
    from tools import rsvbusy
    assert set(rsvbusy.AWAY_WORDS) == set(rsv_state.OUT_STATES) - {"home"}
    assert set(rsvbusy.GUEST_WORDS) == set(rsv_state.HOSTING)

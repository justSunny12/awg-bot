"""Слово поломки записи на шлюзе — одно правило (`gw.channel.model.broken_of`) у всех применяющих присланное.

Цена ошибки: «нет места» на одном модуле и «ввод-вывод» на другом при той же ошибке системы — администратор видит
разные причины одной беды, а повтор доставки просится не по тому слову.
"""
from __future__ import annotations

import pytest

from awgbot.agent.gw.channel.model import Broken, broken_of


@pytest.mark.parametrize(("detail", "want"), [
    ("ENOSPC", "no_space"), ("ENOSPC /var/lib/awg-bot", "no_space"),
    ("EROFS", "read_only"), ("EROFS /etc/awg-bot", "read_only"),
    ("EIO", "io"), ("", "io"), ("enospc", "io"), ("DUMMY ENOSPC", "io"), ("ENOSPC:", "io"),
])
def test_the_first_word_of_the_system_text_names_the_breakage(detail: str, want: Broken):
    """Текст отказа службы хоста — слово errno (`core.os.host`); слово — первое до пробела, дословно."""
    assert broken_of(detail) == want

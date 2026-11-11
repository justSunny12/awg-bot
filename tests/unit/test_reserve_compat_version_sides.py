"""Причина «нужен резерв не младше» называет стороны по признаку своей (`me`):
своя — «здесь vX», вторая — «у «Имя» vX», в обоих направлениях. Прежде
«здесь» стояло у отдающей стороны всегда — и в направлении к себе (отдаёт
второй сервер) «здесь» называло чужую версию: «у «Сервер 2» v4.2.0, здесь
v4.9.0» на самом «Сервер 2».

Цена ошибки: администратор видит у себя «здесь v4.9.0» при своей v4.2.0 и
обновляет не тот сервер.
"""
from __future__ import annotations

import pytest

from awgbot.domain.services.reserve import compat

pytestmark = pytest.mark.unit


def _side(**over) -> dict:
    kw = dict(name="Alpha", version="4.0.0", caps=list(compat.CAPS), gen=1, ports=[51820], ready=True,
              has_gateway=True, floor="4.0.0")
    kw.update(over)
    return compat.side(**kw)


def _me(**over) -> dict:
    return {**_side(**over), "me": True}


def test_the_outgoing_direction_keeps_its_words():
    """Мои пользователи → на «Beta» младше меня: прежняя строка."""
    ok, why = compat.direction_ready(_me(version="4.9.0"), _side(name="Beta", version="4.2.0", ports=[443]))
    assert (ok, why) == (False, "у «Beta» v4.2.0, здесь v4.9.0 — нужен резерв не младше")


def test_the_incoming_direction_names_this_side_here_and_the_other_by_name():
    """Пользователи «Alpha» → сюда, а здесь младше: «здесь» — своя версия, отдающая — по имени."""
    ok, why = compat.direction_ready(_side(name="Alpha", version="4.9.0"), _me(name="Beta", version="4.2.0", ports=[443]))
    assert (ok, why) == (False, "здесь v4.2.0, у «Alpha» v4.9.0 — нужен резерв не младше")
    assert "здесь v4.9.0" not in why


def test_sides_without_the_own_flag_are_both_named():
    ok, why = compat.direction_ready(_side(name="Alpha", version="4.9.0"), _side(name="Beta", version="4.2.0", ports=[443]))
    assert (ok, why) == (False, "у «Beta» v4.2.0, у «Alpha» v4.9.0 — нужен резерв не младше")

"""Слова кворума в канале шлюза: правило словаря канала «незнакомое поле пропускается молча» действует и на них.

Цена ошибки: шлюз более нового выпуска той же линии прислал слово кворума с полем, которого сервер не знает, —
строгий разбор выбросил бы слово целиком, и голос шлюза в кворуме пропал бы до обновления сервера.
"""
from __future__ import annotations

import pytest

from awgbot.agent.wire.gwchan import forms
from awgbot.agent.wire.quorum import words as qw
from tests5.wire.quorum.test_quorum_wire import Q_SAMPLES


@pytest.mark.parametrize("kind", tuple(qw.QKINDS))
def test_a_quorum_word_with_an_unknown_field_is_taken_without_it(kind):
    clean = qw.encode(Q_SAMPLES[kind])
    got = forms.take("quorum", {"t": kind, "seq": 3, "ts": 1700000000, **clean, "zz_future": [1, 2]})
    assert got == clean, "слово кворума с незнакомым полем отброшено или принято вместе с ним"


def test_a_quorum_word_out_of_form_is_still_refused():
    kind = next(iter(qw.QKINDS))
    clean = qw.encode(Q_SAMPLES[kind])
    field = next(iter(clean))
    with pytest.raises(forms.FormError):
        forms.take("quorum", {"t": kind, **clean, field: {"not": "its form"}})

"""Потолки времени (common/timeouts.py): наружу и между частями хоста.

Цена ошибки: потолок наружу больше 10 секунд — бот, висящий на зависшем
провайдере (правило проекта); вызов соседа без потолка — агент, ждущий core
бесконечно; потолок, который клиент может назвать любым, — исполнитель,
занятый одним вызовом на часы.
"""
import pytest

from awgbot.common import timeouts

pytestmark = pytest.mark.unit


def test_outbound_ceilings():
    assert 0 < timeouts.OUT_TOTAL <= 10
    assert 0 < timeouts.OUT_CONNECT <= 5
    assert timeouts.OUT_CONNECT <= timeouts.OUT_TOTAL


def test_local_ceilings_are_ordered():
    assert 0 < timeouts.LOCAL_CONNECT <= 5
    assert 0 < timeouts.LOCAL_HELLO <= timeouts.LOCAL_CALL <= timeouts.LOCAL_CALL_MAX
    assert 0 < timeouts.LOCAL_WRITE


def test_classes_of_work():
    """Потолки по классу работы: чтение, применение, скрипт; дольше скрипта вызовом
    не делается — только заданием."""
    assert (timeouts.LOCAL_READ, timeouts.LOCAL_APPLY, timeouts.LOCAL_SCRIPT) == (5.0, 60.0, 120.0)
    assert timeouts.LOCAL_CALL == timeouts.LOCAL_READ
    assert timeouts.LOCAL_CALL_MAX == timeouts.LOCAL_SCRIPT == 120.0


@pytest.mark.parametrize("dl,want", [
    (None, int(timeouts.LOCAL_CALL * 1000)),           # не назван — общий
    (250, 250),
    (1, 1),
    (0, 1),                                            # не меньше миллисекунды
    (-5, 1),
    (int(timeouts.LOCAL_CALL_MAX * 1000), int(timeouts.LOCAL_CALL_MAX * 1000)),
    (10**12, int(timeouts.LOCAL_CALL_MAX * 1000)),     # не выше потолка
])
def test_call_ms(dl, want):
    assert timeouts.call_ms(dl) == want


def test_queue_notice_and_class_table():
    """Ожидание места в доле — секунда, извещению — дольше (оно ждёт очереди, а не
    отбрасывается); таблица классов — в миллисекундах тех же потолков, длинное чтение —
    между чтением и скриптом."""
    assert 0 < timeouts.LOCAL_QUEUE <= timeouts.LOCAL_READ
    assert timeouts.LOCAL_QUEUE < timeouts.LOCAL_NOTICE <= timeouts.LOCAL_APPLY
    assert timeouts.LOCAL_READ < timeouts.LOCAL_WAIT < timeouts.LOCAL_SCRIPT
    assert timeouts.CLASS_MS == {"read": 5000, "apply": 60000, "script": 120000, "wait": 30000}
    assert max(timeouts.CLASS_MS.values()) == timeouts.call_ms(10 ** 9)

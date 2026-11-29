"""Исполнения портов нижних у модуля копий: `Rider` семейства `restore` (слоты) и `Provisioning` (маршруты); своих
портов у модуля нет.

Цена ошибки: слова восстановления шлюзам возит не тот модуль — шлюз после восстановления не узнаёт о нём; на
сервере снова появляется вопрос «мешает ли пара» — восстановление и осмотр отказывают без причины.
"""
from __future__ import annotations

from awgbot.agent.backups import api as backups_api
from awgbot.agent.backups import serves as backups_serves


def _serves():
    from awgbot.agent.backups import serves
    return serves


def test_there_are_no_ports_of_the_pair():
    for name in ("Hold", "Pair"):
        assert not hasattr(backups_api, name), f"порт пары {name} вернулся в договор копий"
    assert backups_serves.__all__ == ["Provisioning", "Rider"], "у модуля копий снова свои исполнения портов"


def test_the_rider_of_backups_carries_the_restore_family(b):
    rider = _serves().Rider(b.api)
    assert rider.family == "restore", "порт слотов модуля копий — не семейства restore"
    for name in ("opened", "word", "snapshot", "closed"):
        assert callable(getattr(rider, name, None)), f"у исполнения Rider нет {name}"

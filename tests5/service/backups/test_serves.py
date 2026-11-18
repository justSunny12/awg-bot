"""Исполнения портов у модуля копий: «пары нет» для `Hold` и `Pair` (роли без резерва) и порт слотов `Rider`
семейства `restore`.

Цена ошибки: на сервере без пары восстановление и осмотр отказывают «пара мешает»; копия ждёт приглашения,
которого нет; слова восстановления шлюзам возит не тот модуль — шлюз после восстановления не узнаёт о нём.
"""
from __future__ import annotations

from awgbot.agent.backups import api as backups_api


def _serves():
    from awgbot.agent.backups import serves
    return serves


def test_without_a_pair_nothing_holds():
    hold: backups_api.Hold = _serves().NoHold()
    assert hold.held() is None, "без пары «пара мешает»"


def test_without_a_pair_there_is_no_link_no_invitation_and_no_print():
    pair: backups_api.Pair = _serves().NoPair()
    assert pair.link() is None and pair.invite_live() is False and pair.print() == ""


def test_the_rider_of_backups_carries_the_restore_family(b):
    rider = _serves().Rider(b.api)
    assert rider.family == "restore", "порт слотов модуля копий — не семейства restore"
    for name in ("opened", "word", "snapshot", "closed"):
        assert callable(getattr(rider, name, None)), f"у исполнения Rider нет {name}"

"""Списки резолвера гостевой зоны: «не менялись» — только если применены.

Запись списков гостем (`infra/routing/feeds.write_dnsmasq_conf`) пропускается,
только когда текст совпадает и с файлом гостя, и с отметкой применения в каталоге
состояния зоны (копия списков, с которыми резолвер поднят). Совпало с файлом, но
отметки нет или в ней другое — файл переписывается заново (новый файл — новое
событие для наблюдения) и запись ждёт отметку, как обычная; не дождались — отказ.

Цена ошибки: после одного отказа перезапуска (наблюдение не поднялось, проверка
от root отказала, перезапуск дольше срока) все следующие сверки отвечают «без
изменений» — резолвер зоны без списков, РФ-трафик пользователей на резерве мимо
шлюза до первой смены списков.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from awgbot.infra.routing import feeds
from awgbot.infra.routing.base import RoutingError
from tests.zonekit import ZoneRuns, resolver_watch

pytestmark = pytest.mark.unit

TEXT = "nftset=/example.org/4#inet#awg_bot_route#vpn_base\n"
OTHER = "nftset=/example.net/4#inet#awg_bot_route#vpn_base\n"


def _clock(monkeypatch) -> list[float]:
    """Часы повторной записи: тест двигает их сам."""
    now = [1000.0]
    monkeypatch.setattr(feeds, "_clock", lambda: now[0])
    return now


def _mark(text: str) -> None:
    mark = Path(feeds.applied_path())
    mark.parent.mkdir(parents=True, exist_ok=True)
    mark.write_text(text, encoding="utf-8")


def test_a_failed_wait_is_followed_by_a_new_write_and_a_new_wait(tmp_path, monkeypatch):
    """Первый вызов — отказ ожидания; второй с тем же текстом (по сроку повторной записи) —
    снова проверка, запись и ожидание (и снова отказ), а не «без изменений»."""
    path = tmp_path / "dnsmasq-rf.conf"
    zone = ZoneRuns(monkeypatch)
    resolver_watch(monkeypatch, restarts=False)
    monkeypatch.setattr(feeds, "APPLY_WAIT_S", 0)
    now = _clock(monkeypatch)
    with pytest.raises(RoutingError):
        feeds.write_dnsmasq_conf(TEXT, str(path))
    first = os.stat(path).st_ino
    now[0] += feeds.REWRITE_AGAIN_S
    with pytest.raises(RoutingError):
        feeds.write_dnsmasq_conf(TEXT, str(path))
    assert [a[:2] for a in zone.argv()] == [("dnsmasq", "--test")] * 2, zone.argv()
    assert os.stat(path).st_ino != first, "файл не переписан новым — наблюдению нечего заметить"
    assert path.read_text(encoding="utf-8") == TEXT


def test_once_the_resolver_comes_up_the_second_write_succeeds_and_the_third_is_a_no_op(tmp_path, monkeypatch):
    path = tmp_path / "dnsmasq-rf.conf"
    zone = ZoneRuns(monkeypatch)
    monkeypatch.setattr(feeds, "APPLY_WAIT_S", 0)
    resolver_watch(monkeypatch, restarts=False)
    now = _clock(monkeypatch)
    with pytest.raises(RoutingError):
        feeds.write_dnsmasq_conf(TEXT, str(path))
    restarts = resolver_watch(monkeypatch)              # наблюдение поднялось
    now[0] += feeds.REWRITE_AGAIN_S                     # срок повторной записи того же текста вышел
    assert feeds.write_dnsmasq_conf(TEXT, str(path)) is True and restarts == [str(path)]
    assert feeds.write_dnsmasq_conf(TEXT, str(path)) is False, "применённые списки переписаны ещё раз"
    assert len(zone.argv()) == 2 and restarts == [str(path)]


@pytest.mark.parametrize("mark", [None, OTHER], ids=["no-mark", "other-mark"])
def test_the_same_file_not_applied_is_written_again(tmp_path, monkeypatch, mark):
    path = tmp_path / "dnsmasq-rf.conf"
    path.write_text(TEXT, encoding="utf-8")
    if mark is not None:
        _mark(mark)
    zone = ZoneRuns(monkeypatch)
    restarts = resolver_watch(monkeypatch)
    assert feeds.write_dnsmasq_conf(TEXT, str(path)) is True
    assert restarts == [str(path)] and [a[:2] for a in zone.argv()] == [("dnsmasq", "--test")]


def test_the_same_file_applied_is_left_alone(tmp_path, monkeypatch):
    path = tmp_path / "dnsmasq-rf.conf"
    path.write_text(TEXT, encoding="utf-8")
    _mark(TEXT)
    zone = ZoneRuns(monkeypatch)
    restarts = resolver_watch(monkeypatch)
    assert feeds.write_dnsmasq_conf(TEXT, str(path)) is False
    assert zone.runs == [] and restarts == []


def test_an_applied_mark_does_not_skip_a_different_file(tmp_path, monkeypatch):
    """Отметка совпала с текстом, файл гостя — другой: запись, как прежде."""
    path = tmp_path / "dnsmasq-rf.conf"
    path.write_text(OTHER, encoding="utf-8")
    _mark(TEXT)
    ZoneRuns(monkeypatch)
    restarts = resolver_watch(monkeypatch)
    assert feeds.write_dnsmasq_conf(TEXT, str(path)) is True
    assert path.read_text(encoding="utf-8") == TEXT and restarts == [str(path)]

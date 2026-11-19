"""Самопроверка обвязки стенда `gw.own`: подставной помощник ведёт два файла, отпечаток и итоги заданий по договору.

Цена ошибки: обвязка отдаёт «пропавший файл» непустым списком или отпечаток не меняется от правки — тесты сверки
проверяют подставку, а не модуль.
"""
from __future__ import annotations

from awgbot.core.job import api as job_api
from awgbot.core.lan import api as lan_api

from ._make import ABSENT_PRINT, EMPTY_PRINT, JOB_EDIT, Scene, own_set, print_of


def test_an_edit_job_reports_outcomes_and_moves_the_print():
    scene = Scene(vpn=("a.example.org",))
    lan = scene.host.of("lan", lan_api.Api)
    before = lan.domain_print()
    assert lan.domain_edit("add", ("b.example.org", "a.example.org")).job == JOB_EDIT
    assert scene.host.of("job", job_api.Api).wait(JOB_EDIT, 50).ran.end == "ok"
    got = lan.domain_result(JOB_EDIT)
    assert [(i.domain, i.outcome) for i in got.items] == [("b.example.org", "added"), ("a.example.org", "present")]
    assert before.digest == print_of(("a.example.org",), ()) and lan.domain_print().digest != before.digest


def test_missing_files_read_as_empty_lists_with_the_absent_print():
    scene = Scene(vpn=("a.example.org",))
    scene.files = False
    lan = scene.host.of("lan", lan_api.Api)
    got = lan.domain_print()
    assert got.digest == ABSENT_PRINT != EMPTY_PRINT and (got.vpn, got.ru) == (False, False)
    assert (lan.domain_list().vpn, lan.domain_list().ru) == ((), ())


def test_one_missing_file_is_told_by_its_flag_and_reads_as_an_empty_list():
    scene = Scene(vpn=("a.example.org",), ru=("b.example.org",))
    scene.absent = {"ru"}
    lan = scene.host.of("lan", lan_api.Api)
    got = lan.domain_print()
    assert (got.vpn, got.ru) == (True, False) and got.digest not in (ABSENT_PRINT, EMPTY_PRINT)
    assert (lan.domain_list().vpn, lan.domain_list().ru) == (("a.example.org",), ())


def test_the_canon_passes_the_dictionary():
    body = own_set({"a.example.org": "vpn"}, ver=2, upto=("run-a", 3))
    assert body["upto"] == ["run-a", 3] and body["items"] == [["a.example.org", "vpn"]]


def test_said_reads_own_events_of_both_paths():
    scene = Scene()
    scene.channel.send("own_ev", {"run": "run-a", "ev": [[1, "a.example.org", "vpn"]]})
    scene.channel.queue("own_ev", {"run": "run-a", "ev": [[2, "b.example.org", "del"]]})
    assert scene.events() == [("run-a", 1, "a.example.org", "vpn"), ("run-a", 2, "b.example.org", "del")]

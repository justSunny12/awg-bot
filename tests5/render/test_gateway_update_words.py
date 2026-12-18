"""Неудача обновления шлюза по команде сервера: слова причины в строке панели шлюза;
у каждого кода причины из перечня провода есть слова, шлюз называется шлюзом.

Цена ошибки: человек видит голый код причины или теряет сведения о неудаче обновления.
"""
from __future__ import annotations

import dataclasses
import re
from typing import get_args

import pytest

from awgbot.agent.wire.gwchan.reasons import UpdWhy
from awgbot.render.gateway import own
from awgbot.render.panel import gateway as panel

CODES = [c for c in get_args(UpdWhy) if c != "unknown"]
FAILED = own.UpdFailed(target="5.0.1", prev="5.0.0", state="rolled_back", why="silent")


def _reason(line: str) -> str:
    """Причина строки неудачи: между «…на vX: » и хвостом «. Подробности / Сервер / Повторов»."""
    head, _, rest = line.partition(": ")
    return rest.split(". Подробности", 1)[0].split(". Сервер AWG", 1)[0].split(". Повторов", 1)[0]


@pytest.mark.parametrize("code", CODES)
def test_every_update_failure_code_has_words(code):
    assert own.upd_reason(dataclasses.replace(FAILED, why=code, need="5.0.0", detail="x")), f"у кода {code} нет слов"


def test_the_completeness_guard_sees_the_whole_list_of_the_wire():
    assert set(CODES) | {"unknown"} == set(get_args(UpdWhy)) and len(CODES) >= 19


@pytest.mark.parametrize("code", CODES)
def test_the_panel_names_every_reason(code):
    f = dataclasses.replace(FAILED, why=code, need="5.0.0" if code in ("older", "barrier", "no_step") else "",
                            detail="disk full" if code in ("fetch", "install", "host") else "")
    seen = panel.upd_failed_line(f)
    assert code not in seen.split(": ", 1)[1].split(".")[0].split() or code in ("digest",), "код вместо слов"
    assert own.upd_reason(f) in seen
    assert _reason(seen) == own.upd_reason(f)


@pytest.mark.parametrize("variant,tries", [("fleet", 0), ("retry", 1), ("final", 3)])
def test_the_panel_names_what_the_server_will_do(variant, tries):
    f = dataclasses.replace(FAILED, cause=variant, tries=tries)
    line = panel.upd_failed_line(f)
    tail = {"fleet": "Подробности — в чате", "retry": "Сервер AWG повторит попытку через",
            "final": "Повторов больше не будет"}[variant]
    assert tail in line and "бота сервера AWG" in line


def test_a_stop_before_restart_says_the_gateway_stayed():
    seen = panel.upd_failed_line(dataclasses.replace(FAILED, state="failed", why="not_applied"))
    assert "шлюз остался на" in seen and "шлюз на прежней версии" in seen


def test_the_system_text_of_the_reason_is_escaped_in_the_panel():
    assert "&lt;b&gt;&amp;" in panel.upd_failed_line(dataclasses.replace(FAILED, why="install", detail="<b>&"))


def test_an_unknown_code_leaves_the_panel_without_a_reason():
    seen = panel.upd_failed_line(dataclasses.replace(FAILED, why="unknown"))
    assert "unknown" not in seen and own.upd_reason(dataclasses.replace(FAILED, why="unknown")) == ""


def test_the_generation_reason_names_both_numbers_alike_in_the_panel():
    f = dataclasses.replace(FAILED, state="refused", why="generation", release_generation=3, generation=2)
    said = own.upd_reason(f)
    assert said.index("3") < said.index("2"), said
    assert _reason(panel.upd_failed_line(f)) == said


@pytest.mark.parametrize("gens", [(0, 0), (3, 0), (0, 2)])
def test_without_both_generations_the_reason_has_no_numbers(gens):
    rel, own_gen = gens
    f = dataclasses.replace(FAILED, state="refused", why="generation", release_generation=rel, generation=own_gen)
    bare = dataclasses.replace(FAILED, state="refused", why="generation")
    assert own.upd_reason(f) == own.upd_reason(bare)
    assert "поколения 0" not in own.upd_reason(f) and "поколения 0" not in panel.upd_failed_line(f)
    assert not re.search(r"\d", own.upd_reason(f).replace("5.0.1", "")), own.upd_reason(f)


def test_busy_and_a_change_of_keys_have_different_words_and_keys_keep_the_old_line():
    busy = own.upd_reason(dataclasses.replace(FAILED, state="refused", why="busy"))
    keys = own.upd_reason(dataclasses.replace(FAILED, state="refused", why="rekey"))
    assert busy and keys and busy != keys
    assert keys == "занят: идёт смена ключей линка", "слова прежнего шлюза при смене ключей"


def test_update_words_name_the_gateway_not_the_agent():
    said = [panel.upd_failed_line(FAILED),
            panel.upd_failed_line(dataclasses.replace(FAILED, state="refused", why="busy")),
            panel.upd_failed_line(dataclasses.replace(FAILED, state="refused", why="rekey"))]
    assert all("гент" not in s for s in said), said
    assert all("Шлюз" in s or "шлюз" in s for s in said)


def test_busy_words_are_one_for_the_gateway_and_the_run():
    from awgbot.render import fleet
    from awgbot.render.words import HOST_REFUSED, OCCUPIED
    assert own.upd_reason(dataclasses.replace(FAILED, state="refused", why="busy")) == OCCUPIED
    assert fleet.why_words("gateway", "busy").endswith(OCCUPIED)
    assert fleet.why_words("server_apply_failed", "busy").endswith(OCCUPIED)
    host = fleet.why_words("server_apply_failed", "host")
    assert host.endswith(HOST_REFUSED) and "<code>" not in host, host

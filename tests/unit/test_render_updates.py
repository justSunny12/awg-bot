"""Шаблоны событий обновления сервера AWG (`render/updates`): прежняя функция текста
по прежнему пути отдаёт ровно то, что шаблон тройки рисует на образце полей каталога;
слова «установка прервалась» — те же, что шлёт обвязка обновления.

Цена ошибки: уведомление, переведённое на шаблон, расходится с тем, что администратор
получал раньше (список изменений, ссылка на выпуск, окно сторожа), — а вычитка видела
прежнее.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from awgbot.proto import events as ev
from awgbot.proto import events_load
from awgbot.render import events as rev
from awgbot.util import timeutil

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
LONG = "\n".join(f"- DUMMY {k} & <x>" for k in range(600))


def _sample(kind: str, variant: str = "") -> dict:
    return events_load.catalog()[kind].sample(variant)


def _marked(kind: str, variant: str = "", fields: dict | None = None) -> str:
    tpl = rev.find(kind, variant, "admin")
    assert tpl is not None, f"нет шаблона {kind}.{variant}"
    return tpl.marked(fields if fields is not None else _sample(kind, variant), timeutil.TZ)


@pytest.mark.parametrize("body", ["", "#requires_main_4.2.0", "DUMMY & <b>", LONG])
def test_available_and_applied_are_the_same_as_before(body):
    from awgbot.bot.texts import updates as tu
    from awgbot.common import config
    from awgbot.domain.notices import updates as nu
    f = dict(_sample(ev.evt_softwareUpdate_available), body=body, repo=config.UPDATES_REPO)
    # место выпуска зовёт прежнюю функцию с тегом («v» + версия), поле события — версия без буквы
    assert _marked(ev.evt_softwareUpdate_available, fields=f) == tu.update_available("v" + f["version"], body, f["installed"])
    f = dict(_sample(ev.evt_softwareUpdate_applied), body=body, repo=config.UPDATES_REPO)
    assert _marked(ev.evt_softwareUpdate_applied, fields=f) == nu.update_applied("v" + f["version"], body)


def test_a_cut_change_list_links_the_release_of_the_named_repository():
    f = dict(_sample(ev.evt_softwareUpdate_available), body=LONG)
    with_repo = _marked(ev.evt_softwareUpdate_available, fields=f)
    without = _marked(ev.evt_softwareUpdate_available, fields={k: v for k, v in f.items() if k != "repo"})
    assert f'github.com/{f["repo"]}/releases/tag/v{f["version"]}"' in with_repo and f["repo"] not in without
    assert len(with_repo) <= 4096


def test_not_applied_dropped_snapshot_and_rollback_are_the_same_as_before():
    from awgbot.domain.notices import fleet as nf
    from awgbot.domain.notices import updates as nu
    f = _sample(ev.evt_softwareUpdate_not_applied)
    assert _marked(ev.evt_softwareUpdate_not_applied) == nu.update_not_applied(f["version"], f["installed"])
    f = _sample(ev.evt_softwareUpdate_prev_data_dropped)
    assert _marked(ev.evt_softwareUpdate_prev_data_dropped) == nu.prev_data_dropped(f["version"])
    assert _marked(ev.evt_softwareUpdate_prev_data_dropped, fields={}) == nu.prev_data_dropped("")
    for minutes in (1, 3, 25):
        f = dict(_sample(ev.evt_softwareUpdate_rolled_back), window=minutes * 60)
        assert _marked(ev.evt_softwareUpdate_rolled_back, fields=f) == nf.server_rolled_back(
            f["version"], f["prev"], minutes)


def _shell_aborted() -> dict[str, str]:
    """Слова обвязки обновления: что вернулось (по веткам) и обрамление сообщения."""
    src = (ROOT / "install" / "lib" / "update.sh").read_text(encoding="utf-8")
    whats = re.findall(r"what='([^']+)'", src)
    call = re.search(r"tgsend\.send\((.+?)\)\n", src, re.S).group(1)
    # литералы вызова по порядку: начало, ключ окружения со словами «что вернулось», остальное
    lits = [s.replace("\\n", "\n") for s in re.findall(r"'([^']*)'", call)]
    assert lits[1] == "AWG_WHAT"
    return {variant: lits[0] + what + "".join(lits[2:])
            for variant, what in zip(("partial", "reverted", "reverted_with_data"), whats)}


def test_install_aborted_has_the_words_of_the_update_script():
    shell = _shell_aborted()
    assert len(shell) == 3
    for variant, want in shell.items():
        assert _marked(ev.evt_softwareUpdate_install_aborted, variant) == want

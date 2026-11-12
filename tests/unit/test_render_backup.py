"""Шаблоны событий резервных копий и восстановления (`render/backup`, `render/restore`):
прежняя функция текста по прежнему пути отдаёт ровно то, что шаблон тройки рисует на
образце полей каталога, — с адресами меток по прежнему правилу (имя бота сервера,
бот шлюза) и без них.

Цена ошибки: уведомление, переведённое на шаблон, расходится с тем, что человек
получал раньше (слова, ссылки, экранирование, даты), — а вычитка видела прежнее.
"""
from __future__ import annotations

import pytest

from awgbot.proto import events as ev
from awgbot.proto import events_load
from awgbot.render import events as rev
from awgbot.render import words
from awgbot.util import timeutil

pytestmark = pytest.mark.unit

BOT = "awg_test_bot"
GW_BOT = {"username": "gw_test_bot"}


def _sample(kind: str, variant: str = "") -> dict:
    return events_load.catalog()[kind].sample(variant)


def _marked(kind: str, variant: str = "", fields: dict | None = None) -> str:
    tpl = rev.find(kind, variant, "admin")
    assert tpl is not None, f"нет шаблона {kind}.{variant}"
    return tpl.marked(fields if fields is not None else _sample(kind, variant), timeutil.TZ)


def _ref(slot: dict, label: str = "", *, bot: str = BOT, live: bool = True) -> str:
    from awgbot.domain.notices import backup as nb
    return nb.gw_ref(slot["name"], label, slot=slot["id"] if live else 0, bot_username=bot)


@pytest.mark.parametrize("bot", ["", BOT])
def test_the_copy_caption_is_the_same_as_before(bot):
    from awgbot.domain.notices import backup as nb
    for kind, partial in ((ev.evt_backup_done, False), (ev.evt_backup_partial, True)):
        f = _sample(kind)
        refs = [_ref(g, f["labels"][i], bot=bot) for i, g in enumerate(f["gateways"])]
        offline = [(refs[0], f["offline_seen"][0], f["offline_keep"][0])]
        why = [{"kind": k, "ref": _ref(f["why_slots"][i], f["why_labels"][i], bot=bot)} for i, k in enumerate(f["why"])]
        created = timeutil.fmt_dt_ui(timeutil.parse_iso(f["at"]), year=True)
        old = nb.backup_caption(created, refs, offline, nb.event_tail(why), partial=partial)
        assert old == words.linked(_marked(kind), bot)
        assert (nb.PARTIAL_LINE in old) is partial


def test_a_copy_without_gateways_has_no_gateway_lines():
    from awgbot.domain.notices import backup as nb
    f = dict(_sample(ev.evt_backup_done), gateways=[], labels=[], offline=[], why=[], why_slots=[], why_labels=[])
    created = timeutil.fmt_dt_ui(timeutil.parse_iso(f["at"]), year=True)
    assert _marked(ev.evt_backup_done, fields=f) == nb.backup_caption(created, [], [])


def test_missed_and_refused_copy_are_the_same_as_before():
    from awgbot.domain.notices import backup as nb
    for has in (True, False):
        f = dict(_sample(ev.evt_backup_missed), has_gateways=has)
        assert _marked(ev.evt_backup_missed, fields=f) == nb.missed_backup_notice(has)
    f = dict(_sample(ev.evt_backup_refused), reason="a <b> & c")
    assert _marked(ev.evt_backup_refused, fields=f) == nb.backup_refused_notice("a <b> & c")


@pytest.mark.parametrize("bot", ["", BOT])
@pytest.mark.parametrize("removed", [False, True])
def test_gateways_back_after_a_restore_are_the_same_as_before(bot, removed):
    from awgbot.domain.notices import backup as nb
    f = dict(_sample(ev.evt_backup_gateway_back), removed=removed, label="дача")
    ref = _ref(f["slot"], "дача", bot=bot, live=not removed)
    assert words.linked(_marked(ev.evt_backup_gateway_back, fields=f), bot) == nb.gateway_back(ref)
    for variant, empty in (("empty_server", True), ("same_link", False)):
        for no_bot in (False, True):
            f = dict(_sample(ev.evt_backup_gateway_not_back, variant), removed=removed, label="дача")
            if variant == "same_link":
                f["no_bot"] = no_bot
            for gw_bot in (None, GW_BOT):
                got = words.linked(_marked(ev.evt_backup_gateway_not_back, variant, f), bot, {"gateway_bot": gw_bot})
                assert got == nb.gateway_not_back(ref, empty=empty, bot=gw_bot, no_bot=no_bot and not empty)


def test_gateway_settings_from_the_server_copy_are_the_same_as_before():
    from awgbot.domain.notices import gateway as ng
    f = _sample(ev.evt_backup_gateway_settings_returned)
    assert _marked(ev.evt_backup_gateway_settings_returned) == ng.keep_received(f["groups"], f["at"])
    no_at = dict(f, groups=[])
    del no_at["at"]
    assert _marked(ev.evt_backup_gateway_settings_returned, fields=no_at) == ng.keep_received([], "")
    f = dict(_sample(ev.evt_backup_gateway_settings_not_returned), reason='x "q" <y>')
    assert _marked(ev.evt_backup_gateway_settings_not_returned, fields=f) == ng.keep_failed('x "q" <y>')


@pytest.mark.parametrize("bot", ["", BOT])
@pytest.mark.parametrize("lost_n", [0, 1, 7])
def test_the_restore_report_is_the_same_as_before(bot, lost_n):
    from awgbot.bot.texts.settings import backup as tb
    f = dict(_sample(ev.evt_backup_restore_done))
    f["gateways"] = [{"id": 1, "name": "Шлюз"}, {"id": 2, "name": "Снятый"}, {"id": 3, "name": "Новый"}]
    f["labels"] = ["дача", "", ""]
    f["cases"] = ["restored", "removed", "added"]
    f["lost_devices"] = [f"DUMMY-{k}" for k in range(lost_n)]
    f["lost_profiles"] = [{"id": k + 10 if k % 2 else 0, "name": f"P&{k}"} for k in range(lost_n)]
    f["lost_addresses"] = [f"192.0.2.{k + 1}" for k in range(lost_n)]
    report = {"slots": [{"name": g["name"], "label": f["labels"][i], "slot": g["id"], "case": f["cases"][i]}
                        for i, g in enumerate(f["gateways"])],
              "lost": [{"device": f["lost_devices"][k], "client": f["lost_profiles"][k]["name"],
                        "client_id": f["lost_profiles"][k]["id"], "client_tg": 1000 + k,
                        "address": f["lost_addresses"][k]} for k in range(lost_n)]}
    for version in ("", "4.2.0"):
        g = dict(f, version=version) if version else {k: v for k, v in f.items() if k != "version"}
        old = tb.restore_done_report(f["at"], report, bot, version=version)
        assert words.linked(_marked(ev.evt_backup_restore_done, fields=g), bot) == old


def test_restore_refusals_are_the_same_as_before():
    from awgbot.bot.texts.settings import backup as tb
    from awgbot.domain.notices import fleet as nf
    f = dict(_sample(ev.evt_backup_restore_failed, "plain"), reason='a "b" <c>')
    assert _marked(ev.evt_backup_restore_failed, "plain", f) == tb.restore_failed('a "b" <c>')
    f = _sample(ev.evt_backup_restore_failed, "version_switch")
    assert _marked(ev.evt_backup_restore_failed, "version_switch") == nf.restore_version_failed(
        f["version"], f["reason"], f["prev"])

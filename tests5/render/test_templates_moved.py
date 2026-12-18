"""Шаблоны событий со словами прежнего выпуска: ход подключения шлюза, ход
обновления сервера AWG и шлюзов, копия через шлюз, новый интерфейс стал основным.

Цена ошибки: событие, которое агент выпускает, доходит до человека запасной строкой с именем события
вместо прежних слов; слово подменено (не та фраза хода, не тот итог); новый интерфейс обещает
перезапуск, который уже прошёл; у причины неудачи обновления нет слов — человек видит код.
"""
from __future__ import annotations

from datetime import timedelta, timezone
from typing import get_args

import pytest

from awgbot.agent.slots.model._base import JoinClose
from awgbot.agent.updates.model import FleetWhy
from awgbot.proto import events as ev
from awgbot.proto.events_load import catalog
from awgbot.render import events, fleet
from awgbot.render.gateway import join, why
from awgbot.render.gateway.server import RETRY_WORDS

TZ = timezone(timedelta(hours=3))
SLOT = {"id": 3, "name": "Дача"}
GW = '«<a data-ref="slot:3">Дача</a>»'
HEAD = "🛰 <b>Подключение шлюза «Дача»</b>\n\n"
HOSTS = [{"addr": "203.0.113.7", "host": "gw-one"}, {"addr": "198.51.100.9", "host": ""}]


def _shown(kind: str, variant: str, fields: dict) -> str:
    known = set(catalog()[kind].resolved(variant).fields)
    assert set(fields) <= known, sorted(set(fields) - known)
    tmpl = events.find(kind, variant, "admin")
    assert tmpl is not None, (kind, variant)
    return tmpl.marked(fields, TZ)


def _join(variant: str, **extra: object) -> str:
    return _shown(ev.evt_gateway_join_progress, variant,
                  {"slot": SLOT, "join": "0123456789abcdef", "state": "waiting", **extra})


# ── ход подключения шлюза ────────────────────────────────────────────────────

def test_the_join_message_follows_the_steps_of_pairing():
    assert _join("issued", left=3) == HEAD + (
        "В конце шлюз покажет код подтверждения — введи его здесь, нажав кнопку «✏️ Ввести код». Команда действует "
        "час и только для этого слота")
    assert _join("connected", hosts=HOSTS[:1]) == HEAD + (
        "🟢 Шлюз подключился с адреса <code>203.0.113.7</code> (hostname: gw-one) — введи код с экрана шлюза")
    assert _join("reconnected", hosts=HOSTS[:1]) == HEAD + (
        "🟢 Шлюз подключился заново с адреса <code>203.0.113.7</code> (hostname: gw-one) — код на экране шлюза "
        "сменился, введи новый")
    assert _join("two_hosts", hosts=HOSTS) == HEAD + (
        "⚠️ К слоту подключались с двух адресов: <code>203.0.113.7</code> (hostname: gw-one) и "
        "<code>198.51.100.9</code>. Если один из них не твой — отмени подключение и начни заново")
    assert _join("wrong_code", left=2) == HEAD + (
        "⚠️ Код не совпал — сверь с экраном шлюза и пришли ещё раз. Осталось попыток: 2")


def test_two_hosts_with_a_single_address_reads_as_a_plain_connection():
    assert _join("two_hosts", hosts=HOSTS[:1]) == _join("connected", hosts=HOSTS[:1])


def test_the_name_is_escaped_in_the_head():
    got = _shown(ev.evt_gateway_join_progress, "issued", {"slot": {"id": 3, "name": "A&\"B"}, "join": "x",
                                                         "state": "waiting"})
    assert got.startswith("🛰 <b>Подключение шлюза «A&amp;&quot;B»</b>")


@pytest.mark.parametrize("variant", ["accepted", "linked"])
def test_after_the_code_the_message_says_it_is_connecting(variant):
    assert _join(variant) == f"✅ Код верный — подключаю {GW}: постоянные ключи линка, аплинк, бот шлюза…"


def test_done_names_the_agent_release_when_the_event_carries_it():
    assert _join("done") == f"✅ Шлюз {GW} подключён"
    assert _join("done", version="5.0.0") == f"✅ Шлюз {GW} подключён: агент v5.0.0"


def test_closed_is_told_by_how_it_was_closed():
    assert _join("closed", close="cancel") == f"ℹ️ Подключение {GW} отменено — команда больше не действует"
    assert _join("closed", close="code") == (
        f"⛔ Код не совпал трижды — подключение {GW} закрыто, команда больше не действует. Если на экране шлюза был "
        "твой код, выпусти новую команду: «🛰 Шлюзы» → «🛰 Подключить шлюз»")
    assert _join("closed", close="expired") == (
        f"⚠️ Подключение {GW} не завершилось за час — команда больше не действует")
    assert _join("closed") == join.closed(GW)


def test_every_close_reason_has_its_words():
    assert set(get_args(JoinClose)) <= set(join._CLOSED)


# ── ход обновления сервера AWG и шлюзов ──────────────────────────────────────

def _fleet(variant: str, **extra: object) -> str:
    return _shown(ev.evt_softwareUpdate_fleet_progress, variant, {"run": "a1b2c3d4", "tag": "5.0.1", **extra})


def test_the_run_message_follows_steps_and_outcomes():
    assert _fleet("started", n=1, total=3) == "⏳ <b>Обновление до v5.0.1</b>\nШаг 1 из 3"
    assert _fleet("step", n=2, total=3, slot=SLOT) == (
        f"⏳ <b>Обновление до v5.0.1</b>\nШаг 2 из 3\n🟡 {GW} — обновляется")
    assert _fleet("rolling_back", n=2, total=3, slot=SLOT, reason="gw_no_answer") == (
        "⏳ <b>Обновление до v5.0.1 не удалось</b>\n"
        f"⚠️ {GW} — обновление не удалось: шлюз на связи, но не ответил за 30 минут\n"
        f"↩️ {GW} — возвращается")
    assert _fleet("done") == "✅ <b>Обновлено до v5.0.1</b>"
    assert _fleet("rolled_back", reason="server_silent", os="boom") == (
        "⚠️ <b>Обновление до v5.0.1 отменено</b>\n"
        "⚠️ Сервер AWG — обновление не удалось: обновлённый сервер AWG не вышел на связь\n<code>boom</code>")
    assert _fleet("rollback_failed", reason="server_not_back") == (
        "⚠️ <b>Откат не удался</b>: сервер AWG остался на v5.0.1 — прежняя версия сервера AWG не вернулась\n"
        "Пока не нажмёшь «🔁 Повторить», сервер AWG шлюзам команд не шлёт; журнал шлюза: "
        "<code>journalctl -u awg-bot -o short-iso</code>")


def test_a_gateway_failure_shows_its_code_and_a_failure_without_slot_names_the_gateway():
    assert _fleet("rolled_back", reason="gateway", code="disk") == (
        "⚠️ <b>Обновление до v5.0.1 отменено</b>\n⚠️ Шлюз — обновление не удалось: шлюз ответил неудачей "
        "(<code>disk</code>)")


def _catchup(variant: str, **extra: object) -> str:
    return _shown(ev.evt_gateway_catchup_failed, variant,
                  {"slot": SLOT, "version": "5.0.1", "tries": 1 if variant == "retry" else 4, **extra})


@pytest.mark.parametrize("variant", ["retry", "final"])
@pytest.mark.parametrize("code,key,n", [("older", "v5.0.2", 0), ("generation", "", 3), ("fetch", "", 0)])
def test_catchup_failure_names_the_gateway_code_by_its_words_and_the_system_text_apart(variant, code, key, n):
    said = _catchup(variant, reason="gateway", code=code, key=key, generation=n, os="DUMMY <disk>&")
    head, detail = said.split("\n")
    assert why.upd_why(code, key, n) in head, "слова кода шлюза — не из таблицы `why.UPD`"
    assert "gateway" not in head and code not in head, "код вместо слов"
    assert "DUMMY &lt;disk&gt;&amp;" in detail and "DUMMY" not in head, "текст системы — не отдельной строкой"


def test_catchup_retry_names_when_and_final_does_not():
    retry = _catchup("retry", reason="gateway", code="fetch")
    final = _catchup("final", reason="gateway", code="fetch")
    assert RETRY_WORDS[0] in retry and not any(w in final for w in RETRY_WORDS)


@pytest.mark.parametrize("variant", ["retry", "final"])
def test_catchup_failure_of_another_reason_takes_the_words_of_the_run(variant):
    assert fleet.WHY["gw_no_answer"] in _catchup(variant, reason="gw_no_answer")


@pytest.mark.parametrize("variant", ["retry", "final"])
def test_an_unknown_gateway_code_is_the_general_phrase_with_the_code(variant):
    got = _catchup(variant, reason="gateway", code="future_code")
    assert fleet.WHY["gateway"] in got and "<code>future_code</code>" in got


@pytest.mark.parametrize("variant", ["rolling_back", "rolled_back"])
@pytest.mark.parametrize("code,key", [("silent", ""), ("older", "5.0.2")])
def test_the_run_names_the_gateway_code_by_its_words(variant, code, key):
    got = _fleet(variant, reason="gateway", code=code, key=key)
    assert why.upd_why(code, key) in got
    assert code not in got and fleet.WHY["gateway"] not in got


def test_the_rollback_names_the_generation_and_not_the_step_number():
    got = _fleet("rolling_back", reason="gateway", code="generation", n=2, total=3, generation=3)
    assert why.upd_why("generation", "", 3) in got and why.upd_why("generation", "", 2) not in got
    bare = _fleet("rolling_back", reason="gateway", code="generation", n=2, total=3)
    assert why.upd_why("generation") in bare and why.upd_why("generation", "", 2) not in bare


def test_every_fleet_reason_has_words():
    assert set(get_args(FleetWhy)) == set(fleet.WHY)


# ── копия через шлюз; новый интерфейс стал основным ──────────────────────────

def test_a_relayed_copy_names_the_gateway():
    assert _shown(ev.evt_backup_copy_relayed, "", {"slot": SLOT, "fp": "0123456789ab"}) == (
        f"📥 Резервная копия получена от шлюза {GW}")


def test_the_promoted_interface_does_not_promise_a_restart_already_done():
    base = ("🚚 <b>Основным интерфейсом назначен <code>awg1</code></b>\n"
            "Новые устройства будут создаваться на нём. Прежний интерфейс будет остановлен и исключён из автозагрузки "
            "(конфиг будет сохранён с расширением <code>.conf.old</code>)")
    assert _shown(ev.evt_migration_promoted, "", {"interface": "awg1"}) == base
    named = _shown(ev.evt_migration_promoted, "", {"interface": "awg1", "former": "awg0"})
    assert "<code>awg0</code>" in named and "<code>awg0.conf.old</code>" in named, named
    assert _shown(ev.evt_migration_promoted, "", {"interface": "awg1", "dns": "192.0.2.53"}) == (
        base + "\n🔒 DNS пользователей — локальный резолвер <code>192.0.2.53</code>")

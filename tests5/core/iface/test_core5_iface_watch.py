"""`iface.conf_wait`: длинное чтение «жди правки конфига» — `ConfChange{rev, foreign, known}`.

`foreign` — конфиг мог измениться не операцией службы хоста; `known` — служба хоста знает свои
записи с отметки `seen` (она выдала её в этой жизни процесса). Своя запись и пересборка —
`foreign=False`; правка мимо службы хоста при известной отметке — `foreign` и `known`;
`seen=None` и отметка до перезапуска — `foreign` без `known`.

Цена ошибки: своя запись, принятая за ручную правку, — администратор получает «конфиг правили
руками» после каждого нового устройства; ручная правка, не замеченная, — стёртый руками пир
устройства не возвращается и пользователь без VPN; отметка до перезапуска, принятая за
известную, — сверка после перезапуска службы хоста не проходит ни разу.
"""
from __future__ import annotations

import time

import pytest

from awgbot.core.iface import life
from awgbot.core.iface.model import WATCH_MAX

from tests5.core.iface import _make as mk
from tests5.kit.core import outcome

CONF = f"{mk.AWG_DIR}/awg0.conf"


def _server(core_system):
    return mk.server(core_system, peers=[(mk.key(1), mk.PSK, "192.0.2.2/32")])


def _quiet_scaled(core_scaled):
    """Тишина после правки мимо службы хоста (`QUIET_S`) — под множителем сроков: путь запускает программы со
    сроком чтения `life.READ_S`. Саму длину тишины держит `test_the_quiet_after_a_foreign_edit_is_two_seconds`, а
    срок ожидания без правки — свой тест без множителя: он меряет секунду."""
    core_scaled(life.READ_S)


def _first(agent):
    got = agent.call("iface.conf_wait", iface="awg0", seen=None, seconds=1)
    assert (got.foreign, got.known) == (True, False), f"«ещё не видел» — сверка один раз без правки: {got}"
    return got.rev


def test_first_look_answers_at_once_with_foreign_but_not_known(core_system, core_as):
    _server(core_system)
    started = time.monotonic()
    _first(core_as("agent"))
    assert time.monotonic() - started < WATCH_MAX - 2, "seen=None ждёт правки, а должен ответить сразу"


def test_an_own_write_is_known_and_not_foreign(core_system, core_as):
    _server(core_system)
    agent = core_as("agent")
    rev = _first(agent)
    agent.call("iface.peer_put", iface="awg0", peer=mk.peer(2, "192.0.2.3/32"))
    got = agent.call("iface.conf_wait", iface="awg0", seen=rev, seconds=WATCH_MAX)
    assert got.rev != rev and (got.foreign, got.known) == (False, True), got


def test_a_hand_edit_is_foreign_and_known(core_system, core_as, core_scaled):
    _quiet_scaled(core_scaled)
    _server(core_system)
    agent = core_as("agent")
    rev = _first(agent)
    core_system.file(CONF, mk.conf(core_system) + "\n# правка человека\n", 0o600)
    got = agent.call("iface.conf_wait", iface="awg0", seen=rev, seconds=WATCH_MAX)
    assert got.rev != rev and (got.foreign, got.known) == (True, True), got


def test_a_hand_edit_of_one_key_value_is_seen_too(core_system, core_as, core_scaled):
    _quiet_scaled(core_scaled)
    _server(core_system)
    agent = core_as("agent")
    rev = _first(agent)
    core_system.file(CONF, mk.conf(core_system).replace(mk.PSK, mk.priv(0x23)), 0o600)
    got = agent.call("iface.conf_wait", iface="awg0", seen=rev, seconds=WATCH_MAX)
    assert got.rev != rev and got.foreign, "отметка не по файлу целиком: правка ключа не видна"


def test_without_an_edit_the_wait_ends_by_its_term_with_the_same_mark(core_system, core_as):
    """Единственный тест, ждущий срок целиком: `seconds` — не меньше секунды по договору."""
    _server(core_system)
    agent = core_as("agent")
    rev = _first(agent)
    started = time.monotonic()
    got = agent.call("iface.conf_wait", iface="awg0", seen=rev, seconds=1)
    assert time.monotonic() - started >= 0.9, "срок ожидания не выдержан"
    assert got.rev == rev and (got.foreign, got.known) == (False, True), got


def test_an_edit_during_the_wait_wakes_it_before_the_term(core_system, core_as, core_scaled, monkeypatch):
    """Ожидание будит событие каталога (и страховочная сверка), а не конец срока. Правка — после того,
    как длинное чтение дошло до ожидания: раньше она пришла бы сравнением на входе, а не побудкой."""
    import threading
    _quiet_scaled(core_scaled)
    _server(core_system)
    agent = core_as("agent")
    rev = _first(agent)
    waiting = mk.waiting(monkeypatch)
    box = {}

    def wait():
        try:
            box["got"] = agent.call("iface.conf_wait", iface="awg0", seen=rev, seconds=WATCH_MAX)
        except BaseException as e:                        # причина — в сообщение падения, а не молча мимо потока
            box["error"] = repr(e)
        box["at"] = time.monotonic()
    t = threading.Thread(target=wait)
    t.start()
    assert waiting.wait(WATCH_MAX), box.get("error") or "ожидание не началось"
    edited_at = time.monotonic()
    core_system.file(CONF, mk.conf(core_system) + "\n# правка во время ожидания\n", 0o600)
    t.join(WATCH_MAX + 30)
    assert "got" in box, f"ожидание не ответило: {box.get('error') or 'поток жив дольше срока'}"
    got = box["got"]
    assert got.rev != rev and (got.foreign, got.known) == (True, True), got
    assert box["at"] - edited_at < WATCH_MAX - 1, "правка не разбудила ожидание — ответ пришёл по сроку"


def test_a_file_erased_by_hand_with_a_model_is_a_foreign_edit(core_system, core_as, core_scaled):
    _quiet_scaled(core_scaled)
    _server(core_system)
    agent = core_as("agent")
    agent.call("iface.addrs", iface="awg0")              # модель заводит первая операция агента, не старт
    rev = _first(agent)
    core_system.remove(CONF)
    got = agent.call("iface.conf_wait", iface="awg0", seen=rev, seconds=WATCH_MAX)
    assert got.rev != rev and got.foreign, got


def test_an_interface_with_neither_config_nor_model_is_invalid_unknown(core_system, core_as):
    mk.Kernel(core_system)
    err = core_as("agent").refused("iface.conf_wait", iface="awg0", seen=None, seconds=1)
    outcome.assert_refusal(err, "invalid", "unknown")


def test_a_config_gone_without_a_model_after_an_issued_mark_is_an_edit_and_the_wait_goes_on(core_system, core_as, core_scaled):
    """Модели нет, файл пропал, а отметку служба хоста выдала: это замена файла (удалением и записью)
    или снос — правка, а не «интерфейса нет». Ответ «файла нет»; ожидание с ним ждёт появления файла."""
    _quiet_scaled(core_scaled)
    _server(core_system)
    agent = core_as("agent")
    rev = _first(agent)
    text = mk.conf(core_system)
    core_system.remove(CONF)
    gone = agent.call("iface.conf_wait", iface="awg0", seen=rev, seconds=WATCH_MAX)
    assert gone.rev != rev and (gone.foreign, gone.known) == (True, True), gone
    still = agent.call("iface.conf_wait", iface="awg0", seen=gone.rev, seconds=1)
    assert still.rev == gone.rev and (still.foreign, still.known) == (False, True), still
    core_system.file(CONF, text + "\n# заменён\n", 0o600)
    back = agent.call("iface.conf_wait", iface="awg0", seen=gone.rev, seconds=WATCH_MAX)
    assert back.rev not in (rev, gone.rev) and (back.foreign, back.known) == (True, True), back


@pytest.mark.parametrize("seen", [None, "ab" * 32, "absent"], ids=["none", "never-issued", "absent-never-issued"])
def test_without_config_model_or_an_issued_mark_the_interface_is_invalid_unknown(core_system, core_as, seen):
    """Выданная отметка знает интерфейс только своей отметкой: без неё служба хоста не знает о нём ничего."""
    _server(core_system)
    agent = core_as("agent")
    _first(agent)                                        # выдана другая отметка
    core_system.remove(CONF)
    err = agent.refused("iface.conf_wait", iface="awg0", seen=seen, seconds=1)
    outcome.assert_refusal(err, "invalid", "unknown")


def test_a_mark_issued_before_a_service_restart_does_not_make_a_gone_config_known(core_system, core_env):
    _server(core_system)
    first, agent = mk.start(core_env)
    try:
        rev = _first(agent)
    finally:
        first.close()
    core_system.remove(CONF)
    second, agent2 = mk.start(core_env)
    try:
        err = agent2.refused("iface.conf_wait", iface="awg0", seen=rev, seconds=1)
        outcome.assert_refusal(err, "invalid", "unknown")
    finally:
        second.close()


def test_a_rebuild_before_restart_is_an_own_write(core_system, core_as, core_scaled):
    """Пересборка — своя запись: перезапуск интерфейса поверх ручной правки не даёт второго
    «правили руками»."""
    _quiet_scaled(core_scaled)
    _server(core_system)
    agent = core_as("agent")
    rev = _first(agent)
    core_system.file(CONF, mk.conf(core_system) + "\n# правка\n", 0o600)
    got = agent.call("iface.conf_wait", iface="awg0", seen=rev, seconds=WATCH_MAX)
    agent.call("iface.restart", iface="awg0")
    again = agent.call("iface.conf_wait", iface="awg0", seen=got.rev, seconds=WATCH_MAX)
    assert again.rev != got.rev and (again.foreign, again.known) == (False, True), again


def test_a_mark_from_before_a_service_restart_is_foreign_but_not_known(core_system, core_env):
    _server(core_system)
    first, agent = mk.start(core_env)
    try:
        rev = _first(agent)
    finally:
        first.close()
    second, agent2 = mk.start(core_env)
    try:
        got = agent2.call("iface.conf_wait", iface="awg0", seen=rev, seconds=1)
        assert (got.foreign, got.known) == (True, False), f"своих записей до перезапуска служба хоста не знает: {got}"
    finally:
        second.close()


class _NoInotify:
    """libc, в которой наблюдение ядром не ставится (лимит наблюдателей исчерпан)."""

    def inotify_init1(self, flags):
        return -1

    def inotify_add_watch(self, fd, path, mask):
        return -1


def test_a_watch_without_inotify_is_reported_once_per_directory_not_per_wait(core_system, core_as, monkeypatch,
                                                                              caplog):
    """Длинное чтение агент зовёт циклом: строка «без inotify» на каждое ожидание — сотни строк в
    час об одном и том же. Одна строка на каталог за жизнь процесса, ожидание — сверкой отметок."""
    import logging

    from awgbot.core.os import watch
    monkeypatch.setattr(watch, "_libc", lambda: _NoInotify())
    _server(core_system)
    agent = core_as("agent")
    with caplog.at_level(logging.WARNING, logger="awgbot.core"):
        rev = _first(agent)
        for _ in range(3):
            got = agent.call("iface.conf_wait", iface="awg0", seen=rev, seconds=1)
            assert got.rev == rev, got
    lines = [r for r in caplog.records if "без inotify" in r.getMessage()]
    assert len(lines) == 1, [r.getMessage() for r in lines]


def test_the_quiet_after_a_foreign_edit_is_two_seconds():
    """Правка конфига руками или скриптом идёт не одной записью (два `sed -i` подряд): ожидание
    выжидает две секунды тишины после последней записи — как прежде, — и агент сверяет итог
    один раз, а не промежуточный файл и затем вторую правку."""
    from awgbot.core.iface.model import QUIET_S
    assert QUIET_S == 2

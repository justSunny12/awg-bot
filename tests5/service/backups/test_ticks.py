"""Такты копий: расписание (`backups.monthly`, `catchup`, `event`, `restore_wait`, `sweep`), месячная копия и
пропуск без фразы, копия по изменению (сверка отпечатков), доставка и её закрытие, уборка отложенного.

Цена ошибки: месячная копия снимается каждый такт или не снимается вовсе; «копий нет без фразы» приходит
каждый час; после смены адреса сервера или ключей пары свежей копии нет — восстановление возвращает старый
адрес; копия снимается посреди подключения шлюза с промежуточными ключами; на свежей установке первая же сверка
снимает «копию по изменению»; отметку «нужна копия» снимает сама копия, а не её доставка — копия, не дошедшая
до чата, считается сделанной; отложенная копия с ключами лежит на диске сутками.
"""
from __future__ import annotations

from datetime import timedelta

import pytest

from awgbot.agent.kernel.sched import Every, Monthly, OnStart
from awgbot.agent.slots.model import Bot, Join
from tests5.kit import T0

from ._make import PHRASE, RELEASE, at, link, slot


def asked_retry(b, job: str) -> int | None:
    """Через сколько секунд такт попросил себя ещё раз: `Timer.after` либо момент, который он вернул."""
    pending = [r for r in b.st.sched.requests if r[0] == "after" and r[1] == job]
    if pending:
        return pending[-1][2]
    got = b.st.sched.asked.get(job)
    if got is None:
        return None
    from datetime import datetime
    return int((datetime.fromisoformat(got) - b.st.clock.now()).total_seconds())


def done(b) -> list:
    return b.events.of("evt_backup_done")


# ── расписание ───────────────────────────────────────────────────────────────

def test_the_five_ticks_are_declared(b):
    assert set(b.st.sched.jobs) == {"backups.monthly", "backups.catchup", "backups.event", "backups.restore_wait",
                                    "backups.sweep"}


def test_the_monthly_copy_follows_the_day_and_hour_settings(make):
    b = make(settings={"app.scheduler.backup_day": 3, "app.scheduler.backup_hour": 4})
    job = b.st.sched.jobs["backups.monthly"]
    assert b.st.sched.when("backups.monthly") == Monthly(3, 4)
    assert {d.key for d in job.rethink} == {"app.scheduler.backup_day", "app.scheduler.backup_hour"}, \
        "правка дня или часа не пересчитывает расписание"
    assert job.late == "run", "опоздавшая месячная копия пропускается"
    assert job.jitter == 1800
    b.st.conf.change("app.scheduler.backup_day", 9)
    assert "backups.monthly" in b.st.sched.rethought


@pytest.mark.parametrize("name, when, jitter", [("backups.catchup", OnStart(), 60), ("backups.event", Every(300), 120),
                                                ("backups.restore_wait", Every(60), 15),
                                                ("backups.sweep", Every(600), 60)])
def test_the_other_ticks_keep_their_periods_and_shifts(b, name, when, jitter):
    job = b.st.sched.jobs[name]
    got = b.st.sched.when(name)
    assert type(got) is type(when), f"{name}: расписание не {type(when).__name__}"
    if isinstance(when, Every):
        assert got == when, f"{name}: период не {when.seconds} с"
    assert job.jitter == jitter, f"{name}: сдвиг не {jitter} с"


def test_the_catchup_runs_even_late(b):
    assert b.st.sched.jobs["backups.catchup"].late == "run"


def test_the_event_tick_is_woken_by_slots_peers_and_configs(b):
    assert set(b.st.sched.jobs["backups.event"].wake) == {"slots", "peers", "configs"}
    for owner in ("slots", "peers", "configs"):
        b.st.commit_of(owner)
        assert "backups.event" in b.st.sched.woken(), f"коммит {owner} не будит сверку отпечатков"
        b.st.sched.run_woken()


def test_the_wait_for_gateways_is_woken_by_counters_of_slots(b):
    job = b.st.sched.jobs["backups.restore_wait"]
    assert job.wake == ("slots",) and job.wake_counters is True


# ── месячная копия ───────────────────────────────────────────────────────────

def month_due(b) -> None:
    """Месяц копий записан прошлым месяцем: первый запуск месячной только запоминает месяц, такт следующего
    месяца — уже копия."""
    b.st.tick("backups.monthly")
    b.st.clock.shift(days=31)


def test_the_first_monthly_run_only_records_the_month(b):
    """Свежая установка: первый такт месячной копии ничего не снимает и ни о чём не говорит."""
    b.phrase(PHRASE)
    b.st.tick("backups.monthly")
    assert done(b) == [] and b.events.kinds() == [], "первый запуск месячной копии снял копию или сказал о ней"
    assert b.api.state().last_month == "2026-01", "первый запуск не запомнил месяц"
    b.st.clock.shift(days=31)
    b.st.tick("backups.monthly")
    assert len(done(b)) == 1, "после первого запуска месячная копия так и не снимается"


def test_without_a_phrase_the_month_is_missed_and_told_once(b):
    month_due(b)
    b.st.tick("backups.monthly")
    missed = b.events.of("evt_backup_missed")
    assert len(missed) == 1 and missed[0].fields == {"month": "2026-02", "has_gateways": False}
    b.ack("backups.missed_told", "evt_backup_missed", dict(missed[0].fields))
    b.st.clock.shift(hours=1)
    b.st.tick("backups.monthly")
    assert len(b.events.of("evt_backup_missed")) == 1, "пропуск месяца сказан второй раз"
    assert done(b) == [], "без фразы снята копия"


def test_the_next_month_is_missed_again(b):
    month_due(b)
    b.st.tick("backups.monthly")
    b.ack("backups.missed_told", "evt_backup_missed", dict(b.events.of("evt_backup_missed")[0].fields))
    b.st.clock.shift(days=31)
    b.st.tick("backups.monthly")
    assert [e.fields["month"] for e in b.events.of("evt_backup_missed")] == ["2026-02", "2026-03"]


def test_the_monthly_copy_is_made_and_told_with_its_files(b):
    b.phrase(PHRASE)
    month_due(b)
    b.st.tick("backups.monthly")
    ev = done(b)
    assert len(ev) == 1, "месячная копия не сказана событием"
    f = ev[0].fields
    assert f["at"] == at(b.st.clock.now()) and f["mailed"] is False and f["why"] == []
    assert f["names"] and all(b.copy_bytes(n) for n in f["names"]), "событие называет файлы, которых нет"


def test_a_delivered_monthly_copy_closes_its_month(b):
    b.phrase(PHRASE)
    month_due(b)
    b.st.tick("backups.monthly")
    b.api.delivered(done(b)[0].fields["at"])
    assert b.api.state().last_month == "2026-02", "доставка не закрыла месяц"
    b.st.clock.shift(hours=2)
    b.st.tick("backups.monthly")
    assert len(done(b)) == 1, "закрытый месяц снят второй раз"


def test_the_ack_of_the_event_closes_the_month_as_delivered_does(b):
    b.phrase(PHRASE)
    month_due(b)
    b.st.tick("backups.monthly")
    b.ack("backups.delivered", "evt_backup_done", dict(done(b)[0].fields))
    assert b.api.state().last_month == "2026-02"


def test_a_refused_delivery_also_closes_the_month(b):
    """Чат отверг файл насовсем — повтор того же файла впустую."""
    b.phrase(PHRASE)
    month_due(b)
    b.st.tick("backups.monthly")
    b.ack("backups.refused", "evt_backup_done", dict(done(b)[0].fields))
    assert b.api.state().last_month == "2026-02"


def test_a_refused_monthly_copy_closes_the_month_and_not_the_mark(b):
    """Отказ чата закрывает месяц месячной копии, но не отметку «нужна копия»: изменение в чат не попало —
    копию по нему снимет такт отметки."""
    _primed(b)
    month_due(b)
    b.w.server_host = "vpn2.example.org"
    b.st.tick("backups.event")
    marked = b.api.state().event_at
    assert marked is not None, "смена адреса сервера не отмечена (тест не про то)"
    b.st.tick("backups.monthly")
    b.ack("backups.refused", "evt_backup_done", dict(done(b)[-1].fields))
    assert b.api.state().last_month == "2026-02", "отвергнутая месячная копия повторится каждый час"
    assert b.api.state().event_at == marked, "отказ чата месячной копии снял отметку изменения"


def test_a_delivered_monthly_copy_covers_an_earlier_mark(b):
    """Доставленная месячная копия покрывает отметку, поставленную не позже её снятия."""
    _primed(b)
    month_due(b)
    b.w.server_host = "vpn2.example.org"
    b.st.tick("backups.event")
    b.st.tick("backups.monthly")
    b.api.delivered(done(b)[-1].fields["at"])
    assert b.api.state().event_at is None, "доставленная месячная копия не покрыла отметку"


def test_an_undelivered_monthly_copy_is_retried_in_an_hour(b):
    b.phrase(PHRASE)
    month_due(b)
    b.st.tick("backups.monthly")
    assert asked_retry(b, "backups.monthly") == 3600, "недоставленная месячная копия не повторяется через час"
    assert b.api.state().last_month == "2026-01", "месяц закрыт без доставки"


def test_without_the_telegram_adapter_the_chat_copy_waits_without_retry(b):
    """Сервер без Telegram — законное состояние: копия снята и ждёт доставки по сроку события."""
    b.phrase(PHRASE)
    b.w.adapter_on = False
    month_due(b)
    b.st.tick("backups.monthly")
    assert len(done(b)) == 1, "без адаптера месячная копия не снята"
    assert asked_retry(b, "backups.monthly") is None, "без адаптера копия повторяется каждый час"


def test_a_mailed_monthly_copy_needs_no_delivery_and_no_chat(make):
    """Ушла письмом — доставлена: месяц закрыт, в чат о копии не идёт ничего (как в выпуске 4.2.0)."""
    b = make(settings={"app.scheduler.backup_channel": "email"})
    b.w.mailbox()
    b.phrase(PHRASE)
    month_due(b)
    b.st.tick("backups.monthly")
    assert len(b.w.mail.calls_of("send")) == 1, "месячная копия не ушла письмом"
    assert done(b) == [] and b.events.of("evt_backup_partial") == [], "ушедшая письмом копия сказана в чат"
    assert b.api.state().last_month == "2026-02", "ушедшая письмом копия ждёт доставки в чат"
    assert asked_retry(b, "backups.monthly") is None, "ушедшая письмом копия повторяется"


def test_a_failed_letter_of_the_monthly_copy_goes_to_the_chat(make):
    b = make(settings={"app.scheduler.backup_channel": "email"})
    b.w.mailbox()
    b.w.mail_ok = False
    b.phrase(PHRASE)
    month_due(b)
    b.st.tick("backups.monthly")
    ev = done(b)
    assert len(ev) == 1 and ev[0].fields["mailed"] is False, "не ушедшая письмом копия не ждёт чата"
    assert b.api.state().last_month == "2026-01"


def _join() -> Join:
    return Join(slot=1, id="0123456789abcdef", kind="new", state="connected", name="Gw1", row=False,
                version=RELEASE, kit=False, expires_at=at(T0 + timedelta(hours=1)), hosts=[], left=3, no_bot=False)


def test_during_a_gateway_join_the_monthly_copy_waits_minutes(b):
    """Подключение шлюза — на диске промежуточные ключи: копия ждёт 300 с ± 40 %."""
    b.phrase(PHRASE)
    month_due(b)
    b.w.joins = [_join()]
    b.st.tick("backups.monthly")
    assert done(b) == [] and b.events.kinds() == [], "копия снята или отказ сказан посреди подключения шлюза"
    retry = asked_retry(b, "backups.monthly")
    assert retry is not None and 180 <= retry <= 420, f"повтор после подключения — через {retry} с"
    assert b.api.state().busy is not None and b.api.state().busy.kind == "join"


def test_during_a_pair_invitation_the_monthly_copy_waits(b):
    b.phrase(PHRASE)
    month_due(b)
    b.w.invite_live = True
    b.st.tick("backups.monthly")
    assert done(b) == [] and b.events.kinds() == [], "копия снята или отказ сказан при живом приглашении пары"
    retry = asked_retry(b, "backups.monthly")
    assert retry is not None and 180 <= retry <= 420, f"повтор после приглашения — через {retry} с"


def test_during_a_rekey_the_monthly_copy_waits(b):
    """Смена ключей линка — на диске промежуточные ключи, шлюз может быть уже на новых: копия ждёт молча."""
    b.phrase(PHRASE)
    month_due(b)
    b.w.slots = [slot(1)]
    b.w.links[1] = link(1, stage="going", busy=True)
    b.st.tick("backups.monthly")
    assert done(b) == [] and b.events.kinds() == [], "копия снята посреди смены ключей"
    busy = b.api.state().busy
    assert busy is not None and (busy.kind, busy.slot) == ("rekey", 1)


def test_a_monthly_copy_without_its_database_is_told_as_partial(b, monkeypatch):
    """Снимок базы не снялся — копия частичная и сказана своим событием, не «копия снята»."""
    b.phrase(PHRASE)
    month_due(b)

    def refuse(path):
        raise OSError(28, "DUMMY: no space left on device")
    monkeypatch.setattr(b.st.kernel, "copy_to", refuse)
    b.st.tick("backups.monthly")
    partial = b.events.of("evt_backup_partial")
    assert len(partial) == 1 and done(b) == [], "копия без базы сказана как полная"
    assert partial[0].fields["names"] and all(b.copy_bytes(n) for n in partial[0].fields["names"])
    b.ack("backups.delivered", "evt_backup_partial", dict(partial[0].fields))
    assert b.api.state().last_month == "2026-02", "доставка частичной месячной копии не закрыла месяц"


def test_an_unread_config_on_the_tick_is_told_as_a_host_refusal(b):
    b.phrase(PHRASE)
    month_due(b)
    b.w.host.reset("files.export").refuse("files.export", "failed", why="read", path="/etc/x.conf",
                                          detail="EACCES")
    b.st.tick("backups.monthly")
    ref = b.events.of("evt_backup_refused")
    assert len(ref) == 1 and ref[0].fields["reason"] == "host", "отказ выгрузки такта не сказан кодом host"
    assert ref[0].fields.get("os"), "отказ не несёт текста системы о файле"
    assert done(b) == []


def test_the_catchup_before_the_planned_moment_does_nothing(make):
    b = make(settings={"app.scheduler.backup_day": 28})
    b.phrase(PHRASE)
    b.st.tick("backups.catchup")
    assert done(b) == [] and b.events.of("evt_backup_missed") == [], "догон снял копию до назначенного момента"


def test_disabled_copies_are_not_made_by_the_tick(make):
    b = make(settings={"app.scheduler.backup_enabled": False})
    b.phrase(PHRASE)
    b.st.tick("backups.monthly")
    assert done(b) == [], "выключенные копии сняты по расписанию"


# ── копия по изменению ───────────────────────────────────────────────────────

def test_the_first_comparison_only_records_and_needs_no_copy(b):
    """«Не знаю, что в последней копии» — не «изменилось»: на свежей установке отметки нет."""
    b.phrase(PHRASE)
    b.st.tick("backups.event")
    assert b.api.state().event_at is None, "первая сверка поставила «нужна копия»"
    b.st.clock.shift(minutes=11)
    b.st.tick("backups.event")
    assert done(b) == []


def _primed(b) -> None:
    """Полная копия снята: модуль знает, что в последней копии, — дальше изменение против неё."""
    b.phrase(PHRASE)
    b.api.make()
    b.st.tick("backups.event")


def test_without_a_copy_a_change_needs_no_copy(b):
    """Пока полной копии не было, «что в последней копии» не известно: изменение отметки не ставит."""
    b.phrase(PHRASE)
    b.st.tick("backups.event")
    b.w.server_host = "vpn2.example.org"
    b.st.clock.shift(minutes=1)
    b.st.tick("backups.event")
    assert b.api.state().event_at is None, "изменение до первой копии поставило «нужна копия»"


def test_a_new_server_address_needs_a_copy_after_ten_quiet_minutes(b):
    _primed(b)
    b.w.server_host = "vpn2.example.org"
    b.st.clock.shift(minutes=1)
    b.st.tick("backups.event")
    marked = b.api.state().event_at
    assert marked == at(b.st.clock.now()), "смена адреса сервера не отмечена"
    b.st.clock.shift(minutes=9)
    b.st.tick("backups.event")
    assert done(b) == [], "копия по изменению снята раньше десяти минут"
    b.st.clock.shift(minutes=1, seconds=1)
    b.st.tick("backups.event")
    ev = done(b)
    assert len(ev) == 1 and ev[0].fields["why"] == ["host"], "копия по смене адреса сервера не снята"


def test_new_keys_of_the_pair_need_a_copy(b):
    _primed(b)
    b.w.pair_print = "DUMMYPAIRPRINT"
    b.st.clock.shift(minutes=1)
    b.st.tick("backups.event")
    assert b.api.state().event_at is not None, "смена ключей пары не отмечена"
    b.st.clock.shift(minutes=11)
    b.st.tick("backups.event")
    assert [e.fields["why"] for e in done(b)] == [["reserve"]]


def _why_after(b) -> list[list[str]]:
    b.st.clock.shift(minutes=1)
    b.st.tick("backups.event")
    assert b.api.state().event_at is not None, "изменение не отмечено"
    b.st.clock.shift(minutes=11)
    b.st.tick("backups.event")
    return [list(e.fields["why"]) for e in done(b)]


def test_new_keys_of_a_link_need_a_copy(b):
    """Отпечаток нынешней пары ключей линка сменился — прежняя копия линк не поднимет."""
    b.w.slots = [slot(1)]
    b.w.links[1] = link(1, keys="DUMMYPRINT1")
    _primed(b)
    b.w.links[1] = link(1, keys="DUMMYPRINT2")
    assert _why_after(b) == [["rekey"]]


def test_an_unread_link_is_not_new_keys(b):
    """Линк не прочитан (отпечатка нет) — не «сменился»; прочитан снова с прежней парой — тоже."""
    b.w.slots = [slot(1)]
    b.w.links[1] = link(1, keys="DUMMYPRINT1")
    _primed(b)
    b.w.links[1] = link(1)
    b.st.clock.shift(minutes=1)
    b.st.tick("backups.event")
    b.w.links[1] = link(1, keys="DUMMYPRINT1")
    b.st.clock.shift(minutes=1)
    b.st.tick("backups.event")
    assert b.api.state().event_at is None, "непрочитанный линк отмечен сменой ключей"


def test_a_new_token_of_the_same_bot_needs_a_copy(b):
    """Токен сверяется отпечатком, а не именем бота: новый токен того же бота — тоже изменение."""
    b.w.slots = [slot(1)]
    b.w.bots[1] = Bot(slot=1, token=True, off=False, identity=None, token_print="DUMMYTOKENPRINT1")
    _primed(b)
    b.w.bots[1] = Bot(slot=1, token=True, off=False, identity=None, token_print="DUMMYTOKENPRINT2")
    assert _why_after(b) == [["token"]]


def test_a_removed_token_needs_a_copy(b):
    b.w.slots = [slot(1)]
    b.w.bots[1] = Bot(slot=1, token=True, off=False, identity=None, token_print="DUMMYTOKENPRINT1")
    _primed(b)
    b.w.bots[1] = Bot(slot=1, token=False, off=True, identity=None)
    assert _why_after(b) == [["token"]]


def test_a_replaced_device_is_one_change_though_the_keys_are_new_too(b):
    b.w.slots = [slot(1)]
    b.w.links[1] = link(1, keys="DUMMYPRINT1")
    _primed(b)
    b.w.slots[0] = slot(1, device=555)
    b.w.links[1] = link(1, keys="DUMMYPRINT2")
    assert _why_after(b) == [["replace"]]


def test_only_the_delivery_closes_the_mark(b):
    _primed(b)
    b.w.server_host = "vpn2.example.org"
    b.st.tick("backups.event")
    b.st.clock.shift(minutes=11)
    b.st.tick("backups.event")
    assert b.api.state().event_at is not None, "отметку сняла сама копия, не доставка"
    b.api.delivered(done(b)[0].fields["at"])
    assert b.api.state().event_at is None, "доставка не сняла отметку «нужна копия»"


def test_a_change_after_the_copy_survives_its_delivery(b):
    _primed(b)
    b.w.server_host = "vpn2.example.org"
    b.st.tick("backups.event")
    b.st.clock.shift(minutes=11)
    b.st.tick("backups.event")
    made_at = done(b)[0].fields["at"]
    b.st.clock.shift(minutes=1)
    b.w.server_host = "vpn3.example.org"
    b.st.tick("backups.event")
    b.api.delivered(made_at)
    assert b.api.state().event_at is not None, "доставка прежней копии сняла отметку изменения после неё"


def test_no_change_no_copy(b):
    _primed(b)
    for _ in range(3):
        b.st.clock.shift(minutes=11)
        b.st.tick("backups.event")
    assert done(b) == [] and b.api.state().event_at is None, "копия по изменению без изменения"


def test_a_ripe_mark_waits_for_a_join_to_end(b):
    _primed(b)
    b.w.server_host = "vpn2.example.org"
    b.st.tick("backups.event")
    b.w.joins = [_join()]
    b.st.clock.shift(minutes=11)
    b.st.tick("backups.event")
    assert done(b) == [], "копия по изменению снята посреди подключения"
    b.w.joins = []
    b.st.clock.shift(minutes=5)
    b.st.tick("backups.event")
    assert len(done(b)) == 1, "после подключения созревшая отметка не сняла копию"


# ── уборка ───────────────────────────────────────────────────────────────────

def test_the_sweep_removes_a_deferred_copy_older_than_an_hour(b):
    b.phrase(PHRASE)
    made = b.api.make()
    with_copy = b.files()
    fp = b.api.inspect(b.blob(b.copy_bytes(made.names[0])), "a").fp
    assert len(b.files()) > len(with_copy), "отложенная копия не на диске (тест не про то)"
    b.st.clock.shift(minutes=30)
    b.st.tick("backups.sweep")
    assert b.api.restore_ready(fp).file is True, "уборка взяла отложенную копию моложе часа"
    b.st.clock.shift(minutes=31)
    b.st.tick("backups.sweep")
    assert b.files() == with_copy, "уборка не убрала отложенную копию старше часа"
    assert b.copy_bytes(made.names[0]), "уборка взяла снятую копию"

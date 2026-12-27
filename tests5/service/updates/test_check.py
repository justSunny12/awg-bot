"""Проверка выпусков на GitHub: такты, цель кнопки, «доступна» один раз на версию, адрес архива.

Цена ошибки: администратор получает «вышел выпуск» на каждом такте или не получает вовсе; кнопка ведёт на черновик,
предрелиз, выпуск другой линии или выпуск старше установленного (понижение); обязательная ступень пропущена и
установщик отвергает прыжок; запрос к GitHub висит минуту (умолчание библиотеки) и такт стоит; проверка по
расписанию идёт строго в одну минуту и выглядит маячком; GitHub не ответил — прежняя цель стёрта, и кнопка
«⬆️ Обновить» пропала; команда для голой карточки шлюза собрана по чужому адресу архива.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.sched import Daily, Every, Monthly, OnStart, Weekly
from awgbot.agent.updates import _cache as cache
from awgbot.agent.updates import store as st
from awgbot.agent.updates.github import meta as release_meta
from awgbot.agent.updates.store import Store
from awgbot.common import version
from awgbot.proto.errors import ApiError

from ._make import ASSET, LINE, META as META_ASSET, NEWER, NEWEST, OLDER, OTHER_LINE, REPO, VERSION, bare


def _own(u, *versions: str, **kw) -> None:
    """Список выпусков: свой установленный и `versions` своей линии."""
    u.p.gh.add(VERSION)
    for v in versions:
        u.p.gh.add(v, **kw)


# ── цель и «доступна» ────────────────────────────────────────────────────────

def test_a_found_release_is_told_once_per_version(u):
    _own(u, NEWER)
    u.st.tick("updates.check")
    u.st.tick("updates.check")
    told = u.st.events.of("evt_softwareUpdate_available")
    assert [(e.fields["version"], e.fields["installed"]) for e in told] == [(NEWER, VERSION)], \
        "о выпуске сказано не один раз (или не сказано)"
    assert bare(u.api.state().available) == NEWER


def test_a_newer_version_is_told_again_once(u):
    _own(u, NEWER)
    u.st.tick("updates.check")
    u.p.gh.add(NEWEST)
    u.st.tick("updates.check")
    assert [e.fields["version"] for e in u.st.events.of("evt_softwareUpdate_available")] == [NEWER, NEWEST]


def test_a_huge_release_body_is_cut_as_in_the_cache(u):
    """Тело выпуска чужого репозитория бывает длиннее записи очереди событий: в событии — не длиннее кэша."""
    _own(u, NEWER, body="x" * 70_000)
    u.st.tick("updates.check")
    [told] = u.st.events.of("evt_softwareUpdate_available")
    assert told.fields["body"] == "x" * cache.BODY_MAX


def test_muted_updates_are_not_told_but_checked(u):
    _own(u, NEWER)
    u.api.mute(True)
    u.st.tick("updates.check")
    assert u.st.events.of("evt_softwareUpdate_available") == [], "заглушённое — сказано"
    assert u.p.gh.asked, "проверка по расписанию при заглушённых уведомлениях не пошла"
    assert u.api.state().muted is True and bare(u.api.plan().tag) == NEWER


def test_drafts_and_prereleases_are_never_targets(u):
    _own(u)
    u.p.gh.add(NEWER, draft=True)
    u.p.gh.add(NEWEST, prerelease=True)
    got = u.api.check()
    assert got.target is None and not got.failed, "черновик или предрелиз стал целью кнопки"
    assert u.st.events.of("evt_softwareUpdate_available") == []


def test_a_release_of_another_line_is_not_a_target(u):
    _own(u)
    u.p.gh.add(OTHER_LINE, line=OTHER_LINE)
    got = u.api.check()
    assert got.target is None, "выпуск другой линии стал целью кнопки"
    assert u.api.gate("v" + OTHER_LINE).why == "line"


def test_an_older_release_is_not_picked_and_the_gate_says_older(u):
    _own(u)
    u.p.gh.add(OLDER)
    assert u.api.check().target is None, "выпуск старше установленного стал целью кнопки"
    g = u.api.gate("v" + OLDER)
    assert (g.why, bare(g.need)) == ("older", VERSION)


def test_the_same_version_is_not_a_downgrade(u):
    _own(u)
    g = u.api.gate("v" + VERSION)
    assert g is None or g.why != "older", "та же версия названа понижением"


def test_a_required_step_is_not_jumped_over(u):
    """Выпуск ставится только с минимума: от установленного — ступенью через обязательный промежуточный."""
    _own(u)
    u.p.gh.add(NEWER, requires=VERSION)
    u.p.gh.add(NEWEST, requires=NEWER)
    u.api.check()
    assert bare(u.api.pick().tag) == NEWER, "обязательная ступень пропущена"
    g = u.api.gate("v" + NEWEST)
    assert (g.why, bare(g.need)) == ("requires", NEWER)


def test_the_gateway_takes_the_same_minimum(make):
    """Адресата у выпуска нет: шлюз встаёт на тот же минимум ступенью, что и сервер."""
    gw = make(role="gateway")
    _own(gw)
    gw.p.gh.add(NEWER, requires=VERSION)
    gw.p.gh.add(NEWEST, requires=NEWER)
    gw.api.check()
    assert bare(gw.api.pick().tag) == NEWER, "обязательная ступень шлюза пропущена"
    g = gw.api.gate("v" + NEWEST)
    assert (g.why, bare(g.need)) == ("requires", NEWER)


@pytest.mark.parametrize("role", ["server", "gateway"])
@pytest.mark.parametrize("gen, why", [(3, None), (2, None), (1, "generation")])
def test_a_release_carries_a_generation_not_below_the_installed_one(make, monkeypatch, role, gen, why):
    """Выше своего поколения — можно и шлюзу: модуль обслуживает и прежние интерфейсы; ниже — нельзя никому."""
    u = make(role=role)
    monkeypatch.setattr(version, "supply", lambda path: version.Supply(generation=2, protocol_id=""))
    _own(u)
    u.p.gh.add(NEWER, gen=gen)
    u.api.check()
    g = u.api.gate("v" + NEWER)
    assert (None if g is None else (g.why, g.need)) == (None if why is None else (why, "2"))


def _former_shape(meta: dict) -> dict:
    """Описание выпуска прежнего вида: минимум у адресатов, верхнего поля нет."""
    old = {k: v for k, v in meta.items() if k != "requires"}
    return {**old, "roles": {"main": {"requires": meta["requires"]}, "gw": {"requires": meta["requires"]}}}


def test_a_saved_list_of_the_former_shape_is_read_as_unread(u):
    """Сохранённое читается тем же разбором, что скачанное: описание прежнего вида в списке — выпуск не
    прочитан (барьер с кодом причины), а не цель, у которой минимум не прочесть."""
    _own(u, NEWER)
    u.api.check()
    store = Store(u.st.kernel)
    saved = store.get_dict(st.RELEASES)
    for r in saved["releases"]:
        r["meta"] = _former_shape(r["meta"])
    store.put_dict(st.RELEASES, saved)
    assert u.api.pick() is None, "выпуск из списка прежнего вида взят целью"
    assert [(bare(s.tag), s.why, s.detail) for s in u.api.state().skipped] == [(NEWER, "meta_bad", "no_requires")]


def test_a_cached_description_of_the_former_shape_is_fetched_again(u):
    """Кэш описаний по тегу и digest: попадание прежнего вида — не попадание, ассет качается заново, и выпуск
    рассматривается по свежему разбору."""
    _own(u, NEWER)
    u.api.check()
    store = Store(u.st.kernel)
    store.put_dict(st.META, {t: {**v, "meta": _former_shape(v["meta"])} for t, v in store.get_dict(st.META).items()})
    asked = len(u.p.gh.asked)
    assert bare(u.api.check().target.tag) == NEWER
    assert any(a.url.endswith("/" + META_ASSET) for a in u.p.gh.asked[asked:]), "описание не скачано заново"
    assert all(v["meta"].get("requires") for v in store.get_dict(st.META).values()), "кэш остался прежнего вида"


@pytest.mark.parametrize("meta, why, detail", [(False, "no_meta", ""), (b"{broken", "meta_bad", "not_json"),
                                               (b"[]", "meta_bad", "not_object")])
def test_a_release_without_readable_description_is_skipped(u, meta, why, detail):
    _own(u)
    u.p.gh.add(NEWER, meta=meta)
    assert u.api.check().target is None
    assert [(bare(s.tag), s.why, s.detail) for s in u.api.state().skipped] == [(NEWER, why, detail)]


def test_a_cached_reason_that_is_not_a_code_does_not_reach_the_contract():
    """Список, сохранённый до кодов причин, несёт фразу: в ответ она не идёт, код — идёт."""
    assert cache._bad("метаданные выпуска: не JSON") == ""
    assert cache._bad(None) == ""
    assert cache._bad("no_line") == "no_line"


def test_the_release_tool_keeps_its_own_text_without_a_code():
    """Инструмент выпуска бросает то же исключение своим текстом: кода у него нет, текст — его."""
    e = release_meta.MetaError("x")
    assert (str(e), e.why) == ("x", "")
    with pytest.raises(release_meta.MetaError) as got:
        release_meta.check({"schema": release_meta.SCHEMA}, "v5.0.1")
    assert got.value.why == "no_version" and str(got.value)


def test_a_release_without_a_line_is_broken_metadata(u):
    """Выпуск 5.x без `compat_floor` не рассматривается — как битые метаданные."""
    _own(u)
    u.p.gh.add(NEWER, line=None)
    assert u.api.check().target is None
    assert [(bare(s.tag), s.why, s.detail) for s in u.api.state().skipped] == [(NEWER, "meta_bad", "no_line")]


def test_a_release_with_a_description_of_the_former_form_is_broken_metadata(u):
    """Описание формы 1 (выпуски до 5.0.0) не разбирается: выпуск новее установленного не рассматривается."""
    _own(u)
    u.p.gh.add(NEWER, schema=1)
    assert u.api.check().target is None
    assert [(bare(s.tag), s.why, s.detail) for s in u.api.state().skipped] == [(NEWER, "meta_bad", "schema")]


def test_a_failed_check_keeps_the_previous_target(u):
    _own(u, NEWER)
    first = u.api.check()
    u.p.gh.down = True
    again = u.api.check()
    assert again.failed is True, "отказ GitHub не назван в ответе"
    assert u.api.plan().tag == first.target.tag, "GitHub не ответил — прежняя цель стёрта"


def test_a_failed_check_is_not_a_refusal(u):
    u.p.gh.down = True
    assert u.api.check().failed is True


def test_every_request_to_github_has_a_deadline_of_at_most_ten_seconds(u):
    _own(u, NEWER)
    u.api.check()
    assert u.p.gh.asked, "проверка не пошла в сеть"
    assert all(a.timeout is not None and 0 < a.timeout <= 10 for a in u.p.gh.asked), \
        f"запрос без срока или дольше 10 с: {[a.timeout for a in u.p.gh.asked]}"


def test_the_list_is_asked_of_the_configured_repository(make):
    u = make(settings={"updates.repo": "example/fork"})
    u.p.gh.repo = "example/fork"
    _own(u, NEWER)
    u.api.check()
    assert all("/repos/example/fork/" in a.url or "/example/fork/" in a.url for a in u.p.gh.asked)


def test_reads_after_the_check_go_without_network(u):
    _own(u, NEWER)
    u.api.check()
    n = len(u.p.gh.asked)
    u.api.state(), u.api.releases(), u.api.pick(), u.api.plan()
    assert len(u.p.gh.asked) == n, "чтение без сети ходило на GitHub"


def test_releases_are_none_before_the_first_check_and_ascending_after(u):
    assert u.api.releases() is None
    _own(u, NEWEST, NEWER)
    u.api.check()
    tags = [bare(r.tag) for r in u.api.releases()]
    assert tags == sorted(tags, key=lambda t: tuple(int(x) for x in t.split("."))), "список не по возрастанию"


def test_the_check_moment_is_kept(u):
    assert u.api.state().checked is None
    _own(u, NEWER)
    u.api.check()
    assert u.api.state().checked is not None


# ── такты ────────────────────────────────────────────────────────────────────

def test_the_scheduled_check_is_a_network_tick_with_a_jitter_of_half_an_hour(u):
    job = u.st.sched.jobs["updates.check"]
    assert job.network and job.jitter == 1800, "проверка по расписанию без сдвига — маячок"
    assert {d.key for d in job.rethink} == {"updates.poll_schedule", "updates.poll_hour", "updates.poll_minute"}


@pytest.mark.parametrize("schedule, want", [("day", Daily(7, 30)), ("week", Weekly(0, 7, 30)),
                                            ("month", Monthly(1, 7, 30))])
def test_the_check_schedule_follows_the_settings(make, schedule, want):
    u = make(settings={"updates.poll_schedule": schedule, "updates.poll_hour": 7, "updates.poll_minute": 30})
    assert u.st.sched.when("updates.check") == want


@pytest.mark.parametrize("word", ["never", "hourly"])
def test_a_word_outside_the_schedule_list_is_refused_and_mutes_nothing(u, word):
    """Расписания «никогда» нет: «never» — неизвестное слово, как любое другое."""
    check = u.st.built.setting_checks["updates.poll_schedule"]
    assert check("week") == "week"
    with pytest.raises(ApiError) as e:
        check(word)
    assert (e.value.name, e.value.data.get("why")) == ("failed", "format"), e.value.data
    assert u.api.state().muted is False, "слово расписания заглушило уведомления о выпусках"


def test_the_start_check_goes_once_after_start_with_its_jitter(u):
    job = u.st.sched.jobs["updates.check_start"]
    assert isinstance(job.when, OnStart) or isinstance(u.st.sched.when("updates.check_start"), OnStart)
    assert job.network and job.jitter == 30


def test_the_start_check_does_not_go_soon_after_a_check(u):
    _own(u, NEWER)
    u.api.check()
    n = len(u.p.gh.asked)
    u.st.clock.shift(hours=1)
    u.st.tick("updates.check_start")
    assert len(u.p.gh.asked) == n, "стартовая проверка пошла раньше интервала расписания"


def test_the_start_check_goes_after_the_interval(u):
    _own(u, NEWER)
    u.api.check()
    n = len(u.p.gh.asked)
    u.st.clock.shift(days=1, minutes=1)
    u.st.tick("updates.check_start")
    assert len(u.p.gh.asked) > n


def test_a_muted_install_makes_no_start_check(u):
    _own(u, NEWER)
    u.api.mute(True)
    u.st.tick("updates.check_start")
    assert u.p.gh.asked == [], "стартовая проверка при заглушённых уведомлениях"


def test_the_fleet_tick_is_woken_by_slots_and_runs_on_the_server_only(u, make):
    job = u.st.sched.jobs["updates.fleet"]
    assert job.wake == ("slots",) and job.jitter == 10 and job.acts == "host"
    assert job.at_start is True, "первый такт набора ждёт периода: ход и откат стоят до 40 с после старта"
    assert u.st.sched.when("updates.fleet") == Every(30)
    gw = make(role="gateway")
    assert "updates.fleet" not in gw.st.sched.jobs, "такт набора в сборке шлюза"


def test_the_checks_by_schedule_and_at_start_run_on_the_server_only(u, make):
    """Обновление шлюза ведёт сервер, свежий список шлюз берёт в момент его команды: плановая проверка и
    «доступна» на шлюзе ничего не кормят."""
    assert {"updates.check", "updates.check_start"} <= set(u.st.sched.jobs)
    gw = make(role="gateway")
    assert not {"updates.check", "updates.check_start"} & set(gw.st.sched.jobs), "проверка выпусков в сборке шлюза"


def test_the_prev_sweep_is_daily_at_five_fifteen_with_jitter(u):
    job = u.st.sched.jobs["updates.prev_sweep"]
    assert u.st.sched.when("updates.prev_sweep") == Daily(5, 15) and job.jitter == 1800


# ── адрес архива ─────────────────────────────────────────────────────────────

def test_the_asset_url_is_built_from_the_settings_without_network(u):
    want = f"https://github.com/{REPO}/releases/download/v{NEWER}/{ASSET}"
    assert u.api.asset_url("v" + NEWER) == want
    assert u.api.asset_url(NEWER) == want, "«X.Y.Z» и «vX.Y.Z» — разные адреса"
    assert u.p.gh.asked == []


def test_the_asset_url_has_four_digit_hotfix_tags(u):
    assert u.api.asset_url(NEWER + ".1").endswith(f"/v{NEWER}.1/{ASSET}")


def test_the_asset_url_follows_the_repository_and_asset_name(make):
    u = make(settings={"updates.repo": "example/fork", "updates.asset_name": "pack.tgz"})
    assert u.api.asset_url(LINE) == f"https://github.com/example/fork/releases/download/v{LINE}/pack.tgz"


@pytest.mark.parametrize("tag", ["", "latest", "v5", "5.0.0-rc1", "v5.0.0/../x"])
def test_a_tag_not_by_form_is_invalid(u, tag):
    with pytest.raises(ApiError) as e:
        u.api.asset_url(tag)
    assert e.value.name == "invalid"

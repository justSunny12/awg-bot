"""Вебхук гостя после рестарта юнита (runtime/main/guest.py: такт локального канала
`ctl_tick` в run_guest).

Отметка `tg_take` лежит на диске зоны и переживает рестарт гостя; по ней одной гость
ставил вебхук — и отнимал Telegram у основы, которая его уже забрала. Теперь такт ставит
вебхук только по слову бота резерва (`tg{go}` — `ctl.tg_go`), а при отметке «вебхук не
здесь» в хранилище гостя — только по явному (`tg{go, foreign}`).

Вебхук, который прошлый запуск гостя уже ставил (отметка `hook_set` в хранилище), перед
новой постановкой сверяется с Telegram: не здесь (пуст или чужой) — основа забрала бота,
пока гость лежал, а бот резерва мог об этом не знать (линка с основой нет); гость не ставит,
говорит боту резерва и ждёт явного слова. Узнать не удалось — не ставит, спросит снова.

Окружение — заглушки всего, что собирает run_guest (как в test_guest_sigterm), слушатель
вебхука подставной; решение — настоящий `guest_tg_may_take` поверх отметки в хранилище
(пути зоны — временные, conftest).

Цена ошибки: гость после рестарта ставит вебхук поверх основы — два бота на одном
токене, решения пишут обе стороны; слово, не доходящее до такта, — пользователи на
резерве без бота.
"""
from __future__ import annotations

import asyncio
import signal
import types

import pytest

from awgbot.domain.services.reserve.guest import ReserveGuestMixin
from awgbot.infra import rsvzone
from awgbot.runtime import main as main_pkg

from tests.unit import test_guest_sigterm as base
from tests.unit.test_guest_sigterm import world

pytestmark = pytest.mark.unit


class _Services(base._Services):
    """Заглушка сервисов гостя с настоящим решением о вебхуке и отметкой в хранилище."""
    guest_hook_foreign_load = ReserveGuestMixin.guest_hook_foreign_load
    guest_hook_foreign = ReserveGuestMixin.guest_hook_foreign
    guest_tg_may_take = ReserveGuestMixin.guest_tg_may_take
    guest_hook_set_mark = ReserveGuestMixin.guest_hook_set_mark
    guest_hook_was_set = ReserveGuestMixin.guest_hook_was_set
    _guest_hook_mark_write = ReserveGuestMixin._guest_hook_mark_write

    def guest_webhook_foreign(self):
        self.__dict__["_guest_hook_foreign"] = True
        self._guest_hook_mark_write()

    def guest_hook_watch_fast(self):
        return False

    def guest_can_take_tg(self, fenced_ok=False):
        return True

    def guest_webhook_ours(self):
        had = bool(self.__dict__.pop("_guest_hook_foreign", None))
        if had:
            rsvzone.HOOK_FOREIGN_FILE.unlink(missing_ok=True)
        return had

    def guest_state(self):
        return {}


HOOK = "https://203.0.113.9:8443/DUMMY"


class _Wh:
    conf = types.SimpleNamespace(url=HOOK)
    url_at: str | None = ""                              # что Telegram ответит на getWebhookInfo

    def __init__(self, *a, **k):
        self.set_calls = 0
        self.asked = 0

    async def url_now(self, bot):
        self.asked += 1
        return type(self).url_at

    def refresh_pool(self):
        return 0

    async def start(self, dp, bot):
        pass

    async def stop(self):
        pass

    async def set_webhook(self, bot, dp):
        self.set_calls += 1
        return True


__all__ = ["world"]


@pytest.fixture()
def gw(world, monkeypatch):
    w = world
    w.tick = None
    w.wh = None

    def mk_services(db):
        w.services = _Services(db)
        return w.services
    monkeypatch.setattr(main_pkg, "Services", mk_services)
    from awgbot.runtime import scheduler, webhook

    def mk_sched(services, bot, db, on_ctl_tick=None):
        w.tick = on_ctl_tick
        return base._Scheduler()

    def mk_wh(conf, pool):
        w.wh = _Wh()
        return w.wh
    monkeypatch.setattr(scheduler, "setup_guest_scheduler", mk_sched)
    monkeypatch.setattr(webhook, "load_conf", lambda: object())
    monkeypatch.setattr(webhook, "load_pool", lambda: [])
    monkeypatch.setattr(webhook, "WebhookServer", mk_wh)
    orig = base._Ctl.__init__

    def ctl_init(self, services):
        orig(self, services)
        self.tg_go = False
        self.tg_foreign_ack = False
    monkeypatch.setattr(base._Ctl, "__init__", ctl_init)
    rsvzone.TG_TAKE_FILE.parent.mkdir(parents=True, exist_ok=True)
    rsvzone.TG_TAKE_FILE.write_text("1")                     # отметка прошлого запуска на диске
    return w


async def _run(w):
    task = await base._started(w)
    assert w.tick is not None and w.wh is not None
    return task


async def _end(w, task):
    w.handlers[signal.SIGTERM]()
    await asyncio.wait_for(task, 5)


async def test_the_disk_mark_alone_does_not_set_the_webhook_after_a_restart(gw):
    task = await _run(gw)
    try:
        await gw.tick()
        assert gw.wh.set_calls == 0, "вебхук по одной отметке tg_take — поверх основы"
        gw.ctl.tg_go = True
        await gw.tick()
        assert gw.wh.set_calls == 1, "слово бота резерва не дало вебхук"
    finally:
        await _end(gw, task)


async def test_the_foreign_mark_of_the_last_run_needs_the_explicit_word(gw):
    rsvzone.write_private(rsvzone.HOOK_FOREIGN_FILE, "2026-11-01T10:00:00+05:00")
    task = await _run(gw)
    try:
        assert gw.services.guest_hook_foreign(), "отметка прошлого запуска не подхвачена на старте"
        gw.ctl.tg_go = True
        await gw.tick()
        assert gw.wh.set_calls == 0, "при отметке «вебхук не здесь» — по обычному слову"
        gw.ctl.tg_foreign_ack = True
        await gw.tick()
        assert gw.wh.set_calls == 1
    finally:
        await _end(gw, task)


# ── вебхук прошлого запуска ─────────────────────────────────────────────────

@pytest.fixture()
def hook(monkeypatch):
    """Ответ Telegram на getWebhookInfo: `hook(url)`; None — узнать не удалось."""
    def put(url):
        monkeypatch.setattr(_Wh, "url_at", url)
    return put


async def _first_run_sets(gw) -> None:
    task = await _run(gw)
    try:
        gw.ctl.tg_go = True
        await gw.tick()
        assert gw.wh.set_calls == 1 and gw.wh.asked == 0, "первая постановка спросила Telegram или не встала"
        assert rsvzone.HOOK_SET_FILE.exists(), "отметка «вебхук ставил» не записана"
    finally:
        await _end(gw, task)


async def test_the_webhook_still_here_is_set_again_after_a_restart(gw, hook):
    await _first_run_sets(gw)
    hook(HOOK)
    task = await _run(gw)
    try:
        gw.ctl.tg_go = True
        await gw.tick()
        assert (gw.wh.asked, gw.wh.set_calls) == (1, 1), "вебхук на месте, а гость его не поставил снова"
        assert not gw.services.guest_hook_foreign()
    finally:
        await _end(gw, task)


@pytest.mark.parametrize("url", ["", "https://198.51.100.7:8443/DUMMY"])
async def test_the_webhook_taken_away_while_the_guest_was_down_is_not_set_again(gw, hook, url):
    await _first_run_sets(gw)
    hook(url)
    task = await _run(gw)
    try:
        gw.ctl.tg_go = True
        await gw.tick()
        assert gw.wh.set_calls == 0, "гость поставил вебхук поверх основы, забравшей бота"
        assert gw.services.guest_hook_foreign() and rsvzone.HOOK_FOREIGN_FILE.exists()
        assert "webhook" in gw.ctl.sent, "боту резерва не сказано, что вебхук не здесь"
        await gw.tick()
        assert (gw.wh.asked, gw.wh.set_calls) == (1, 0), "по обычному слову — снова вопрос или постановка"
        gw.ctl.tg_foreign_ack = True                         # бот резерва знает и отдаёт бота сюда
        await gw.tick()
        assert (gw.wh.asked, gw.wh.set_calls) == (1, 1)
    finally:
        await _end(gw, task)


async def test_an_unknown_place_of_the_webhook_waits_for_the_next_tick(gw, hook):
    await _first_run_sets(gw)
    hook(None)
    task = await _run(gw)
    try:
        gw.ctl.tg_go = True
        await gw.tick()
        assert (gw.wh.asked, gw.wh.set_calls) == (1, 0), "Telegram не ответил, а вебхук поставлен"
        assert not gw.services.guest_hook_foreign(), "молчание Telegram принято за «вебхук не здесь»"
        hook(HOOK)
        await gw.tick()
        assert (gw.wh.asked, gw.wh.set_calls) == (2, 1)
    finally:
        await _end(gw, task)


async def test_the_explicit_word_sets_the_webhook_without_asking(gw, hook):
    await _first_run_sets(gw)
    hook("")
    task = await _run(gw)
    try:
        gw.ctl.tg_go = gw.ctl.tg_foreign_ack = True
        await gw.tick()
        assert (gw.wh.asked, gw.wh.set_calls) == (0, 1), "явное слово бота резерва перепроверено у Telegram"
    finally:
        await _end(gw, task)


async def test_a_webhook_set_by_the_explicit_word_lifts_the_mark_and_tells_the_reserve(gw):
    """Поставлен по явному слову при отметке «вебхук не здесь»: отметка снята (с ней и ограждение решений),
    боту резерва — «снова мой»: иначе гость с вебхуком так и не писал бы решений."""
    rsvzone.write_private(rsvzone.HOOK_FOREIGN_FILE, "2026-11-01T10:00:00+05:00")
    task = await _run(gw)
    try:
        gw.ctl.tg_go = gw.ctl.tg_foreign_ack = True
        await gw.tick()
        assert gw.wh.set_calls == 1 and not gw.services.guest_hook_foreign(), "отметка пережила постановку по явному слову"
        assert not rsvzone.HOOK_FOREIGN_FILE.exists()
        assert gw.ctl.sent.count("webhook") == 1 and "tg_taken" in gw.ctl.sent
    finally:
        await _end(gw, task)

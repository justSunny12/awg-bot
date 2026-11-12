"""_sources.py — источники общих списков: учёт исходов обращений, доклады о смене
состояния, обновление и сводка."""
from __future__ import annotations

import hashlib
import time
from typing import TYPE_CHECKING, Any

from awgbot.agent.kernel.transit import Notification
from awgbot.agent.routing import domains as domain_routing
from awgbot.agent.routing._texts import _TXT_RT_SRC_DOWN, _TXT_RT_SRC_GONE, _TXT_RT_SRC_OK, _TXT_RT_SRC_STALE, _e
from awgbot.agent.routing.live import log
from awgbot.proto import events as ev

if TYPE_CHECKING:
    from awgbot.agent.routing.ops import Routing

# ── источники списков: замечать, когда источник перестал отдавать ────────
# Кэш переживает недоступность источника намеренно — устаревшие списки лучше
# пустых. Но у этого есть оборотная сторона: источник может замолчать
# навсегда (переехал, переименовали файл, репозиторий забросили), а кэш
# останется прежним и никто не узнает. routing_lists_ready смотрит на
# непустоту, а не на свежесть, поэтому такой отказ не виден вообще ничем.
_RT_SRC_N = "rt_src_n:"          # последнее НЕнулевое число записей
_RT_SRC_BAD = "rt_src_bad2:"     # подтверждённая беда: "" | "down" | "gone" | "empty"
_RT_SRC_ERR = "rt_src_err:"      # текст ошибки — половина диагноза
_RT_SRC_FAILS = "rt_src_fails:"  # неудач подряд, для добора попыток
_RT_SRC_SAID = "rt_src_said:"    # о какой беде уже доложили

# Тревога не по первой неудаче: сеть моргает, а GitHub отдаёт 429 на минуты.
# Доклад по одному промаху приучил бы не читать эти сообщения ровно к тому
# разу, когда источник умер по-настоящему.
_RT_SRC_TRIES = 4                # первая попытка и три добора
_RT_SRC_RETRY_SECS = 300         # пауза между ними


def _routing_src_key(url: str) -> str:
    return hashlib.sha256(url.encode()).hexdigest()[:12]


def _routing_note_source(self: "Routing", url: str, count: int, err: str = "", code: int = 200) -> bool:
    """Запомнить исход обращения к источнику. True — нужен скорый повтор.

    Исходов четыре, и чинятся они в разных местах: отдал записи; не ответил
    (наша связь, файл при этом может быть цел); ответил 404 (файл переехал
    или удалён); ответил 200, но разбирать нечего (сменился формат). Прежде
    все, кроме первого, приходили сюда одинаковым нулём, и доклад звал
    искать переехавший файл там, где до файла попросту не дошли.

    Пустой ответ добором попыток не проверяем: он не про связь, и следующая
    попытка вернёт ровно то же самое.
    """
    k = _routing_src_key(url)
    if count:
        self.store.set_state(_RT_SRC_N + k, str(count))
        self.store.set_state(_RT_SRC_FAILS + k, "0")
        self.store.set_state(_RT_SRC_BAD + k, "")
        return False
    if not self.store.get_state(_RT_SRC_N + k):
        return False              # ни разу не отдавал — сравнивать не с чем
    if not err:
        self.store.set_state(_RT_SRC_BAD + k, "empty")
        return False
    fails = int(self.store.get_state(_RT_SRC_FAILS + k) or 0) + 1
    self.store.set_state(_RT_SRC_FAILS + k, str(fails))
    self.store.set_state(_RT_SRC_ERR + k, err)
    if fails < _RT_SRC_TRIES:
        return True               # рано тревожить — добираем попытки
    # 404/410 добором не лечится, но и он его проходит: правило одно на все
    # не-двухсотые, а разделяем их только в докладе.
    self.store.set_state(_RT_SRC_BAD + k, "gone" if code in (404, 410) else "down")
    return False


def _routing_src_state(self: "Routing", k: str) -> str:
    """Что с источником сейчас. Пока доборы не исчерпаны — прежнее значение:
    неподтверждённая неудача не считается ни бедой, ни выздоровлением."""
    return self.store.get_state(_RT_SRC_BAD + k) or ""


def _routing_src_said(self: "Routing", k: str) -> str:
    """О чём по этому источнику уже доложено."""
    return self.store.get_state(_RT_SRC_SAID + k) or ""


def routing_source_alerts(self: "Routing") -> list[Notification]:
    """Смена состояния источника — доклад. Один на смену, не на тик.

    Докладываем и о восстановлении: молчащий источник не ломает
    маршрутизацию сегодня, поэтому увидеть своими глазами, что списки снова
    обновляются, неоткуда — как и понять, чинить ли ещё. Пока в боте были
    одни тревоги, разошедшийся сам собой лимит запросов оставался бы висеть
    нерешённым делом.

    Переход down→empty (или обратно) тоже доклад: диагноз сменился, а с ним
    и место, куда идти чинить.
    """
    notes: list[Notification] = []
    conf = self.p.conf()
    for url in conf.lists_urls:
        if not url:
            continue
        k = _routing_src_key(url)
        state = _routing_src_state(self, k)
        if state == _routing_src_said(self, k):
            continue
        self.store.set_state(_RT_SRC_SAID + k, state)
        n = self.store.get_state(_RT_SRC_N + k) or "?"
        err = _e(self.store.get_state(_RT_SRC_ERR + k) or "?")
        kind = ev.evt_regionalRouting_lists_update_failed
        if not state:
            text = _TXT_RT_SRC_OK.format(url=_e(url), n=n)
            kind, variant = ev.evt_regionalRouting_lists_source_restored, ""
        elif state == "down":
            text = _TXT_RT_SRC_DOWN.format(url=_e(url), err=err,
                                           tries=_RT_SRC_TRIES)
            variant = "down"
        elif state == "gone":
            text = _TXT_RT_SRC_GONE.format(url=_e(url), err=err,
                                           tries=_RT_SRC_TRIES)
            variant = "gone"
        else:
            text = _TXT_RT_SRC_STALE.format(url=_e(url), n=n)
            variant = "empty"
        notes.append(Notification(conf.admin_id, text, kind=kind, variant=variant))
    return notes


def routing_update_lists(self: "Routing", force: bool = False) -> int:
    """Обновить базовый набор из внешних источников. Возвращает число записей.

    Зовётся ботом самостоятельно — при старте и по расписанию. Руками
    запускать ничего не нужно: требовать этого от админа значит гарантировать,
    что однажды забудут, а без списков режим не действует вовсе — человек
    включит тумблер и не получит ничего.

    Недоступность источника не считается ошибкой: прежний набор остаётся в
    силе. Застывший список всё ещё покрывает большинство сервисов, пустой не
    покрывает ни одного.
    """
    routing = self.p.routing
    conf = self.p.conf()
    # Гейт НАМЕРЕННО не routing.available(): полная самопроверка требует
    # рабочего окружения, а наполнение списков — это как раз то, чем оно
    # становится рабочим. Проверять её здесь значило бы получить
    # взаимоблокировку: набор пуст → «недоступна» → наполнять не идём →
    # набор пуст. Достаточно того, что функция вообще включена.
    if not force:
        if not conf.enabled:
            return 0
        if not self.p.settings.get_bool("app.routing.enabled", False):
            return 0
    now = int(time.time())
    every = int(self.p.settings.get("app.routing.lists_refresh_hours", 6)) * 3600
    if not force:
        cached = len(self._routing_read_cache("tun_domains"))
        # по расписанию ИЛИ немедленно, если кэш пуст: без списков режим не
        # действует вовсе, и ждать следующего окна незачем — в том числе на
        # старте бота, где эта же ветка и срабатывает. Момент СЛЕДУЮЩЕГО
        # похода — с джиттером ±40 %: «шесть часов с прошлого» внутри тика
        # давало метроном (правило проекта: сетевые задачи не по часам).
        nxt = self.store.get_state(self._RT_LISTS_NEXT_KEY) or ""
        last = self.store.get_state(self._RT_LISTS_KEY)
        if not nxt.isdigit() and last:
            nxt = str(int(last) + every)               # прежняя схема: один раз без джиттера
        if nxt.isdigit() and now < int(nxt) and cached > 0:
            return cached
    self.store.set_state(self._RT_LISTS_NEXT_KEY, str(now + int(self.p.host.jitter(every))))
    try:
        # СКАЧИВАНИЕ — СНАРУЖИ ЗАМКА. Источники с таймаутом по 10 с (feeds.fetch), а под
        # замком ждёт тик живости: держать его на это время значило бы
        # менять один отказ на другой. Замок берём только на запись.
        # Российские сервисы, которым нужен российский адрес. Списки
        # заграницы (блокировки, геоблок, подсети CDN) ушли вместе с
        # обратной моделью: набор перечисляет то, что идёт на шлюз, а туда
        # заграница не ходит по определению.
        home: list[str] = []
        retry = False
        for url in conf.lists_urls:
            if not url:
                continue
            body, err, code = routing.fetch(url)
            got = domain_routing.parse_domain_list(body) if body else []
            retry |= _routing_note_source(self, url, len(got), err, code)
            home.extend(got)

        with routing.mutation_lock:
            if home:
                self._routing_write_cache("tun_domains", sorted(set(home)))
            size = len(self._routing_read_cache("tun_domains"))
            # Неудача не должна съедать окно целиком: 429 живёт минуты, а
            # окно — часы, и следующая попытка пришлась бы на давно
            # разошедшийся лимит. Пока доборы не исчерпаны, метку сдвигаем
            # так, чтобы гейт открылся через паузу добора.
            self.store.set_state(self._RT_LISTS_KEY, str(
                now - every + min(every, _RT_SRC_RETRY_SECS) if retry else now))
            if retry:
                # гейт читает момент следующего похода, не метку: без этого
                # сдвиг метки ничего не открывал, и добор ждал полное окно
                self.store.set_state(self._RT_LISTS_NEXT_KEY, str(now + _RT_SRC_RETRY_SECS))
            # окружение изменилось нашими руками — прежний вердикт
            # самопроверки протух
            routing.invalidate_self_check()
            log.info("routing: списки обновлены, в базовом наборе %d записей", size)
            return size
    except routing.RoutingError as e:
        log.warning("routing_update_lists: %s", e)
        return len(self._routing_read_cache("tun_domains"))


def routing_lists_info(self: "Routing") -> dict[str, Any]:
    """Состояние списков для чата: сколько записей, когда обновлялись,
    период. Обновление — молчаливый процесс на тике монитора, и без этой
    сводки админ не отличит «списки свежие» от «источники умерли полгода
    назад, кэш застыл»."""
    raw = self.store.get_state(self._RT_LISTS_KEY)
    updated_at = int(raw) if raw and raw.isdigit() else None
    return {
        "count": len(self._routing_read_cache("tun_domains")),
        "updated_at": updated_at,
        "age_seconds": (int(time.time()) - updated_at) if updated_at else None,
        "every_hours": int(self.p.settings.get("app.routing.lists_refresh_hours", 6)),
        "sources": len([u for u in self.p.conf().lists_urls if u]),
    }

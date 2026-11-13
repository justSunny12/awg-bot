"""
webhook.py — право отвечать в Telegram у гостя (гостевой
режим): слушатель вебхука и его постановка.

У бота один адрес вебхука; пока он задан, `getUpdates` тем же токеном Bot
API отвергает (409 «webhook is active») — так Telegram сам решает, кто
отвечает: запись DNS — арбитр VPN, вебхук — арбитр Telegram. Гость
поднимает HTTPS-слушатель aiohttp внутри своего процесса (штатный
`SimpleRequestHandler` aiogram, `handle_in_background=False`: ответ 200 —
только после обработки, иначе обновление, на которое бот ответил и упал,
потерялось бы; `secret_token` — проверка заголовка) и по факту записи ставит
`setWebhook` с самоподписанным сертификатом пары. Порт — один из четырёх,
на которые Telegram доставляет вебхуки (443, 80, 88, 8443); его выбирает
резерв при открытии. Адреса — только из пула Telegram, тем же пулом, что в
файерволе хоста резерва (DNAT): фильтр aiogram с умолчанием библиотеки
отверг бы адрес из нового префикса, который файервол уже пропустил. Адрес
берётся из сокета (`_peer_filter`), не из `X-Forwarded-For`, который смотрит
прослойка aiogram: прокси перед слушателем нет, заголовок подделывается. Пул
приходит файлом хранилища гостя от процесса открытия; выученное за время
обслуживания бот резерва дописывает в тот же файл, и `refresh_pool` на такте
локального канала добавляет новые префиксы в фильтр без перезапуска.

Надзор: раз в 10 мин ± 40 % `getWebhookInfo` — растёт очередь и свежая
ошибка доставки → уведомление админу основы (Т-РУ19) и строка боту резерва;
починилось — «доставка восстановлена», один раз на расхождение.
"""
from __future__ import annotations

import ipaddress
import logging
import ssl
import time
from dataclasses import dataclass
from typing import Any

from awgbot.render import timeutil

# имя журнала — прежнее: строки слушателя в журнале хоста узнаются по нему
log = logging.getLogger("awgbot.runtime.webhook")

# хранилище гостевого экземпляра (файлы вебхука и пула адресов) — прежний слой, боту его не
# импортировать: ставит прежний путь runtime/webhook при импорте; значение берётся в момент
# обращения, подмена атрибутов хранилища (пути файлов, чтение) видна
rsvzone: Any = None

WEBHOOK_PORTS = (443, 80, 88, 8443)
MAX_CONNECTIONS = 4                    # одно ядро на резерве
WATCH_SECONDS = 600
WATCH_FAST_SECONDS = 45                # надзор, пока о возврате бота основой, кроме Telegram, сказать некому
STALL_FRESH_SECONDS = 15 * 60          # ошибка доставки свежее — считаем застоем


@dataclass
class WebhookConf:
    port: int
    path: str
    secret: str
    cert: str
    key: str
    host: str

    @property
    def url(self) -> str:
        return f"https://{self.host}:{self.port}/{self.path}"


def load_conf(path=None) -> WebhookConf | None:
    data = rsvzone.read_json(path or rsvzone.WEBHOOK_FILE)
    try:
        conf = WebhookConf(port=int(data["port"]), path=str(data["path"]), secret=str(data["secret"]),
                           cert=str(data["cert"]), key=str(data["key"]), host=str(data.get("host") or ""))
    except (KeyError, ValueError, TypeError):
        return None
    if conf.port not in WEBHOOK_PORTS or not conf.path or not conf.secret or not conf.host:
        return None
    return conf


def load_pool(path=None) -> list[str]:
    data = rsvzone.read_json(path or rsvzone.TG_POOL_FILE)
    out = []
    for item in data.get("pool") or []:
        try:
            out.append(str(ipaddress.ip_network(str(item), strict=False)))
        except ValueError:
            continue
    return out or ["149.154.160.0/20", "91.108.4.0/22"]


def _peer_filter(ip_filter):
    """Прослойка aiohttp: адрес — только из сокета (peername); заголовок
    X-Forwarded-For (его смотрит прослойка aiogram) подделывается, а прокси
    перед слушателем нет."""
    from aiohttp import web

    @web.middleware
    async def middleware(request, handler):
        peer = request.transport.get_extra_info("peername") if request.transport else None
        ip = str(peer[0]) if peer else ""
        if not ip or not ip_filter.check(ip):
            raise web.HTTPUnauthorized()
        return await handler(request)
    return middleware


class WebhookServer:
    """Слушатель вебхука в процессе гостя."""

    def __init__(self, conf: WebhookConf, pool: list[str]):
        self.conf = conf
        self.pool = pool
        self._runner = None
        self.set_at: str = ""
        self._stalled_since: float = 0.0
        self._stalled_notified = False
        self.url_ours: bool | None = None                    # последний getWebhookInfo: адрес мой (None — не спрашивал)
        self._filter = None
        self._pool_key = None

    def refresh_pool(self, path=None) -> int:
        """Файл пула перечитан (по mtime): новые префиксы — в фильтр слушателя без
        перезапуска (хост выучил сеть Telegram во время обслуживания). Возвращает
        число добавленных."""
        import os
        p = path or rsvzone.TG_POOL_FILE
        try:
            st = os.stat(p)
            key = (st.st_mtime_ns, st.st_size)
        except OSError:
            return 0
        if key == self._pool_key:
            return 0
        self._pool_key = key
        new = [x for x in load_pool(p) if x not in self.pool]
        if not new:
            return 0
        self.pool.extend(new)
        if self._filter is not None:
            self._filter.allow(*new)
        log.info("гость: пул адресов вебхука пополнен на %d префиксов", len(new))
        return len(new)

    async def start(self, dp, bot, host: str = "0.0.0.0") -> None:
        from aiohttp import web
        from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application
        from aiogram.webhook.security import IPFilter
        self._filter = IPFilter(self.pool)
        app = web.Application(middlewares=[_peer_filter(self._filter)])
        SimpleRequestHandler(dispatcher=dp, bot=bot, handle_in_background=False,
                             secret_token=self.conf.secret).register(app, path="/" + self.conf.path)
        setup_application(app, dp, bot=bot)
        ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        ctx.load_cert_chain(self.conf.cert, self.conf.key)
        self._runner = web.AppRunner(app, access_log=None)
        await self._runner.setup()
        site = web.TCPSite(self._runner, host=host, port=self.conf.port, ssl_context=ctx, backlog=MAX_CONNECTIONS * 4)
        await site.start()
        log.info("гость: слушатель вебхука поднят на :%d (адреса — пул Telegram, %d префиксов)",
                 self.conf.port, len(self.pool))

    async def stop(self) -> None:
        if self._runner is not None:
            try:
                await self._runner.cleanup()
            except Exception as e:                           # noqa: BLE001
                log.warning("гость: слушатель вебхука не закрылся чисто: %s", e)
            self._runner = None

    async def set_webhook(self, bot, dp) -> bool:
        """`setWebhook` с сертификатом пары; обновления, накопленные у
        Telegram, не сбрасываются — их отдадут сюда."""
        from aiogram.types import FSInputFile
        try:
            ok = await bot.set_webhook(url=self.conf.url, certificate=FSInputFile(self.conf.cert),
                                       secret_token=self.conf.secret,
                                       allowed_updates=dp.resolve_used_update_types(),
                                       max_connections=MAX_CONNECTIONS, drop_pending_updates=False)
        except Exception as e:                               # noqa: BLE001
            log.warning("гость: setWebhook не прошёл: %s", e)
            return False
        if ok:
            self.set_at = timeutil.now_iso()
            log.info("гость: вебхук поставлен — право отвечать в Telegram у гостя")
        return bool(ok)

    async def url_now(self, bot) -> str | None:
        """Адрес вебхука у Telegram сейчас (пусто — вебхука нет); None — узнать не удалось."""
        try:
            info = await bot.get_webhook_info()
        except Exception as e:                               # noqa: BLE001
            log.warning("гость: getWebhookInfo: %s", e)
            return None
        return str(info.url or "")

    async def watch(self, bot) -> dict | None:
        """Один тик надзора: {"stalled": bool, "since": iso, "error": str,
        "restored": bool} — только по смене; None — без изменений."""
        try:
            info = await bot.get_webhook_info()
        except Exception as e:                               # noqa: BLE001
            log.warning("гость: getWebhookInfo: %s", e)
            return None
        self.url_ours = info.url == self.conf.url
        if not self.url_ours:
            return {"foreign": True, "url": info.url or ""}
        err_at = timeutil.epoch_seconds(getattr(info, "last_error_date", None))   # aiogram 3 — datetime
        fresh = err_at and time.time() - err_at < STALL_FRESH_SECONDS
        pending = int(getattr(info, "pending_update_count", 0) or 0)
        stalled = bool(fresh and pending > 0)
        if stalled and not self._stalled_notified:
            self._stalled_since = self._stalled_since or time.time()
            self._stalled_notified = True
            return {"stalled": True, "since": timeutil.now_iso(), "error": str(info.last_error_message or "")}
        if not stalled and self._stalled_notified:
            self._stalled_notified = False
            self._stalled_since = 0.0
            return {"stalled": False, "restored": True}
        return None


def watch_delay(fast: bool = False) -> float:
    from awgbot.common import backoff
    return backoff.jitter(WATCH_FAST_SECONDS if fast else WATCH_SECONDS)



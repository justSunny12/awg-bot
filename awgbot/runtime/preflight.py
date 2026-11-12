"""preflight.py — самопроверка окружения на старте.

Две градации:
  • FATAL   — стоп-факторы (битая БД/нет записи в data-dir; отвергнутый токен
    проверяется в main через getMe, причём fatal только на 401 — сетевые сбои
    переживаемы). Бегут ДО создания бота; при провале поднимаем PreflightError
    с человекочитаемым текстом в stderr — его видно в `journalctl -u awg-bot -o short-iso`,
    потому что бот ещё не готов слать в чат.
  • WARNING — не блокируют старт (мало места, awg не отвечает, конфиг с
    дефолтами). Собираются в список и уходят админу ПЕРВЫМ сообщением после
    успешного подъёма (main: notify_one с format_warnings).

Каждая проверка обёрнута в try: сам preflight не должен добавлять хрупкости —
если проверка не смогла отработать (awg временно не отвечает и т.п.), это
максимум WARNING, но не падение бота на ровном месте.

config.validate() (обязательные секреты/топология) остаётся и зовётся отдельно
раньше — preflight его не дублирует, а дополняет проверками рантайма.
"""
from __future__ import annotations

import logging

import shutil
import sqlite3

from awgbot.common import config

log = logging.getLogger("awgbot.preflight")

# порог свободного места под data-dir, ниже которого — предупреждение
_DISK_WARN_MB = 200


class PreflightError(RuntimeError):
    """Fatal-провал preflight. Текст рассчитан на чтение человеком в journalctl."""


# ── FATAL ────────────────────────────────────────────────────────────────────
def check_fatal() -> None:
    """Стоп-факторы. Любой провал → PreflightError (бот не стартует).
    Токен getMe проверяется отдельно (async, в main) — здесь только локальное,
    что можно проверить синхронно и без сети."""
    problems: list[str] = []

    # data-dir существует и РЕАЛЬНО доступен на запись. os.access(W_OK) под root
    # бесполезен (root игнорит режим-биты), поэтому пробуем записать файл —
    # это ловит read-only mount / immutable / переполнение, где не пишет и root.
    try:
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        probe = config.DATA_DIR / ".preflight_write_test"
        try:
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
        except OSError as e:
            problems.append(f"нет записи в data-dir {config.DATA_DIR} "
                            f"(ro-mount/переполнение?): {e}")
    except OSError as e:
        problems.append(f"data-dir недоступен ({config.DATA_DIR}): {e}")

    # БД открывается, не повреждена (тяжёлый integrity_check — по согласованию
    # включён: БД маленькая, а битую базу лучше поймать на старте, чем в бою)
    if config.DB_PATH.exists():
        try:
            con = sqlite3.connect(str(config.DB_PATH))
            try:
                res = con.execute("PRAGMA integrity_check").fetchone()
                if not res or str(res[0]).lower() != "ok":
                    problems.append(f"БД повреждена (integrity_check: {res[0] if res else '?'})")
            finally:
                con.close()
        except sqlite3.Error as e:
            problems.append(f"БД не открывается ({config.DB_PATH}): {e}")
    # если файла БД нет — это первый запуск, init_schema создаст; не проблема

    if problems:
        raise PreflightError(
            "Проверка окружения не пройдена — бот не запущен:\n  • "
            + "\n  • ".join(problems)
            + "\nУстрани проблему и перезапусти бота (`systemctl restart awg-bot`).")


# ── WARNING ──────────────────────────────────────────────────────────────────
def collect_warnings_gateway(services=None) -> list[str]:
    """Warnings роли gateway: свои у каждой роли, потому что чинится разное.
    Проверки сервера awg шлюзу не о чем сказать — у него его нет."""
    import os
    from awgbot.common import config as _c
    warns: list[str] = []
    warns += _service_autostart_warning()
    if not os.path.exists(_c.GW_LINK_CONF):
        warns.append(f"нет конфига линка {_c.GW_LINK_CONF} — линк не поднимется; "
                     "шлюз подключается командой из бота сервера AWG: «🛰 Шлюзы» → «🛰 Подключить шлюз»")
    gw_unit = _gw_unit_enabled()
    if gw_unit and gw_unit != "enabled":
        warns.append(f"автозапуск обвязки ({_c.GW_UNIT}) выключен — после перезагрузки обвязка "
                     f"шлюза не восстановится")
    # Спрашиваем gwguard, а не конфиг: подсеть пользователей приезжает в бандле и
    # закрепляется в юните обвязки, а в conf агента её сознательно не просят.
    # Проверка «пуст ли ключ» жаловалась на то, что исправно работает, — и это
    # было ПЕРВЫМ сообщением агента новому админу.
    try:
        from awgbot.infra import gwguard as _gwg
        if not _gwg.client_subnet():
            warns.append("подсеть пользователей неизвестна (нет конфигурации с сервера AWG?) — "
                         "проверка MASQUERADE выключена")
    except Exception as e:                       # noqa: BLE001
        log.warning("preflight(gw): подсеть пользователей: %s", e)
    try:
        from awgbot.infra import gwguard
        if gwguard.table_info() is None:
            # Таблицы нет по трём разным причинам, и лечатся они по-разному.
            # Юнит обвязки в этот момент ещё выставляет её (после ребута он
            # ждёт аплинк) — молчим: жалоба на то, что вот-вот появится, была
            # первым сообщением агента после каждой перезагрузки.
            st = gwguard.unit_state()
            active, filestate = st.get("ActiveState", ""), st.get("UnitFileState", "")
            if active in ("activating", "reloading", "deactivating"):
                pass
            elif active == "failed" or st.get("Result", "success") not in ("success", ""):
                warns.append("скрипт обвязки (awg-link-gw) не отработал, таблицы awg_gw_guard нет: "
                             "шлюз открыт пользователям туннеля; смотри journalctl -u awg-link-gw -o short-iso -b")
            elif active == "inactive" or filestate in ("disabled", "masked"):
                warns.append("обвязка не выставлена — автозапуск обвязки (awg-link-gw) не запущен, таблицы "
                             "awg_gw_guard нет: шлюз открыт пользователям туннеля; включи его "
                             "(systemctl enable --now awg-link-gw)")
            else:
                warns.append("таблицы awg_gw_guard нет — обвязка старого образца (iptables): "
                             "шлюз открыт пользователям туннеля; «🚑 Восстановить» в панели агента")
    except Exception as e:                       # noqa: BLE001
        log.warning("preflight(gw): таблица: %s", e)
    return warns


def _gateway_assigned(services) -> bool:
    """Шлюз назначен? Без него зондировать нечего: обвязка только что
    развёрнута, устройство ещё не выбрано — и «шлюз не отвечает» приходило бы
    первым сообщением сразу после успешного «✅ Обвязка развёрнута»."""
    try:
        return bool(services.db.gateways())
    except Exception as e:                               # noqa: BLE001
        log.warning("preflight: шлюз не проверен: %s", e)
        return False


def _firewall_warnings(services) -> list[str]:
    from awgbot.infra import nftguard
    if not nftguard.enabled():
        return ["файервол хоста не под управлением бота: SSH из туннеля не "
                "фильтруется по устройствам администратора. Включить — ⚙️ Настройки → "
                "🛡 SSH-доступ → «✅ Фильтр снаружи»"]
    out: list[str] = []
    spec = nftguard.build_spec(services.db.admin_device_addresses(config.ADMIN_ID),
                               transit_links=services.gateway_transit_links())
    if spec.ssh_open and spec.unresolved:
        out.append("ни одно доменное имя из списка адресов для SSH не резолвится, сохранённых IP-адресов нет. "
                   "SSH-доступ временно открыт для любых адресов (вход только по ключам). Проверь DNS сервера "
                   "или добавь адрес: ⚙️ Настройки → 🛡 SSH-доступ → «➕ Адрес»")
    elif spec.ssh_open:
        out.append("список адресов для SSH пуст. SSH-доступ открыт для любых адресов "
                   "(вход только по ключам). Добавь адрес: ⚙️ Настройки → "
                   "🛡 SSH-доступ → «➕ Адрес»")
    if spec.unresolved:
        out.append("firewall.ssh_allow: не резолвятся " + ", ".join(spec.unresolved))
    if not spec.udp_ports:
        out.append("файервол: не найден ListenPort ни в одном conf интерфейса — "
                   "входящий порт AWG может быть закрыт — пользователи не подключатся")
    if nftguard.ufw_active():
        out.append("ufw активен рядом с таблицей awg_bot_guard — два владельца "
                   "правил; после проверки входа: `awg-bot firewall confirm --disable-ufw`")
    if nftguard.firewalld_active():
        out.append("firewalld активен рядом с таблицей awg_bot_guard — два владельца "
                   "правил; порт SSH и порты awg открывай и в нём или выключи его")
    return out


def _resolver_warnings(services) -> list[str]:
    """dns1/dns2 приватные — на них должен слушать dnsmasq. Не слушает — у
    людей с такими конфигами нет DNS, а бот молчит."""
    from awgbot.infra import resolver
    info = services.private_dns_info()
    if info["mode"] != "private":
        return []
    dead = [a for a in {info["dns1"], info["dns2"]} if a and not resolver.probe(a)]
    if not dead:
        return []
    return [f"резолвер пользователей не отвечает на {', '.join(sorted(dead))} — у людей "
            "с приватным DNS в конфиге нет резолва; awg-bot resolver status, "
            "journalctl -u dnsmasq -o short-iso -e"]


def _pair_liveness_warnings(services) -> list[str]:
    """Пара есть, а `reserve.suspect_seconds` ниже keepalive линка плюс такт — такт держит планку,
    админу — почему его цифра не действует."""
    if not getattr(services, "reserve_paired", lambda: False)():
        return []
    from awgbot.domain.services.reserve.liveness import pair_liveness_problem
    why = pair_liveness_problem()
    return [why[:1].lower() + why[1:]] if why else []   # пункт списка замечаний — со строчной, как соседние


def collect_warnings(services, server_ok: bool | None = None) -> list[str]:
    """Не-блокирующие замечания. Возвращает список строк для отправки админу.
    Каждая проверка изолирована: её собственный сбой не роняет остальные и не
    роняет бота — в худшем случае конкретная проверка молча пропускается.
    server_ok — живость awg, если старт её уже измерил: второй exec незачем."""
    warns: list[str] = []
    # Автозагрузка awg-интерфейса. Дыра, найденная ребутом ВПС: интерфейс
    # поднимает awg-quick@<iface>, и если юнит не включён — после ребута
    # туннели не поднимутся, а узнать об этом можно только по ребуту.
    # Проверяем при каждом старте, пока это не исправлено.
    try:
        warns += _host_autostart_warnings()
    except Exception as e:                       # noqa: BLE001
        log.warning("preflight: проверка автозагрузки: %s", e)

    # файервол хоста: единственная точка — таблица awg_bot_guard под ботом
    try:
        warns += _firewall_warnings(services)
    except Exception as e:                       # noqa: BLE001
        log.warning("preflight: проверка файервола: %s", e)

    # живость линка пары: порог подозрения ниже keepalive — ложные «резерв недоступен»
    try:
        warns += _pair_liveness_warnings(services)
    except Exception as e:                       # noqa: BLE001
        log.warning("preflight: проверка порога живости пары: %s", e)

    # свой DNS-резолвер пользователей: приватный адрес в конфигах обязан отвечать
    try:
        warns += _resolver_warnings(services)
    except Exception as e:                       # noqa: BLE001
        log.warning("preflight: проверка резолвера: %s", e)

    # свободное место под data-dir
    try:
        free_mb = shutil.disk_usage(config.DATA_DIR).free // (1024 * 1024)
        if free_mb < _DISK_WARN_MB:
            warns.append(f"мало места на диске: {free_mb} МБ свободно "
                         f"(порог {_DISK_WARN_MB} МБ) — резервные копии и логи могут не поместиться")
    except OSError as e:
        log.warning("preflight: проверка диска не удалась: %s", e)

    # awg отвечает
    try:
        alive = server_ok if server_ok is not None else services.server_ok()
        if not alive:
            warns.append(f"интерфейс awg не ответил при инициализации — проверь вывод команд "
                         f"`ip link show {config.AWG_INTERFACE}` и `awg show`")
    except Exception as e:                               # noqa: BLE001
        log.warning("preflight: проверка awg не удалась: %s", e)

    # серверный awg0.conf читается (единственная копия вне сервера — в бэкапе)
    bad = _conf_unreadable()
    if bad:
        warns.append(f"не читается {config.CONF_PATH} ({bad}) — "
                     "выдача конфигов/реконсиляция могут не работать")

    # условная маршрутизация: инструменты на месте и namespace сходится.
    # Проверяем ТОЛЬКО если фича развёрнута (интерфейс линка в конфиге) И
    # включена выключателем в настройках — выключенная спит и мешать не должна;
    # замер при включении делает сам выключатель. Провал не блокирует старт:
    # фича сама себя выключает (UI её прячет, планировщик пропускает), VPN при
    # этом работает как обычно.
    from awgbot.common import settings as _settings
    if (config.ROUTING_ENABLED and _settings.get_bool("app.routing.enabled", False)
            and _gateway_assigned(services)):
        try:
            ok, reason = services.routing_status()
            if not ok:
                warns.append(f"РФ-доступ не поднимется ({reason}) — "
                             "российский IP у пользователей работать не будет, "
                             "остальное не затронуто")
            else:
                # Именно ЗАМЕР, а не routing_link_ok(): тот читает результат
                # прошлого тика, а на старте это сведения из прошлой жизни бота.
                # По слотам: активный — прежний текст, резерв — «резерва нет».
                warns.extend(services.routing_startup_warnings())
        except Exception as e:                           # noqa: BLE001
            log.warning("preflight: проверка маршрутизации не удалась: %s", e)

    # адреса в туннеле локальных сетей шлюзов: служебное пространство не
    # задевает подсети пользователей, линки и служебные адреса, метка РФ-доступа —
    # биты слотов (иначе выключены); таблица встала (иначе — причина отказа)
    try:
        if _gateway_assigned(services):
            from awgbot.domain.notices.lanmap import lan_map_failed_line, lan_space_off_line
            problem, key = services.lan_off()
            error = services.db.get_state(services._LANMAP_ERROR_KEY) or ""
            if problem:
                warns.append(lan_space_off_line(problem, key, markup=False))
            elif error:
                warns.append(lan_map_failed_line(error, markup=False))
    except Exception as e:                           # noqa: BLE001
        log.warning("preflight: проверка адресов в туннеле: %s", e)

    # email-выход из приостановки: IMAP доступен и пускает по кредам. Проверяем
    # ТОЛЬКО если фича активна (заданы креды и хосты) — иначе она спит и мешать
    # не должна. Таймаут короткий: глухой хост не должен задерживать старт.
    # почта: ящик настроен — вход по IMAP должен проходить; иначе email-выход
    # из паузы молча не работает, и человек, заперевшийся в паузе, не выйдет
    try:
        if services.email_resume_enabled():
            ok, detail = services.email_check()
            if not ok:
                warns.append(f"почта: {detail} — аварийный email-выход из паузы не "
                             f"работает. Проверь ящик в «⚙️ Настройки → ✉️ E-mail»")
    except Exception as e:                       # noqa: BLE001
        log.warning("preflight: проверка почты: %s", e)

    return warns


def _unit_enabled(unit: str) -> str:
    """Автозагрузка юнита словом systemd (enabled/disabled/not-found/…); пусто — не
    узнать. На хосте — `UnitFileState` из `unit.state` у службы хоста: юнит
    ответил, а файла юнита нет (пустое состояние файла) — `not-found`, как
    говорил `systemctl is-enabled`; служба хоста не ответила — пусто, замечание
    без факта не пишем. Гостевой экземпляр не спрашивает никого — пусто: юниты эти —
    хоста резерва, а не его (свой юнит гостя ставит и держит служба хоста), службу
    хоста он не видит, и systemd хоста ему закрыт."""
    if config.GUEST:
        return ""
    from awgbot.infra import coreclient
    try:
        got = coreclient.unit().state(unit if unit.endswith(".service") else f"{unit}.service")
    except Exception as e:                       # noqa: BLE001 — проверка старт не роняет
        log.warning("preflight: автозагрузка %s не прочитана: %s", unit, e)
        return ""
    if not got.active:
        return ""                                # systemd не ответил службе хоста
    return got.file_state or "not-found"


def _conf_unreadable() -> str:
    """Почему конфиг интерфейса не читается; пусто — читается или не узнать.
    На хосте файл читает служба хоста (`iface.conf_peers` — тот же файл, без
    ключей в ответе): её отказ по существу (файла нет, не прочитался) — причина
    словами, а её молчание на старте (не на сокете, занята, не уложилась) — не
    «конфиг не читается»: замечание без факта не пишем. Гостевой экземпляр
    службу хоста не спрашивает — свой конфиг в зоне он читает сам."""
    from awgbot.infra import awg
    if config.GUEST:
        try:
            awg.read_local(config.CONF_PATH)
        except awg.AwgError as e:
            return str(e)
        return ""
    from awgbot.infra import coreclient, corewords
    from awgbot.proto.errors import RemoteError
    try:
        coreclient.iface().conf_peers(config.AWG_INTERFACE)
    except RemoteError as e:
        if e.name in ("unavailable", "timeout", "busy", "denied"):
            log.warning("preflight: конфиг интерфейса не проверен: %s", corewords.refusal("чтение", e))
            return ""
        if e.name == "invalid" and e.data.get("why") == "unknown":
            return "файла нет"
        return corewords.refusal("чтение", e)
    except Exception as e:                       # noqa: BLE001 — проверка старт не роняет
        log.warning("preflight: конфиг интерфейса не проверен: %s", e)
    return ""


def _gw_unit_enabled() -> str:
    """Включён ли юнит обвязки шлюза (`UnitFileState` из `unit.state` у службы
    хоста: enabled/disabled/masked/…); пусто — не узнать. Служба хоста на
    старте может ещё не отвечать — это не «автозапуск выключен»: замечание
    без факта не пишем."""
    try:
        from awgbot.infra import gwguard
        return str(gwguard.unit_state().get("UnitFileState", ""))
    except Exception as e:                       # noqa: BLE001
        log.warning("preflight(gw): автозапуск обвязки: %s", e)
        return ""


def _service_autostart_warning() -> list[str]:
    """Сам юнит бота не включён — после ребута бот не поднимется. Ребут шлюза:
    установка агента оставила юнит disabled, и узнать об этом было неоткуда."""
    state = _unit_enabled("awg-bot")
    if state and state != "enabled":
        return [f"awg-bot не включён на автозагрузку ({state}) — после ребута бот "
                f"не поднимется. Исправить: systemctl enable awg-bot"]
    return []


def _host_autostart_warnings() -> list[str]:
    warns: list[str] = list(_service_autostart_warning())
    unit = f"awg-quick@{config.AWG_INTERFACE}"
    state = _unit_enabled(unit)
    if state and state != "enabled":
        warns.append(f"интерфейс {config.AWG_INTERFACE} не включён на автозагрузку "
                     f"({unit}: {state}) — после ребута туннели не поднимутся. "
                     f"Исправить: systemctl enable {unit}")
    return warns


def format_warnings(warns: list[str]) -> str:
    """Сообщение админу с накопленными предупреждениями старта. Тексты содержат
    str(e) — экранируем: угловая скобка в тексте ошибки не должна ломать
    HTML-отправку (иначе предупреждение молча потеряется). Команды в обратных
    кавычках — моноширинным: копируются нажатием. Замечание, собранное готовой
    разметкой (`Markup`: ссылка на карточку шлюза, имена уже экранированы), идёт
    как есть — второе экранирование показало бы её буквами."""
    import html
    import re
    from awgbot.util.textfmt.base import Markup
    safe = [w if isinstance(w, Markup) else re.sub(r"`([^`\n]+)`", r"<code>\1</code>", html.escape(w)) for w in warns]
    return ("⚠️ <b>Замечания при запуске</b>\n\nБот работает, но обрати внимание:\n• "
            + "\n• ".join(safe))

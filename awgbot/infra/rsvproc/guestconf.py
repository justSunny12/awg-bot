"""guestconf.py — часть пакета rsvproc (см. __init__): настройки гостя из частей
пакета (наборы, app.yaml — разделы основы + ключи гостя + свои неизменяемые,
reserve.yaml), кэш списков РФ-доступа, самоподписанный сертификат вебхука на
адрес резерва (выпускает служба хоста), пул адресов Telegram файервола хоста."""
from __future__ import annotations

from awgbot.infra.nftguard.common import DEFAULT_TG_POOL   # тот же список, что у файервола хоста
from awgbot.infra.rsvproc.status import OpenError


def _yaml_dump(obj) -> str:
    import yaml
    return yaml.safe_dump(obj, allow_unicode=True, sort_keys=False, default_flow_style=False)


def write_conf(parts: dict, iface: str, tz: str, extra: list | None = None) -> None:
    """Настройки гостя из частей пакета — в нынешний вид каталога (таблицей пакета обратно):
    наборы `conf/<имя>.yaml` — только с именами белого списка (pkgbot.CONF_FILES: имя из
    пакета второй стороны путём не становится), app.yaml гостя, reserve.yaml — цифры кворума
    основы, разобранные заново (её линию гость ведёт ими; из пакета — только числа известных
    ключей)."""
    from awgbot.agent.reserve.package import confparts, conftable
    from awgbot.infra import rsvzone
    from awgbot.util.rsvpkg import bot as pkgbot
    run = rsvzone.RUN_DIR
    agent, bot, guest = (confparts.back(parts, p) for p in (conftable.AGENT, conftable.BOT, conftable.GUEST))
    for sfile, vals in {**agent, **bot}.items():
        name = sfile[:-5] if sfile.endswith(".yaml") else ""
        if name in pkgbot.CONF_FILES and isinstance(vals, dict):
            rsvzone.write_private(run / "conf" / sfile, _yaml_dump(vals))
    rsvzone.write_private(run / "conf" / "app.yaml",
                          _guest_app_yaml({"app": agent.get("app.yaml") or {}}, guest.get("app.yaml") or {}, iface, tz,
                                          extra or []))
    rsv = guest.get("reserve.yaml")
    rsvzone.write_private(run / "conf" / "reserve.yaml",
                          _yaml_dump(pkgbot.guest_reserve_norm(rsv if isinstance(rsv, dict) else {})))


def write_lists(lists: object) -> None:
    """Кэш списков РФ-доступа — гостю (источники списков ему недоступны): имя вида — не путь."""
    from awgbot.infra import rsvzone
    for kind, lines in (lists if isinstance(lists, dict) else {}).items():
        if isinstance(kind, str) and kind.replace("_", "").isalnum() and isinstance(lines, list):
            rsvzone.write_private(rsvzone.RUN_DIR / "data" / f"routing-{kind}.lst", "\n".join(str(x) for x in lines) + "\n")


def write_ui(ui: object) -> None:
    """Следы интерфейса бота (меню чатов основы из части `ui` или следы гостя из снимка) —
    хранилищу бота гостя файлом приёма (common/uihand), всё хранилище — ровно они: прежде они
    лежали в базе, которую процесс кладёт целиком. Части нет — файла нет, меню гость
    нарисует заново."""
    if not isinstance(ui, dict):
        return
    from awgbot.common import uihand, uiport
    from awgbot.infra import rsvzone
    rsvzone.write_private(uiport.intake_for_base(rsvzone.RUN_DIR / "data" / "bot.db"),
                          uihand.intake_text(ui, uihand.ALL))


def _guest_app_yaml(bot_conf: dict, app_guest: dict, iface: str, tz: str, extra: list | None = None) -> str:
    """app.yaml гостя: разделы основы из белого списка + ключи для гостя + свои
    неизменяемые; второй интерфейс основы (окно переезда профилей) — как
    интерфейс переезда гостя, чтобы бот вёл устройства на обоих."""
    from awgbot.infra import rsvzone
    from awgbot.util.rsvpkg import bot as pkgbot
    # Белые списки — и здесь, на приёме: пакет собирала вторая сторона, и её
    # отсев (разделы, запрещённые ключи, пути) — её слово, а не моя проверка.
    src = bot_conf.get("app") if isinstance(bot_conf.get("app"), dict) else {}
    app = {k: pkgbot._clean(src[k]) for k in pkgbot.APP_SECTIONS if k in src}
    for sec, vals in (app_guest or {}).items():
        if sec == "reserve":                              # цифры кворума основы — в reserve.yaml гостя (rsvopen)
            continue
        allowed = pkgbot.APP_GUEST_KEYS.get(sec)
        if allowed is None or not isinstance(vals, dict):
            continue
        vals = {k: v for k, v in vals.items() if k in allowed and isinstance(v, (str, int, float, bool))
                and not pkgbot._looks_like_path(v)}
        app.setdefault(sec, {})
        if isinstance(app[sec], dict):
            app[sec].update(vals)
    app["guest"] = True
    app["role"] = "client"
    app.setdefault("awg", {})
    app["awg"].update({"interface": iface, "conf_dir": str(rsvzone.RUN_DIR / "awg")})
    for x in (extra or [])[:1]:
        prefix = ".".join(str(x.get("addr") or "").split("/")[0].split(".")[:3])
        if x.get("name") and prefix:
            app["awg"].update({"migration_interface": str(x["name"]), "migration_subnet_prefix": prefix})
    app.setdefault("routing", {})
    if isinstance(app["routing"], dict):
        # имя службы — без «.service», как у умолчания («dnsmasq»): проверка юнита в зоне и её слова
        # дописывают суффикс сами — с ним выходило «awg-bot-guest-dns.service.service», юнит не
        # находился, и РФ-доступ у гостя не поднимался
        app["routing"].update({"dnsmasq_conf": str(rsvzone.RUN_DIR / "dnsmasq-rf.conf"),
                               "dnsmasq_service": "awg-bot-guest-dns"})
    if tz:
        app["timezone"] = tz
    return _yaml_dump(app)


def _make_cert(self_host: str, out_dir) -> tuple[str, str]:
    """Самоподписанный сертификат вебхука на адрес резерва (IP или имя в SAN) — у
    службы хоста (`zone.webhook_cert`): `openssl` процесс открытия не запускает.
    Ключ и сертификат ложатся в хранилище гостя (`out_dir` — оно же, путь знает
    служба хоста); отказ — `OpenError` с её словами или хвостом `openssl`."""
    from awgbot.infra import rsvopenctl, rsvzone
    try:
        return rsvopenctl.webhook_cert(self_host or "awg-bot")
    except rsvzone.ZoneError as e:
        raise OpenError(str(e)) from None


def _host_pool() -> list[str]:
    """Пул адресов Telegram файервола хоста резерва — тот же, что в DNAT."""
    try:
        from awgbot.infra import nftguard
        return list(nftguard.tg_pool())
    except Exception:                                          # noqa: BLE001
        return list(DEFAULT_TG_POOL)

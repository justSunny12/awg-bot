"""guestconf.py — часть пакета rsvproc (см. __init__): app.yaml гостя (разделы
основы + ключи гостя + свои неизменяемые), самоподписанный сертификат вебхука
на адрес резерва, пул адресов Telegram файервола хоста."""
from __future__ import annotations

import os
import subprocess

from awgbot.infra.nftguard.common import DEFAULT_TG_POOL   # тот же список, что у файервола хоста
from awgbot.infra.rsvproc.status import OpenError


def _yaml_dump(obj) -> str:
    import yaml
    return yaml.safe_dump(obj, allow_unicode=True, sort_keys=False, default_flow_style=False)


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
    """Самоподписанный сертификат вебхука на адрес резерва (IP или имя в SAN)."""
    import ipaddress
    key_p, crt_p = os.path.join(out_dir, "webhook.key"), os.path.join(out_dir, "webhook.crt")
    host = self_host or "awg-bot"
    try:
        ipaddress.ip_address(host)
        san = f"IP:{host}"
    except ValueError:
        san = f"DNS:{host}"
    proc = subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                           "-nodes", "-keyout", key_p, "-out", crt_p, "-days", "3650", "-subj", f"/CN={host}",
                           "-addext", f"subjectAltName={san}"], capture_output=True, timeout=60)
    if proc.returncode != 0:
        raise OpenError("сертификат вебхука не создался: " + proc.stderr.decode(errors="replace").strip()[-200:])
    os.chmod(key_p, 0o600)
    return key_p, crt_p


def _host_pool() -> list[str]:
    """Пул адресов Telegram файервола хоста резерва — тот же, что в DNAT."""
    try:
        from awgbot.infra import nftguard
        return list(nftguard.tg_pool())
    except Exception:                                          # noqa: BLE001
        return list(DEFAULT_TG_POOL)

"""standing.py — что стоит на шлюзе: значения и отпечатки разделов документа по стоящему.

Отпечатки — те же функции, что у сервера (`wire.gwchan.prints`): сервер сравнивает их со своим желаемым и шлёт
только расходящееся. Всё из локального, и у снимка ни одного чтения службы хоста: строки юнита даёт вызывающий (снимок
читает их один раз на сборку); отпечатки конфигов линка и аплинка — несекретные поля обхода `gw.host`
(`Plumbing.link_print`, `.uplink_print`; транзакция, сменившая конфиг, правит их сама), их тоже даёт вызывающий —
факты, прочитанные им для того же снимка: снимок собирается часто, и
секретные конфиги ради него по проводу агент ↔ служба хоста не ходят. Стоящий аплинк для вопроса раздела и решения
«молча или вопрос» — живьём (`uplink`); ящик — у
`notify.mail`, настройки наблюдения — у `settings` (действующие значения `doc.WATCH_KEYS`), администратор — у
`identity`, бот — у `channels.telegram` и своей памятки. Токена бота агент не держит:
отпечаток раздела `bot` — памятка применённого раздела, пока адаптер включён и бот тот же; бот включили мимо документа
(установщик), мессенджер не принял положенный токен или адаптер выключен — отпечаток пуст («не знаю»): сервер
пришлёт раздел, если он у него есть.
"""
from __future__ import annotations

import json
import logging
from typing import Callable, Final

from awgbot.agent.gw.cfg.ctx import Ctx
from awgbot.agent.gw.host.model import Env, Plumbing
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.notify.mail.model import Draft
from awgbot.agent.settings.model import Key
from awgbot.agent.wire import ident
from awgbot.agent.wire.gwchan import prints
from awgbot.agent.wire.gwchan.doc import WATCH_KEYS, EnvKey, MailSec, Print, SectionName, UplinkConf, WatchValue
from awgbot.agent.wire.gwchan.snapshot import CfgPrints
from awgbot.agent.wire.gwchan.wgconf import WgConfError, canonical, drop_keys, parse
from awgbot.agent.wire.keys import pubkey_of
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.gw.cfg")

POLICY_KEYS: Final = ("PostUp", "PostDown")      # строки политики аплинка дописывает скрипт обвязки: не сравниваются


def env_put(env: Env) -> dict[EnvKey, str]:
    """Строки юнита — значениями раздела `env` (списки через пробел, `LAN_MODE` — «1»/«0», нет значения — пусто)."""
    return {"CLIENT_SUBNET": str(env.client_subnet or ""), "ADMIN_IPS": " ".join(str(a) for a in env.admin_ips),
            "LAN_MODE": "1" if env.lan_mode else "0", "LAN_SUBNETS": " ".join(str(n) for n in env.lan_subnets),
            "RESOLVER": str(env.resolver or ""), "PEER_LAN_NETS": " ".join(str(n) for n in env.peer_lan_nets),
            "LINK_CHANNEL_PORT": str(env.channel_port) if env.channel_port else ""}


def mail_sec(draft: Draft | None) -> MailSec | None:
    if draft is None:
        return None
    return MailSec(login=str(draft.login), password=str(draft.password), imap_host=str(draft.imap_host),
                   imap_port=int(draft.imap_port), smtp_host=str(draft.smtp_host), smtp_port=int(draft.smtp_port))


def admin_entries(ctx: Ctx) -> tuple[ident.Entry, ...]:
    """Описатель стоящего: привязки Telegram участника с ролью администратора шлюза по порядку. Участника нет —
    пустой описатель: у раздела `admin` заглушки нет, пустое стоящее — тоже вопрос."""
    admin = ctx.identity.admin()
    if admin is None:
        return ()
    out: list[ident.Entry] = []
    for b in admin.bindings:
        if b.provider == ident.PROVIDER:
            entry = {"p": ident.PROVIDER, "s": str(b.subject)}
            if b.handle:
                entry["h"] = str(b.handle)
            out.append(entry)
    return tuple(out)


def bot_print(ctx: Ctx) -> Print:
    """Отпечаток раздела `bot` по стоящему: мессенджер не принял положенный токен — пусто («не знаю»: стоит прежний
    бот или никакого, а памятка — об отвергнутом); адаптер выключен — пусто («не знаю»): сервер пришлёт раздел, если он
    у него есть; включён — памятка раздела, применённого с токеном, если бот тот же (номер не назван — тоже он);
    иначе — пусто."""
    adapter = ctx.telegram.adapter()
    if adapter.refused or not adapter.on:
        return ""
    got, number, _ = bot_memo(ctx)
    if not got:
        return ""
    if number and adapter.number and number != adapter.number:
        return ""
    return got


def bot_memo(ctx: Ctx) -> tuple[Print, int, bool]:
    """Памятка раздела `bot`, применённого с токеном: отпечаток, номер бота и ждёт ли событие о новом боте итога
    «принят». Памятки нет или не разобрана — пусто, 0, нет."""
    memo = ctx.store.doc().get("bot")
    if not isinstance(memo, dict):
        return "", 0, False
    got, number = memo.get("print"), memo.get("number")
    return (got if isinstance(got, str) else "",
            number if isinstance(number, int) and not isinstance(number, bool) else 0,
            memo.get("tell") is True)


def watch(ctx: Ctx) -> dict[str, WatchValue]:
    """Действующие значения настроек наблюдения шлюза (`doc.WATCH_KEYS`) — тем же видом, что в разделе."""
    out: dict[str, WatchValue] = {}
    for h in ctx.settings.values([Key(k) for k in WATCH_KEYS]):
        val = json.loads(h.value)
        if isinstance(val, (bool, int, str)):
            out[str(h.key)] = val
    return out


def uplink(ctx: Ctx) -> UplinkConf | None:
    """Стоящий аплинк (без строк политики) с ключами признания; нет — `None`. Служба хоста не ответила — отказ."""
    return ctx.host.uplink_conf()


def canon_uplink(text: str) -> str:
    """Конфиг аплинка к сравнению без ключей признания и строк политики; не разобрался — пусто."""
    try:
        return canonical(drop_keys(parse(text), POLICY_KEYS), "uplink") if text else ""
    except WgConfError:
        return ""


def device_pub(text: str) -> str:
    """Открытый ключ устройства из конфига аплинка; не разобрался — пусто."""
    try:
        return pubkey_of(parse(text).get("Interface", "PrivateKey"))
    except (WgConfError, ValueError):
        return ""


def peer_pub(text: str) -> str:
    try:
        return parse(text).get("Peer", "PublicKey")
    except WgConfError:
        return ""


def mine(ctx: Ctx, section: str) -> Print:
    """Отпечаток стоящего раздела с вопросом (администратор, аплинк). Хост — для аплинка."""
    if section == "admin":
        return prints.admin_print(admin_entries(ctx))
    if section == "uplink":
        up = uplink(ctx)
        return prints.uplink_print(up) if up is not None else ""
    return ""


def snapshot(ctx: Ctx, env: Env | None, plumbing: Plumbing) -> CfgPrints:
    """Поле `cfg` снимка: поколение последнего документа, применённого без отказов, и отпечатки разделов по
    стоящему. Раздел, который не прочитался (строки юнита `env` — `None`, обход не прочитал конфиг), не называется —
    «не знаю», а не «нет»."""
    doc = ctx.store.doc()
    gen = doc.get("gen")
    out: dict[SectionName, Print] = {}

    def put(section: SectionName, read: Callable[[], Print | None]) -> None:
        try:
            got = read()
        except (HostRefused, ApiError) as e:
            log.debug("шлюз: отпечаток раздела %s не снят: %s", section, e)
            return
        if got is not None:                               # `None` — не прочитан: раздел не называется
            out[section] = got

    put("server", lambda: prints.server_print(str(doc.get("server") or "")))
    put("env", lambda: None if env is None else prints.env_print(env_put(env)))
    put("link", lambda: plumbing.link_print)
    put("mail", lambda: prints.mail_print(mail_sec(ctx.mail.secret())))
    put("watch", lambda: prints.watch_print(watch(ctx)))
    put("admin", lambda: mine(ctx, "admin"))
    put("bot", lambda: bot_print(ctx))
    put("uplink", lambda: plumbing.uplink_print)
    return CfgPrints(gen=gen if isinstance(gen, int) and not isinstance(gen, bool) and gen >= 0 else 0,
                     prints={str(k): v for k, v in out.items()})


__all__ = ["POLICY_KEYS", "admin_entries", "bot_memo", "bot_print", "canon_uplink", "device_pub", "env_put", "mail_sec",
           "mine", "peer_pub", "snapshot", "uplink", "watch"]

"""_txn.py — транзакция env + link: юнит обвязки и конфиг линка одним шагом, проба, откат.

Подсети соседей и подсеть пользователей живут и в юните, и в AllowedIPs
конфига линка: применять их порознь значит снова получить «зелёная сверка
при неработающем доступе». Поэтому env и link — одна транзакция: юнит,
конфиг линка, реассерт, проба; отказ на любом шаге — юнит прежним
текстом, прежний конфиг линка, реассерт.
"""
from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any, Final

from awgbot.agent.gw._kit import Rec, log
from awgbot.common import wgconf
from awgbot.common.gwchan import gwcfg

if TYPE_CHECKING:
    from awgbot.agent.gw.cfg.ops import Cfg

PROBE_SECONDS: Final = 90          # после перезапуска линка — ждём свежий хендшейк столько
FRESH_SECONDS: Final = 60          # хендшейк моложе — линк жив


def env_changes(c: "Cfg", env: Rec) -> Rec:
    """Какие строки юнита отличаются от желаемых."""
    current = c.p.svc.env_current()
    return {k: env[k] for k in gwcfg.ENV_KEYS if env.get(k, "") != current.get(k, "")}


def link_changed(c: "Cfg", link_text: str) -> bool:
    return gwcfg.link_print(link_text) != gwcfg.link_print(c.p.svc.link_text())


def apply_env_link(c: "Cfg", env: Rec, link_text: str | None) -> Rec:
    """Применить проверенные env и (если прислан) конфиг линка одной
    транзакцией. Возвращает {"ok", "changed": [ключи документа и "link"],
    "error", "retry", "how"} — how: unchanged | syncconf | restarted."""
    s, g = c.p.svc, c.p.guard
    changes = env_changes(c, env)
    link_new = bool(link_text) and link_changed(c, link_text or "")
    changed = [k for k in gwcfg.ENV_KEYS if k in changes] + (["link"] if link_new else [])
    if not changed:
        return {"ok": True, "changed": [], "error": "", "retry": False, "how": "unchanged"}
    with c.p.host.apply_lock():
        if s.unit_settled(120) == "activating":
            return {"ok": False, "changed": changed, "error": s.busy_activating(), "retry": True, "how": ""}
        before_unit = None
        if changes:
            try:
                before_unit = g.unit_set_env(changes)
            except (OSError, g.error) as e:
                # занята или core не запущен — ничего не тронуто: документ придёт снова
                return {"ok": False, "changed": changed, "error": f"обвязка не переписана ({e})",
                        "retry": bool(getattr(e, "later", False)), "how": ""}
        how = "unchanged"
        prev_saved = False
        iface_nets = s.iface_nets()
        if link_new:
            try:
                prev = c.link_conf()
                if prev is not None:
                    # прежний конфиг — чистым текстом: установленный несёт пояснения из файла
                    # первого применения, а второй рубеж принимает только штамп
                    s.write_private(s.link_prev_path(),
                                    wgconf.render(prev, "link", stamp=prev.stamp or gwcfg.LINK_CONTRACT))
                    prev_saved = True
                conf = wgconf.parse(link_text or "")
                s.write_private(s.link_next_path(), wgconf.render(conf, "link", stamp=conf.stamp or gwcfg.LINK_CONTRACT))
            except (OSError, wgconf.WgConfError) as e:
                rollback(c, before_unit, False, iface_nets)
                return {"ok": False, "changed": changed, "error": f"конфиг линка не записан ({e})", "retry": False,
                        "how": ""}
            applied = g.link_apply(s.link_next_path(), iface_nets=iface_nets)
            ok, out = applied
            how = g.link_applied_how(applied) or ("syncconf" if ok else "")
            if not ok:
                log.warning("gateway: конфиг линка с сервера не применился: %s", out[-300:])
                rollback(c, before_unit, prev_saved, iface_nets)
                # обвязка занята чужим прогоном (core не дождался замка) или занят сам core (соединения,
                # исполнитель) — ничего не тронуто: документ придёт снова; прежде скрипт сам ждал соседа
                # до пяти минут. «Занято» называет код итога, а не слова вывода
                return {"ok": False, "changed": changed,
                        "error": "конфиг линка: " + (out.splitlines()[-1] if out else "скрипт отказал"),
                        "retry": g.is_busy(applied), "how": ""}
            if how == "restarted":
                # проба — сразу после перезапуска линка, до ожидания юнита: конфиг линка —
                # не юнит, и его откат не «рестарт поверх идущего задания»
                ok, err = probe_link(c)
                if not ok:
                    log.warning("gateway: линк на новом конфиге не поднялся (%s) — откатываю", err)
                    rollback(c, before_unit, prev_saved, iface_nets)
                    return {"ok": False, "changed": changed, "error": err, "retry": False, "how": how}
        s.reasserted(time.monotonic())
        asserted = g.reassert()
        ok, err = asserted
        if not ok and g.is_timeout(asserted):
            log.warning("gateway: конфигурация с сервера применяется дольше обычного: %s", err)
            state = s.unit_settled(300)
            if state == "activating":
                return {"ok": False, "changed": changed, "error": s.still_applying(), "retry": True, "how": how}
            ok = state == "active"
            err = err if not ok else ""
        if ok:
            s.invalidate_static()
            tidy(c)
            return {"ok": True, "changed": changed, "error": "", "retry": False, "how": how}
        log.warning("gateway: конфигурация с сервера не применилась (%s) — откатываю", err)
        rollback(c, before_unit, prev_saved, iface_nets)
        return {"ok": False, "changed": changed, "error": err or "обвязка не применилась", "retry": False, "how": how}


def probe_link(c: "Cfg") -> tuple[bool, str]:
    """После down/up линка — до PROBE_SECONDS ждём свежий хендшейк (позже
    момента применения): без него конфиг считается не поднявшимся."""
    deadline = time.monotonic() + PROBE_SECONDS
    while time.monotonic() < deadline:
        age = c.p.guard.handshake_age(c.p.host.link_if())
        if age is not None and age <= FRESH_SECONDS:
            return True, ""
        time.sleep(3)
    return False, f"линк не поднялся за {PROBE_SECONDS} с — вернул прежний конфиг"


def rollback(c: "Cfg", before_unit: Any, link_prev: bool, iface_nets: Any = ()) -> None:
    """Откат транзакции: сначала юнит прежним текстом (второй рубеж сверяет
    прежний конфиг линка с окружением юнита — оно обязано быть прежним),
    затем прежний конфиг линка, затем реассерт."""
    g = c.p.guard
    # каждый шаг — сам по себе: отказ первого (core занят) не должен оставить линк на новом,
    # не поднявшемся конфиге
    if before_unit is not None:
        try:
            g.unit_restore(before_unit)
        except (OSError, g.error) as e:
            log.warning("gateway: откат конфигурации: строки юнита не возвращены: %s", e)
    if link_prev:
        try:
            ok, out = g.link_apply(c.p.svc.link_prev_path(), iface_nets=iface_nets)
            if not ok:
                log.warning("gateway: прежний конфиг линка не вернулся: %s", out[-200:])
        except (OSError, g.error) as e:
            log.warning("gateway: откат конфигурации: прежний конфиг линка не возвращён: %s", e)
    if before_unit is not None or link_prev:
        try:
            g.reassert()
        except (OSError, g.error) as e:
            log.warning("gateway: откат конфигурации: обвязка не перевыставлена: %s", e)
    tidy(c)


def tidy(c: "Cfg") -> None:
    """Файлы транзакции (внутри ключ линка и PSK) после фиксации или отката не нужны."""
    for path in (c.p.svc.link_next_path(), c.p.svc.link_prev_path()):
        try:
            c.p.host.unlink(path)
        except OSError:
            pass

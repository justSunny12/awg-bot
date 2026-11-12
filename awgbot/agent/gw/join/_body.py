"""_body.py — сопряжение на агенте шлюза: подключение командой из бота сервера AWG.

`awg-bot join <токен>` поднимает линк по токену и кладёт файл сопряжения
(0600): id, слот, выпуск, срок, порт канала, состояние pairing | accepted |
linked | refused | done. Пока сопряжение не доведено и токена бота нет, агент
работает без Telegram: только клиент канала и применение документа. Ход и
код — в файле хода (JSON), его читает терминал.

Сессия сопряжения: hello{join, eph, host} → join_eph{eph} — у обеих сторон
один код; join_wrong{left}; join_refused{why} — сопряжение закрыто; join_ok{box}
— под ключом сопряжения описатель администратора сервера: он — администратор
шлюза в идентичности агента, основная привязка — ADMIN_ID в env агента. Затем смена ключей
`auto=join` без вопроса; на новых ключах — обвязка `--apply` (карантинная
таблица уходит), документ сервера довозит аплинк (правило `fresh`), токен бота
и остальное; раздел token перезапускает агента полным, и он ставит отметку
первого старта (отчёт «установлен» — от конца сопряжения).
"""
from __future__ import annotations

import base64
import time
from typing import TYPE_CHECKING, Any, cast

from awgbot.agent.gw._kit import Rec, log
from awgbot.agent.identity.model import BindingRef
from awgbot.agent.kernel import joinsas
from awgbot.common import idwire
from awgbot.common.gwchan import id1
from awgbot.common.gwchan.gwcfg.doc import CfgError
from awgbot.proto.errors import ApiError

if TYPE_CHECKING:
    from awgbot.agent.gw.join.ops import Join


def _b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _unb64u(text: str) -> bytes:
    s = str(text or "")
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


# ── файл хода и режим сопряжения ─────────────────────────────────────────────

def status(j: "Join", **fields: Any) -> None:
    """Ход для терминала (`awg-bot join`, `--status`) — целиком, атомарно."""
    st = j.p.svc.join_state()
    data = {"state": fields.pop("state", ""), "slot": st.get("slot"), "name": st.get("name", ""),
            "until": st.get("expires", ""), "at": int(time.time()), **fields}
    try:
        j.p.files.status_write(data)                  # в нём код — 0600
    except OSError as e:
        log.warning("gateway: ход сопряжения не записан: %s", e)


def pairing(j: "Join") -> bool:
    """hello несёт join: код не введён, или код верный, а линк ещё на ключах
    токена (обрыв между join_ok и link_go — сервер в такой сессии повторит
    join_ok и link_next тому же эфемерному ключу)."""
    st = j.p.svc.join_state()
    if st.get("state") == "pairing":
        return True
    if st.get("state") != "accepted":
        return False
    rk = j.p.svc.rekey_state()
    return not (rk is not None and rk.get("state") == "switched")


# ── сессия сопряжения ────────────────────────────────────────────────────────

def hello(j: "Join") -> Rec:
    """Поля hello сессии сопряжения (новая эфемерная пара на каждую сессию);
    не сопряжение — пусто."""
    st = j.p.svc.join_state()
    if not pairing(j) or not st.get("id"):
        return {}
    # пара — на всё сопряжение до линка на постоянных ключах (файл 0600):
    # после верного кода сервер ведёт сессию только с тем эфемерным
    # ключом, чей код ввели
    try:
        priv = bytes.fromhex(str(st.get("eph_priv") or ""))
    except ValueError:
        priv = b""
    if len(priv) != 32:
        priv, _pub = joinsas.new_pair()
        st["eph_priv"] = priv.hex()
        j.p.svc.join_save(st)
    from nacl.public import PrivateKey
    pub = bytes(PrivateKey(priv).public_key)
    j.p.session.eph_put((priv, pub))
    host = j.p.files.hostname().split(".")[0][:63]
    out = {"join": st["id"], "eph": _b64u(pub)}
    if host and all(c.isalnum() or c in ".-" for c in host):
        out["host"] = host
    return out


def eph_in(j: "Join", msg: Rec) -> str:
    """join_eph: код подтверждения на экран терминала. Возвращает код."""
    st = j.p.svc.join_state()
    pair = j.p.session.eph()
    if not pair or not st.get("id"):
        return ""
    try:
        srv = _unb64u(str(msg.get("eph") or ""))
        k = joinsas.shared(pair[0], srv)
    except (ValueError, TypeError):
        return ""
    code = joinsas.code(st["id"], int(st.get("slot") or msg.get("slot") or 0), pair[1], srv, k)
    j.p.session.kp_put(joinsas.pair_key(st["id"], k))
    name = str(msg.get("slot_name") or "")[:64]
    if name and name != st.get("name"):
        st["name"] = name
        j.p.svc.join_save(st)
    if msg.get("accepted"):
        status(j, state="accepted")                   # код уже верный — ждём ключи
    else:
        status(j, state="code", code=joinsas.show(code))
    return code


def next_open(j: "Join", msg: Rec) -> Rec:
    """link_next сессии сопряжения: конфиг новых ключей — под ключом
    сопряжения (box); расшифровать. Не расшифровалось или ключа нет —
    без conf (проверка откажет)."""
    kp = j.p.session.kp()
    if not kp:
        return {k: v for k, v in msg.items() if k != "box"}
    try:
        data = joinsas.unseal(kp, str(msg.get("box") or ""))
    except ValueError:
        log.warning("gateway: новые ключи линка в сессии сопряжения не расшифровались")
        return {k: v for k, v in msg.items() if k != "box"}
    return {**{k: v for k, v in msg.items() if k != "box"}, "conf": str(data.get("conf") or "")}


def wrong_in(j: "Join", msg: Rec) -> None:
    try:
        left = max(0, int(msg.get("left") or 0))
    except (TypeError, ValueError):
        left = 0
    cur = j.p.files.status_read()
    status(j, state="wrong", left=left, code=cur.get("code", ""))


def refused_in(j: "Join", msg: Rec) -> None:
    why = "".join(c for c in str(msg.get("why") or "") if c.isalnum())[:16] or "gone"
    st = j.p.svc.join_state()
    if st:
        st["state"] = "refused"
        st["why"] = why
        st.pop("eph_priv", None)                      # пара отслужила — закрытый ключ прочь
        j.p.svc.join_save(st)
    j.p.session.drop()
    status(j, state="refused", why=why)
    log.info("gateway: сервер AWG закрыл сопряжение (%s)", why)


def ok_in(j: "Join", msg: Rec) -> bool:
    """join_ok: под ключом сопряжения — описатель администратора сервера, его
    адаптеры, слот и имя слота. Описатель применяется сразу — сопряжение и есть
    момент доверия (команду на шлюзе запустил root, код ввёл администратор
    сервера): его привязки Telegram и терминал шлюза — участнику-администратору,
    строка ADMIN_ID env агента — основная привязка (привязок нет — строки нет,
    сопряжение идёт дальше). Тело прежней формы (номер администратора) — не
    принимается, как нерасшифрованное."""
    kp = j.p.session.kp()
    st = j.p.svc.join_state()
    if st.get("state") == "accepted":
        return True                                   # повтор после обрыва: секреты уже записаны
    if not kp or st.get("state") != "pairing":
        return False
    try:
        raw = joinsas.unseal(kp, str(msg.get("box") or ""))
    except (ValueError, TypeError):
        log.warning("gateway: секреты сопряжения не расшифровались")
        return False
    try:
        box = id1.check_join_box(raw)
    except CfgError as e:
        log.warning("gateway: ответ сопряжения не той формы (%s) — сервер AWG прежнего выпуска?", e)
        return False
    if j.identity is None:
        log.warning("gateway: администратора назвать некуда — сборка без идентичности")
        return False
    admin = cast(list[dict[str, str]], box["admin"])
    refs = [BindingRef(provider=idwire.PROVIDER, subject=e["s"], label="", handle=e.get("h", "")) for e in admin]
    try:
        named = j.identity.admin_put(refs + [BindingRef(provider="cli", subject="root", label="", handle="")])
    except ApiError as e:
        log.warning("gateway: администратор шлюза не назван: %s", e.data.get("why") or e.name)
        return False
    main = next((b.subject for b in named.bindings if b.provider == idwire.PROVIDER), "")
    try:
        j.p.svc.env_set("ADMIN_ID", str(main) if main else None)
    except OSError as e:
        log.warning("gateway: ADMIN_ID не записан: %s", e)
        return False
    adapters = cast(list[dict[str, str]], box["server_adapters"])
    st.update(state="accepted", server_bot=str(adapters[0]["handle"] if adapters else "")[:64],
              name=str(box["name"] or st.get("name") or "")[:64])
    j.p.svc.join_save(st)
    status(j, state="accepted")
    log.info("gateway: код подтверждён сервером AWG — жду постоянные ключи линка")
    return True


# ── конец сопряжения ─────────────────────────────────────────────────────────

def linked(j: "Join") -> None:
    """Линк на постоянных ключах (смена ключей после кода закреплена):
    обвязка полным прогоном — карантинная таблица уходит, появляется юнит,
    строки которого дальше ведёт документ сервера."""
    st = j.p.svc.join_state()
    if st.get("state") != "accepted":
        return
    ok, out = j.p.files.join_finish(st.get("channel_port") or 0)
    if not ok:
        log.warning("gateway: обвязка после сопряжения не применилась: %s", out[-300:])
    st.pop("eph_priv", None)                          # линк на постоянных ключах — пара отслужила
    st["state"] = "linked"
    j.p.svc.join_save(st)
    status(j, state="linked")
    if j.p.files.bot_token():
        # агент полный (стоял раньше, подключён заново): токен бота у него уже есть —
        # конец сопряжения здесь, не ждём раздела token (тот же бот — раздела
        # нет вовсе: отпечатки совпадают)
        finish_start(j, j.p.svc.bot_username())


def doc_applied(j: "Join") -> bool:
    """Первый документ сервера новой формы применён (env, link) на постоянных ключах:
    сопряжение доведено — токен бота для этого не нужен (шлюз может быть и без бота).
    Отметка `doc` в файле сопряжения говорит входу процесса, что режим сопряжения
    кончился; конец сопряжения (отметка первого старта, join_done серверу) ставит
    полный старт агента, как и с токеном. True — агенту нужен перезапуск полным."""
    st = j.p.svc.join_state()
    if st.get("state") != "linked":
        return False
    if not st.get("doc"):
        st["doc"] = 1
        j.p.svc.join_save(st)
        log.info("gateway: первый документ сервера AWG применён — сопряжение доведено, агент перезапустится полным")
    return True


def finish_start(j: "Join", bot_username: str = "") -> bool:
    """Полный старт агента после сопряжения (токен приехал): отметка первого
    старта — отсюда, а не от первого запуска процесса (отчёт «установлен»);
    файл сопряжения — прочь. True — это был конец сопряжения."""
    st = j.p.svc.join_state()
    if st.get("state") not in ("accepted", "linked"):
        return False
    j.p.svc.first_start_note(True)
    # итог сопряжения сервер узнаёт своим словом join_done (и у агента,
    # стоявшего раньше, — отметка первого старта у него давняя): обычное
    # «установлен» не нужно — второго «настроен» администратор не получит
    j.p.svc.installed_report_done()
    j.p.svc.token_note_clear()                        # «бот на новом токене» новому шлюзу ни к чему
    st["state"] = "done"
    j.p.svc.join_save(st)
    # без токена — шлюз без бота: терминалу (`awg-bot join`) — итог без чата бота
    extra = {} if j.p.files.bot_token() else {"nobot": True}
    status(j, state="done", bot=bot_username, name=st.get("name", ""), **extra)
    return True


def done_sent(j: "Join") -> None:
    """Сервер принял join_done — файл сопряжения больше не нужен."""
    try:
        j.p.files.remove()
    except OSError:
        pass

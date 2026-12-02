"""session.py — сессия сопряжения: поля приветствия, код, отказ, секреты под ключом сопряжения, ящик новых ключей.

`hello{join, eph, host}` → `join_eph{eph, slot, slot_name, until, accepted?}` — у обеих сторон один код (`wire/sas`),
он живёт, пока жива сессия; `join_wrong{left}`; `join_refused{why}` — сопряжение закрыто, шлюз больше не стучится
до новой команды; `join_ok{box}` — под ключом сопряжения описатель администратора сервера: он становится
администратором шлюза сразу (команду на шлюзе запустил root, код ввёл администратор сервера — сопряжение и есть
момент доверия). Затем смена ключей `auto = join` без вопроса (`gw.rekey`; конфиг новых ключей — тоже под ключом
сопряжения, его открывает `open`).

Приветствие несёт поля сопряжения, пока код не введён, и после верного кода, пока линк ещё на ключах токена (обрыв
между `join_ok` и `link_go` — сервер в такой сессии повторит `join_ok` и `link_next` тому же эфемерному ключу). После
переключения (`gw.rekey` в `switched`) и с фазы `keyed` — нет: сервер уже на постоянных ключах, приветствие с
номером заявки он счёл бы чужим.

Фаза `keyed` — факт, а не вывод по часам: её пишет порт `JoinSide.fixed()` в транзакции, где `gw.rekey` снимает
закреплённый переход. Фиксация, пришедшая не в `accepted` (новая команда уже идёт, сопряжение кончено), — строка
журнала: чужой переход фазу этого сопряжения не двигает.
"""
from __future__ import annotations

from typing import Mapping

from awgbot.agent.gw.join.ctx import Ctx, log
from awgbot.agent.gw.join.store import Rec
from awgbot.agent.identity.model import BindingRef
from awgbot.agent.wire import envelope, ident, sas
from awgbot.agent.wire.gwchan.check import CfgRefused, check_join_box
from awgbot.agent.wire.gwchan.doc import LinkConf
from awgbot.agent.wire.gwchan.kinds import Body, HelloPart, Json
from awgbot.proto.errors import ApiError

HOST_MAX = 63


def fixed(ctx: Ctx) -> None:
    """Порт `gw.rekey.JoinSide.fixed`: зовётся в транзакции снятия перехода (см. шапку). Эфемерная пара отслужила:
    сервер ведёт сессии на постоянных ключах. Запись — в транзакции вызывающего: её откат откатывает и фазу."""
    with ctx.lock:
        st = ctx.store.join()
        if st.get("phase") != "accepted":
            log.info("gateway: смена ключей закреплена вне сопряжения (фаза %s) — фаза не меняется",
                     st.get("phase") or "нет")
            return
        rec: Rec = {k: v for k, v in st.items() if k not in ("eph_priv", "eph_pub")}
        rec["phase"] = "keyed"
        with ctx.store.tx():
            ctx.store.join_put(rec)
    log.info("gateway: линк на постоянных ключах — ставлю полную обвязку")


def pairing(ctx: Ctx, st: Rec) -> bool:
    """Приветствие несёт поля сопряжения (см. шапку)."""
    phase = st.get("phase")
    if phase == "pairing":
        return True
    if phase != "accepted":
        return False
    try:
        rk = ctx.rekey.state()
    except Exception as e:                                # noqa: BLE001 — не узнать: по записи сопряжения
        log.info("gateway: смена ключей не прочитана: %s", e)
        return True
    return rk is None or rk.phase != "switched"


def _pair(ctx: Ctx, st: Rec) -> tuple[bytes, bytes]:
    """Эфемерная пара сопряжения — из записи; нет или не по форме — новая (и в запись)."""
    try:
        priv, pub = bytes.fromhex(str(st.get("eph_priv") or "")), bytes.fromhex(str(st.get("eph_pub") or ""))
    except ValueError:
        priv = pub = b""
    if len(priv) == 32 and len(pub) == 32:
        return priv, pub
    priv, pub = sas.new_pair()
    with ctx.store.tx():
        ctx.store.join_put({**st, "eph_priv": priv.hex(), "eph_pub": pub.hex()})
    return priv, pub


def hello(ctx: Ctx) -> Mapping[HelloPart, Json]:
    with ctx.lock:
        st = ctx.store.join()
        if not st.get("id") or not pairing(ctx, st):
            return {}
        pair = _pair(ctx, st)
        ctx.live.eph = pair
    out: dict[HelloPart, Json] = {"join": str(st["id"]), "eph": envelope.b64u(pair[1])}
    host = str(ctx.hostname() or "").split(".")[0][:HOST_MAX]
    if host and all(c.isalnum() or c == "-" for c in host) and host.isascii():
        out["host"] = host
    return out


def eph_in(ctx: Ctx, body: Body) -> None:
    """`join_eph`: код подтверждения — на экран терминала (ход), ключ ящика — в память сессии."""
    with ctx.lock:
        st = ctx.store.join()
        pair = ctx.live.eph
        if pair is None or not st.get("id"):
            return
        try:
            srv = envelope.unb64u(str(body.get("eph") or ""))
            k = sas.shared(pair[0], srv)
        except ValueError:
            log.warning("gateway: ключ сервера в сессии сопряжения не по форме")
            return
        jid = str(st["id"])
        slot = st.get("slot") or body.get("slot") or 0
        code = sas.code(jid, int(str(slot)), pair[1], srv, k)
        ctx.live.kp = sas.pair_key(jid, k)
        name = str(body.get("slot_name") or "")[:64]
        if name and name != st.get("name"):
            with ctx.store.tx():
                ctx.store.join_put({**st, "name": name})
        if body.get("accepted"):
            ctx.live.code = ""                            # код уже верный — ждём ключи
        else:
            ctx.live.code = sas.show(code)
    log.info("gateway: сервер AWG ответил на сопряжение%s", " — код уже подтверждён" if body.get("accepted") else
             " — код на экране терминала")


def wrong_in(ctx: Ctx, body: Body) -> None:
    left = body.get("left")
    ctx.live.left = max(0, left) if isinstance(left, int) and not isinstance(left, bool) else 0
    log.info("gateway: код введён на сервере AWG неверно — осталось попыток: %s", ctx.live.left)


def refused_in(ctx: Ctx, body: Body) -> None:
    """`join_refused`: сопряжение закрыто — пара отслужила, подключения остановлены до новой команды."""
    why = "".join(c for c in str(body.get("why") or "") if c.isalnum() or c == "_")[:16] or "gone"
    with ctx.lock:
        st = ctx.store.join()
        if not st.get("id"):
            return
        rec = {k: v for k, v in st.items() if k not in ("eph_priv", "eph_pub")}
        rec.update(phase="refused", why="refused", refused_why=why)
        with ctx.store.tx():
            ctx.store.join_put(rec)
        ctx.live.reset()
        ctx.channel.hold(True)
    log.info("gateway: сервер AWG закрыл сопряжение (%s) — жду новую команду подключения", why)


def ok_in(ctx: Ctx, body: Body) -> None:
    """`join_ok`: описатель администратора сервера — администратор шлюза сразу (привязки Telegram описателя;
    терминал шлюза у администратора остаётся — правило `identity.admin_put`); имя слота. Повтор после обрыва —
    секреты уже приняты."""
    with ctx.lock:
        st = ctx.store.join()
        kp = ctx.live.kp
        if st.get("phase") == "accepted" or kp is None or st.get("phase") != "pairing":
            return
        try:
            box = check_join_box(sas.unseal(kp, str(body.get("box") or "")))
        except sas.SealError:
            log.warning("gateway: секреты сопряжения не расшифровались")
            return
        except CfgRefused as e:
            log.warning("gateway: ответ сопряжения не той формы (%s)", e.code)
            return
        refs: list[BindingRef] = []
        admin = box.get("admin")
        for entry in admin if isinstance(admin, list) else []:
            if isinstance(entry, dict):
                refs.append(BindingRef(provider=ident.PROVIDER, subject=str(entry.get("s") or ""), label="",
                                       handle=str(entry.get("h") or "")))
        try:
            ctx.identity.admin_put(refs)                  # терминал шлюза (`cli:root`) `identity` оставляет сам
        except ApiError as e:
            log.warning("gateway: администратор шлюза не назван: %s", e.data.get("why") or e.name)
            return
        with ctx.store.tx():
            ctx.store.join_put({**st, "phase": "accepted", "name": str(box.get("name") or st.get("name") or "")[:64]})
        ctx.live.code = ""
    log.info("gateway: код подтверждён сервером AWG — жду постоянные ключи линка")


def open_box(ctx: Ctx, box: str) -> LinkConf | None:
    """Порт `gw.rekey.JoinSide`: конфиг новых ключей из ящика под ключом сопряжения; не открылся, ключа нет или фаза
    не `accepted` — `None`. Ключ ящика живёт с `join_eph`, а фаза `accepted` пишется только после того, как
    администратор шлюза назван: отказ `admin_put` оставляет фазу `pairing`, и смена ключей без подтверждённого кода
    не начинается (серверу — отказ ящика, `gw.rekey`)."""
    with ctx.lock:
        kp = ctx.live.kp
        phase = ctx.store.join().get("phase")
        if phase != "accepted":
            # своя строка: сторона смены ключей скажет только «ящик не принят», а причина — здесь
            log.warning("gateway: код на шлюзе не подтверждён (фаза %s) — смена ключей не начата", phase or "нет")
            return None
        if kp is None:
            return None
    try:
        data = sas.unseal(kp, box)
    except sas.SealError:
        return None
    text = data.get("conf")
    return LinkConf(conf=text) if isinstance(text, str) and text else None


def done_ok(ctx: Ctx, body: Body) -> None:
    """`join_done_ok`: сервер принял конец сопряжения — `join_done` больше не шлётся, эфемерная пара прочь. Ход
    `done` остаётся видным терминалу (он опрашивает ход до конца и не должен увидеть «подключения нет» вместо
    «готово»); запись сменит следующая команда подключения.

    Сопряжение кончилось в этой сессии — её привет шёл без полей копии настроек, а новой сессии сама по себе никто
    не откроет: канал переподключается (после записи `acked`; ответ на документ к этому моменту уже ушёл — слова
    сессии идут по порядку), и новая сессия приходит с полями копии."""
    with ctx.lock:
        st = ctx.store.join()
        if not st.get("id") or str(body.get("id") or "") != st.get("id") or st.get("phase") != "done":
            return
        rec: Rec = {k: v for k, v in st.items() if k not in ("eph_priv", "eph_pub")}
        rec["acked"] = True
        with ctx.store.tx():
            ctx.store.join_put(rec)
        ctx.live.reset()
        again, ctx.live.ended_here = ctx.live.ended_here, False
    log.info("gateway: сервер AWG принял конец сопряжения")
    if again:
        log.info("gateway: копией настроек обмениваемся с новой сессии — переподключаюсь")
        try:
            ctx.channel.reconnect()
        except Exception as e:                            # noqa: BLE001 — обменяется после ближайшего обрыва
            log.warning("gateway: переподключение канала после сопряжения не запрошено: %s", e)


__all__ = ["done_ok", "eph_in", "fixed", "hello", "ok_in", "open_box", "pairing", "refused_in", "wrong_in"]

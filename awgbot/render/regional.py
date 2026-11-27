"""regional.py — тексты событий РФ-доступа (маршрутизации через шлюзы): шлюз
лёг, ожил, переключён, резервный шлюз, источники списков, обвязка на сервере,
выдача и отзыв доступа владельцу и держателям его устройств.

Слова те же, что у прежних функций текста (`agent/routing/_texts`,
`render/routing`): там они теперь берутся отсюда. Имя шлюза — меткой ссылки на
карточку слота (у слота без карточки — «шлюзы второго сервера», запасной зоны —
интерфейс ставит текст); в событии имя слота — как на экранах: имя и подпись.
"""
from __future__ import annotations

from typing import Any, Final, Sequence

from awgbot.proto import events as ev
from awgbot.render import routing as _access
from awgbot.render.events import Shown, ref, template
from awgbot.render.words import entity, esc_blank as esc, esc_q, items, os_line, text

# вердикт замера «шлюз отвечает, наружу не пройти» — слово фасада зондов
PROBE_NO_PATH: Final = "path"
CARD: Final = "в карточке шлюза"


def _e(s: Any) -> str:
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


INFRA_BAD: Final = (
    "🚨 РФ-доступ не работает:\n<code>{err}</code>\n\n"
    "Если речь о <code>dnsmasq</code> — у пользователей сейчас нет DNS вообще, и выглядит это как "
    "«интернет работает через раз»: уже отрезолвленное ходит, новое — нет. "
    "Проверь <code>systemctl status dnsmasq</code> и "
    "<code>/etc/dnsmasq.d/awgbot-routing.conf</code>")
INFRA_OK: Final = "🟢 РФ-доступ снова работает"
SRC_STALE: Final = (
    "⚠️ Источник списков маршрутизации замолчал:\n<code>{url}</code>\n\n"
    "Раньше он отдавал {n} записей, сейчас отвечает пустым. Прежний список "
    "продолжает работать, но обновляться перестал: новые заблокированные ресурсы "
    "в него уже не попадут. Проверь, не переехал ли файл")
SRC_DOWN: Final = (
    "⚠️ Источник списков маршрутизации не отвечает:\n<code>{url}</code>\n\n"
    "{err}"
    "Так ответили все {tries} попытки подряд. Файл может быть цел — до него не "
    "дошли мы. Прежний список продолжает работать, но обновляться перестал: "
    "новые заблокированные ресурсы в него уже не попадут. Лимит запросов и "
    "таймаут обычно проходят сами; скажу, когда источник ответит снова")
SRC_GONE: Final = (
    "⚠️ Источника списков маршрутизации нет по адресу:\n<code>{url}</code>\n\n"
    "{err}"
    "Так ответили все {tries} попытки подряд — файл переехал или удалён, само "
    "это не пройдёт. Прежний список продолжает работать, но обновляться "
    "перестал: новые заблокированные ресурсы в него уже не попадут. Новый адрес "
    "прописывается в <code>app.routing.lists_home_urls</code>")
SRC_OK: Final = (
    "🟢 Источник списков маршрутизации снова отдаёт данные:\n<code>{url}</code>\n\n"
    "Записей в ответе: {n}. Списки опять обновляются")


def effect_line() -> str:
    """Что именно почувствуют пользователи, пока маркировка снята.

    Отказ мягкий: через шлюз идут только российские сервисы, всё прочее и так
    шло мимо. Раньше, в упразднённой обратной модели, тот же отвал означал
    «у людей пропал интернет» — и текст был другой.
    """
    return ("РФ-доступ недоступен: российские сервисы временно "
            "открываются с зарубежного адреса и могут ругаться. Всё остальное и так "
            "шло мимо шлюза — на него это не влияет")


def no_backup_why(code: str, peer: str) -> str:
    """Почему запасного РФ-доступа нет (`routing.model.NoBackupCode`) словами; имя второго сервера — в
    кавычках; кода нет — пусто."""
    if not code:
        return ""
    words = {"off": "его администратор выключил «Шлюзы для резерва»", "no_gw": f"у «{peer}» нет шлюзов",
             "rt_off": f"у «{peer}» не задействован РФ-доступ", "down": f"шлюз «{peer}» сейчас не отвечает",
             "peer": f"«{peer}» сам ходит в РФ через шлюзы этого сервера"}
    return words.get(code, f"«{peer}» пока не ответил")


def rfpeer_tail(peer: str, why: str) -> str:
    """Почему запасного РФ-доступа через второй сервер нет (пара есть, согласия нет).
    Строка эффекта перед хвостом — в середине сообщения, с точкой (правило многострочных:
    без точки только заголовки); без хвоста она последняя — без точки."""
    if not why:
        return ""
    return f".\nЗапасного РФ-доступа через шлюзы «{esc(peer)}» нет: {esc(why)}"


def standby_also_down(links: Sequence[str]) -> str:
    return f"Резервный {', '.join(links)} тоже не отвечает."


def gw_down(link: str | None, *, virtual_name: str | None = None, also: Sequence[str] = (), peer: str = "",
            peer_why: str = "") -> str:
    """Активный шлюз не отвечает. `link` — его имя готовой разметкой (`None` — не
    назван); `virtual_name` — имя слота без карточки («шлюзы «Beta»»): тогда «не
    отвечают»; `also` — резервные, которые тоже лежат: их строка идёт сразу за
    первой фразой, до объяснения эффекта."""
    tail = (" " + standby_also_down(also)) if also else ""
    if virtual_name is not None:
        head = f"🔴 {virtual_name[:1].upper() + virtual_name[1:]} не отвечают.{tail}\n"   # «Шлюзы «Beta» не отвечают»
    else:
        who = f" {link}" if link is not None else ""
        head = f"🔴 Шлюз{who} не отвечает.{tail}\n"
    return head + effect_line() + rfpeer_tail(peer, peer_why)


def gw_no_path(link: str | None, *, also: Sequence[str] = (), peer: str = "", peer_why: str = "") -> str:
    who = f" {link}" if link is not None else ""
    tail = (" " + standby_also_down(also)) if also else ""
    return (f"🔴 Шлюз{who} отвечает, но интернета за ним нет "
            f"— проверь аплинк и NAT на самом шлюзе.{tail}\n" + effect_line() + rfpeer_tail(peer, peer_why))


def gw_line(link: str | None, *, also: Sequence[str] = (), peer: str = "", peer_why: str = "") -> str:
    """Несущий трафик шлюз стал другой линии выпусков, живого пригодного нет — маркировка погашена.
    `also` — прочие слоты чужой линии."""
    who = f" {link}" if link is not None else ""
    tail = (f" Резервный {', '.join(also)} тоже на выпуске другой линии.") if also else ""
    return (f"🔴 Шлюз{who} — на выпуске другой линии, трафик через него не идёт.{tail}\n" + effect_line()
            + rfpeer_tail(peer, peer_why))


def gw_up(link: str | None) -> str:
    who = f" {link}" if link is not None else ""
    return f"🟢 Шлюз{who} снова в строю"


def switched(prev_link: str | None, new_link: str, new_name: str, prev_name: str | None, card: str,
             no_path: bool) -> str:
    """Трафик переключён на `new`; `prev` не назван — «прежний»; `card` — «в карточке
    шлюза» ссылкой на карточку нового."""
    head = (f"🔁 Шлюз переключён: {prev_link if prev_link is not None else 'прежний'} не отвечает, "
            f"трафик идёт через {new_link}.\n\n"
            "Исходящий адрес у пользователей сменился — российские приложения могут "
            f"попросить войти заново. Останусь на {new_name} и после того, как "
            f"{prev_name if prev_name is not None else 'прежний'} оживёт; вернуть трафик "
            f"обратно можно {card}.")
    if no_path:
        head += "\n\nТуннель до него жив — проверь аплинк и NAT на самом шлюзе"
    return head


def switch_refused(link: str, mins: int, card: str) -> str:
    return (f"🔴 {link} перестал отвечать через {mins} мин после "
            "переключения на него. Второе переключение подряд не делаю: проблема выглядит "
            "системной. " + effect_line()
            + f"\n\nПереключить принудительно можно {card}")


def standby_down(link: str, mins: int, active_name: str | None) -> str:
    via = f"трафик идёт через {active_name}" if active_name is not None else "трафик не затронут"
    return (f"⚠️ Резервный шлюз {link} не отвечает уже {mins} мин — "
            f"резерва сейчас нет. Пользователи не затронуты: {via}")


def standby_up(link: str, active_name: str | None) -> str:
    via = f". Трафик идёт через {active_name}" if active_name is not None else ""
    return f"🟢 Резервный шлюз {link} снова отвечает — остаётся в резерве{via}"


# ── шаблоны: шлюзы РФ-доступа ────────────────────────────────────────────────

def _link(value: Any) -> str:
    slot, name = entity(value)
    return ref("slot", slot, esc(name))


def _name(value: Any) -> str:
    return esc(entity(value)[1])


def _card(value: Any) -> str:
    return ref("slot", entity(value)[0], CARD)


def _maybe(s: Shown, field: str) -> Any:
    value = s.get(field)
    return value if isinstance(value, dict) else None


def _named(value: Any) -> str | None:
    """Активный шлюз ссылкой; слота нет (номер 0 — обвязка без строки слота) — шлюз не назван."""
    return _link(value) if entity(value)[0] else None


def _why(s: Shown) -> str:
    return no_backup_why(text(s, "backup_why"), text(s, "peer"))


@template(ev.evt_regionalRouting_unavailable, variants=["gateway_down"])
def _down(s: Shown) -> str:
    slot = s.get("slot")
    return gw_down(_named(slot), virtual_name=_name(slot) if s.get("spare") else None,
                   also=[_link(g) for g in items(s, "also")], peer=text(s, "peer"), peer_why=_why(s))


@template(ev.evt_regionalRouting_unavailable, variants=["no_path"])
def _no_path(s: Shown) -> str:
    return gw_no_path(_named(s.get("slot")), also=[_link(g) for g in items(s, "also")], peer=text(s, "peer"),
                      peer_why=_why(s))


@template(ev.evt_regionalRouting_unavailable, variants=["line"])
def _line(s: Shown) -> str:
    return gw_line(_named(s.get("slot")), also=[_link(g) for g in items(s, "also")], peer=text(s, "peer"),
                   peer_why=_why(s))


@template(ev.evt_regionalRouting_unavailable, variants=["switch_refused"])
def _refused(s: Shown) -> str:
    minutes = s.get("minutes")
    return switch_refused(_link(s.get("slot")), int(minutes) if isinstance(minutes, int) else 1, _card(s.get("slot")))


@template(ev.evt_regionalRouting_restored, variants=["gateway_up"])
def _up(s: Shown) -> str:
    return gw_up(_named(s.get("slot")))


@template(ev.evt_regionalRouting_gateway_switched)
def _switched(s: Shown) -> str:
    prev, new = _maybe(s, "from"), s.get("to")
    return switched(_link(prev) if prev is not None else None, _link(new), _name(new),
                    _name(prev) if prev is not None else None, _card(new), text(s, "reason") == PROBE_NO_PATH)


@template(ev.evt_regionalRouting_standby_down)
def _standby_down(s: Shown) -> str:
    window = s.get("window")
    active = _maybe(s, "active")
    return standby_down(_link(s.get("slot")), max(1, int(window) // 60 if isinstance(window, int) else 0),
                        _name(active) if active is not None else None)


@template(ev.evt_regionalRouting_standby_up)
def _standby_up(s: Shown) -> str:
    active = _maybe(s, "active")
    return standby_up(_link(s.get("slot")), _name(active) if active is not None else None)


# ── шаблоны: обвязка и источники списков ─────────────────────────────────────

@template(ev.evt_regionalRouting_apply_failed)
def _apply_failed(s: Shown) -> str:
    return INFRA_BAD.format(err=_e(text(s, "reason")))


@template(ev.evt_regionalRouting_apply_restored)
def _apply_restored(s: Shown) -> str:
    return INFRA_OK


def _count(s: Shown) -> str:
    value = s.get("count")
    return str(value) if isinstance(value, int) else "?"


def _err(s: Shown) -> str:
    """Текст системы отдельной строкой и пустая строка за ней; текста нет — абзаца нет."""
    line = os_line(s)
    return line + "\n\n" if line else ""


@template(ev.evt_regionalRouting_lists_source_restored)
def _src_ok(s: Shown) -> str:
    return SRC_OK.format(url=_e(text(s, "url")), n=_count(s))


@template(ev.evt_regionalRouting_lists_update_failed, variants=["down"])
def _src_down(s: Shown) -> str:
    return SRC_DOWN.format(url=_e(text(s, "url")), err=_err(s), tries=s.get("tries", "?"))


@template(ev.evt_regionalRouting_lists_update_failed, variants=["gone"])
def _src_gone(s: Shown) -> str:
    return SRC_GONE.format(url=_e(text(s, "url")), err=_err(s), tries=s.get("tries", "?"))


@template(ev.evt_regionalRouting_lists_update_failed, variants=["empty"])
def _src_stale(s: Shown) -> str:
    return SRC_STALE.format(url=_e(text(s, "url")), n=_count(s))


# ── шаблоны: доступ выдан и отозван ──────────────────────────────────────────

def _donor(s: Shown) -> str:
    """Владелец устройств — ссылкой на человека (имя его Telegram-аккаунта из `owner`, пока нет —
    профильное)."""
    ident, name = entity(s.get("profile"))
    return ref("profile_tg", ident, esc_q(entity(s.get("owner"))[1] or name or "профиль"))


@template(ev.evt_regionalRouting_access_granted, roles=["user"])
def _granted(s: Shown) -> str:
    return _access.GRANTED_NOTICE


@template(ev.evt_regionalRouting_access_granted, roles=["holder"])
def _granted_holder(s: Shown) -> str:
    return _access.granted_holder(_donor(s))


@template(ev.evt_regionalRouting_access_revoked, roles=["user"])
def _revoked(s: Shown) -> str:
    return _access.REVOKED_NOTICE


@template(ev.evt_regionalRouting_access_revoked, roles=["holder"])
def _revoked_holder(s: Shown) -> str:
    return _access.revoked_holder(_donor(s))

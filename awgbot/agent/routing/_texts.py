"""_texts.py — тексты уведомлений маршрутизации: шлюз лёг, ожил, переключён, резерв,
источники списков, реконсиляция.

Имена слотов — готовой разметкой от модуля слотов (ссылка на карточку и
экранированное имя); подстановки из базы и хоста экранируются здесь.
"""
from __future__ import annotations

import html
from typing import TYPE_CHECKING, Any, Sequence

if TYPE_CHECKING:
    from awgbot.agent.routing.ops import Routing


def _e(s: Any) -> str:
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


_TXT_RT_INFRA_BAD = (
    "🚨 РФ-доступ не работает:\n<code>{err}</code>\n\n"
    "Если речь о <code>dnsmasq</code> — у пользователей сейчас нет DNS вообще, и выглядит это как "
    "«интернет работает через раз»: уже отрезолвленное ходит, новое — нет. "
    "Проверь <code>systemctl status dnsmasq</code> и "
    "<code>/etc/dnsmasq.d/awgbot-routing.conf</code>")
_TXT_RT_INFRA_OK = "🟢 РФ-доступ снова работает"
_TXT_RT_SRC_STALE = (
    "⚠️ Источник списков маршрутизации замолчал:\n<code>{url}</code>\n\n"
    "Раньше он отдавал {n} записей, сейчас отвечает пустым. Прежний список "
    "продолжает работать, но обновляться перестал: новые заблокированные ресурсы "
    "в него уже не попадут. Проверь, не переехал ли файл")
_TXT_RT_SRC_DOWN = (
    "⚠️ Источник списков маршрутизации не отвечает:\n<code>{url}</code>\n\n"
    "<code>{err}</code>\n\n"
    "Так ответили все {tries} попытки подряд. Файл может быть цел — до него не "
    "дошли мы. Прежний список продолжает работать, но обновляться перестал: "
    "новые заблокированные ресурсы в него уже не попадут. Лимит запросов и "
    "таймаут обычно проходят сами; скажу, когда источник ответит снова")
_TXT_RT_SRC_GONE = (
    "⚠️ Источника списков маршрутизации нет по адресу:\n<code>{url}</code>\n\n"
    "<code>{err}</code>\n\n"
    "Так ответили все {tries} попытки подряд — файл переехал или удалён, само "
    "это не пройдёт. Прежний список продолжает работать, но обновляться "
    "перестал: новые заблокированные ресурсы в него уже не попадут. Новый адрес "
    "прописывается в <code>app.routing.lists_home_urls</code>")
_TXT_RT_SRC_OK = (
    "🟢 Источник списков маршрутизации снова отдаёт данные:\n<code>{url}</code>\n\n"
    "Записей в ответе: {n}. Списки опять обновляются")


def _rt_effect_line() -> str:
    """Что именно почувствуют пользователи, пока маркировка снята.

    Отказ мягкий: через шлюз идут только российские сервисы, всё прочее и так
    шло мимо. Раньше, в упразднённой обратной модели, тот же отвал означал
    «у людей пропал интернет» — и текст был другой.
    """
    return ("РФ-доступ недоступен: российские сервисы временно "
            "открываются с зарубежного адреса и могут ругаться. Всё остальное и так "
            "шло мимо шлюза — на него это не влияет")


def _txt_rt_gw_down(self: "Routing", active: Any = None, also: Sequence[Any] = ()) -> str:
    """also — резервные слоты, которые тоже лежат: их строка идёт сразу за
    первой фразой, до объяснения эффекта. Подсказки про файл конфигурации нет
    (решение пользователя 17.10.2026): параметры линка меняются только по
    каналу, разъехаться они могут лишь нештатно — аварийный путь в README."""
    tail = (" " + _txt_rt_standby_also_down(self, also)) if also else ""
    if active is not None and self.p.slots.virtual(active):
        name = self.p.slots.display_h(active)
        head = f"🔴 {name[:1].upper() + name[1:]} не отвечают.{tail}\n"   # «Шлюзы «Beta» не отвечают»
    else:
        who = f" {self.p.slots.link(active)}" if active is not None else ""
        head = f"🔴 Шлюз{who} не отвечает.{tail}\n"
    return head + _rt_effect_line() + _rt_rfpeer_tail(self)


def _rt_rfpeer_tail(self: "Routing") -> str:
    """Т-РТ9: почему запасного РФ-доступа через второй сервер нет (пара есть, согласия нет).
    Строка эффекта перед хвостом — в середине сообщения, с точкой (правило многострочных:
    без точки только заголовки); без хвоста она последняя — без точки."""
    why = self.p.reserve.no_backup_why() or ""
    if not why:
        return ""
    return (f".\nЗапасного РФ-доступа через шлюзы «{html.escape(self.p.reserve.peer_name(), quote=False)}» нет: "
            f"{html.escape(why, quote=False)}")


def _txt_rt_gw_no_path(self: "Routing", active: Any = None, also: Sequence[Any] = ()) -> str:
    who = f" {self.p.slots.link(active)}" if active is not None else ""
    tail = (" " + _txt_rt_standby_also_down(self, also)) if also else ""
    return (f"🔴 Шлюз{who} отвечает, но интернета за ним нет "
            f"— проверь аплинк и NAT на самом шлюзе.{tail}\n" + _rt_effect_line() + _rt_rfpeer_tail(self))


def _txt_rt_gw_up(self: "Routing", active: Any = None) -> str:
    who = f" {self.p.slots.link(active)}" if active is not None else ""
    return f"🟢 Шлюз{who} снова в строю"


def _txt_rt_switched(self: "Routing", prev: Any, new: Any, verdict: Any) -> str:
    s = self.p.slots
    head = (f"🔁 Шлюз переключён: {s.link(prev) if prev else 'прежний'} не отвечает, "
            f"трафик идёт через {s.link(new)}.\n\n"
            "Исходящий адрес у пользователей сменился — российские приложения могут "
            f"попросить войти заново. Останусь на {s.display_h(new)} и после того, как "
            f"{s.display_h(prev) if prev else 'прежний'} оживёт; вернуть трафик "
            f"обратно можно {s.card_link(new)}.")
    if verdict == self.p.routing.PROBE_NO_PATH:
        head += "\n\nТуннель до него жив — проверь аплинк и NAT на самом шлюзе"
    return head


def _txt_rt_switch_refused(self: "Routing", active: Any) -> str:
    raw = self.store.get_state(self._RT_SWITCHED_KEY) or ""
    try:
        mins = max(1, int(self.elapsed(raw) // 60))
    except ValueError:
        mins = self.p.settings.get_int("app.routing.failover.min_interval_minutes", 10)
    return (f"🔴 {self.p.slots.link(active)} перестал отвечать через {mins} мин после "
            "переключения на него. Второе переключение подряд не делаю: проблема выглядит "
            "системной. " + _rt_effect_line()
            + f"\n\nПереключить принудительно можно {self.p.slots.card_link(active)}")


def _txt_rt_standby_also_down(self: "Routing", dead: Sequence[Any]) -> str:
    names = ", ".join(self.p.slots.link(g) for g in dead)
    return f"Резервный {names} тоже не отвечает."


def _txt_rt_standby_down(self: "Routing", g: Any, active: Any, ticks: int) -> str:
    mins = max(1, ticks * self.p.settings.get_int("app.routing.probe_seconds", 30) // 60)
    via = f"трафик идёт через {self.p.slots.display_h(active)}" if active else "трафик не затронут"
    return (f"⚠️ Резервный шлюз {self.p.slots.link(g)} не отвечает уже {mins} мин — "
            f"резерва сейчас нет. Пользователи не затронуты: {via}")


def _txt_rt_standby_up(self: "Routing", g: Any, active: Any) -> str:
    via = f". Трафик идёт через {self.p.slots.display_h(active)}" if active else ""
    return f"🟢 Резервный шлюз {self.p.slots.link(g)} снова отвечает — остаётся в резерве{via}"

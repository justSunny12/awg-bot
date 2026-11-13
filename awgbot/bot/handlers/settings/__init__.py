"""handlers/settings/ — ролевые разделы настроек основного бота (только админ):
«🖥 Сервер AWG», «🛡 SSH-доступ», «💳 Подписки», свой резолвер, переезд
профилей, «🛰 Шлюзы» и слоты. Корень «⚙️ Настроек» и общие с агентом разделы
(уведомления, почта, мониторинг, бэкапы, сервис, обновления) — в bot/sections;
их роутер включён раньше этого, поэтому широкие фильтры здесь (act == "do",
"edit", "cycle") их колбэков не видят.

Значения хранятся в conf/*.yaml и меняются через settings.set_value → горячо,
без рестарта. Экран перерисовывается после каждого изменения и показывает
актуальные значения. Раздел под RoleFilter("admin"), как остальная админка.

Части пакета (роутер один на все — _router; порядок регистрации обработчиков
задаёт порядок импорта ниже):

  render    экраны ролевых разделов (_screen — br.role_screens основного бота),
            сообщения о файле конфигурации шлюза
  gwmark    подключение шлюза: выбор устройства, новое устройство, «🔁 Настроить
            заново», токен агента
  gwjoin    команда подключения: сообщение подключения, ввод кода, отмена, итог;
            правка сообщения подключения слушателем канала — gwjoinhook
  slots     экран «🛰 Шлюзы» и слоты шлюзов; карточка слота и её действия —
            slotcards, снятие слота — slotremove (над агентом; место в порядке —
            импортом из slots)
  sections  открытие разделов, тумблеры, действия РФ-доступа
  inputs    свой DNS-резолвер, порты, ввод значений
  fwacts    действия «🛡 SSH-доступ»: фильтр, снятие адреса, кнопки проверки
            входа (над агентом; место в порядке — импортом из inputs)
  migprep   свой порт нового интерфейса перед переездом (над агентом; место в
            порядке — импортом из inputs)
  cycles    кнопки-циклы и выбор из ряда
  linkkeys  «🔑 Ключи линка» в «🔧 Сервис»: выбор шлюза, диалог, запуск смены
  gwtoken   «🤖 Токен бота» в «🔧 Сервис»: выбор шлюза, ввод токена того же бота
  actions   переезд профилей, восстановление, шифрование, почта, общий do
  migration рычаг переезда и оба выхода (над агентом; место в порядке —
            импортом из actions), migbridge — их мост к прежнему слою

Прежние имена модуля реэкспортируются отсюда.
"""

from awgbot.common import settings  # noqa: F401 — тесты и соседи читают через пакет
from ._router import router  # noqa: F401
from .render import (_screen, gateways_screen, _render, _render_nav, _shared, _record, _bundle_display, bundle_installed, card_kb)  # noqa: F401
from .gwmark import (_slot_of, gateway_pick_list, gateway_pick, gateway_mark_yes, gateway_new_ask, gateway_new_yes, gateway_no_bot, gateway_token_received, gateway_same_ask, gateway_same_yes, _gateway_setup_go)  # noqa: F401
from .gwjoin import (gwjoin_go, gwjoin_code_ask, gwjoin_code_received, gwjoin_cancel, gwjoin_cancel_yes, gwjoin_cancel_no)  # noqa: F401
from .gwjoinhook import on_join_event  # noqa: F401 — правка сообщения подключения слушателем канала
from .slots import (_render_card, _render_list, gw_slot_list, gw_slot_card, gw_slot_add, gw_slot_failover, gw_slot_edit, gw_slot_pref, gw_slot_ping, gw_slot_switch_ask, gw_slot_switch_yes, gw_slot_lan_ask, gw_slot_lan_yes, gw_slot_router, gw_slot_lan, gateway_lan_received, gateway_edit_screen, gw_slot_name, gw_slot_label, gateway_label_received, _remove_ask, gw_slot_remove_ask, gateway_remove_ask, gw_slot_remove_yes, gateway_remove_yes)  # noqa: F401
from .sections import (open_section, toggle, routing_action)  # noqa: F401
from .inputs import (private_dns_action, migration_port_ask, ssh_port_ask, ssh_port_received, ssh_port_finisher_action, edit_value, _migration_prepare, migration_port_received, _routing_provision, firewall_action)  # noqa: F401
from .cycles import (_RT_MON_PICKS, _CYCLES, _next_in_cycle, cycle, pick)  # noqa: F401
from .linkkeys import linkkeys_action  # noqa: F401 — раньше общего do в actions
from .reserve import card as _rsv_card, invite as _rsv_invite, accept as _rsv_accept, guest as _rsv_guest, move as _rsv_move, dns as _rsv_dns, c9wait as _rsv_c9wait  # noqa: F401 — «🛟 Резерв»
from .gwtoken import gwtoken_action, gwtoken_received  # noqa: F401 — раньше общего do в actions
from .actions import (migration_action, backup_restore_action, backup_passphrase_start, email_action, _core, receive_value, backup_passphrase_first, backup_passphrase_second, email_address, email_imap_host, email_imap_port, email_smtp_host, email_smtp_port, email_password, do_action)  # noqa: F401

__all__ = ["router", "settings", "_screen", "gateways_screen", "_render", "_render_nav", "_shared", "_record", "_bundle_display", "bundle_installed", "card_kb", "_slot_of", "gateway_pick_list", "gateway_pick", "gateway_mark_yes", "gateway_new_ask", "gateway_new_yes", "gateway_no_bot", "gateway_token_received", "gateway_same_ask", "gateway_same_yes", "_gateway_setup_go", "gwjoin_go", "gwjoin_code_ask", "gwjoin_code_received", "gwjoin_cancel", "gwjoin_cancel_yes", "gwjoin_cancel_no", "on_join_event", "_render_card", "_render_list", "gw_slot_list", "gw_slot_card", "gw_slot_add", "gw_slot_failover", "gw_slot_edit", "gw_slot_pref", "gw_slot_ping", "gw_slot_switch_ask", "gw_slot_switch_yes", "gw_slot_lan_ask", "gw_slot_lan_yes", "gw_slot_router", "gw_slot_lan", "gateway_lan_received", "gateway_edit_screen", "gw_slot_name", "gw_slot_label", "gateway_label_received", "_remove_ask", "gw_slot_remove_ask", "gateway_remove_ask", "gw_slot_remove_yes", "gateway_remove_yes", "open_section", "toggle", "routing_action", "private_dns_action", "migration_port_ask", "ssh_port_ask", "ssh_port_received", "ssh_port_finisher_action", "edit_value", "_migration_prepare", "migration_port_received", "_routing_provision", "firewall_action", "_RT_MON_PICKS", "_CYCLES", "_next_in_cycle", "cycle", "pick", "linkkeys_action", "_rsv_card", "_rsv_invite", "_rsv_accept", "_rsv_guest", "_rsv_move", "_rsv_dns", "_rsv_c9wait", "gwtoken_action", "gwtoken_received", "migration_action", "backup_restore_action", "backup_passphrase_start", "email_action", "_core", "receive_value", "backup_passphrase_first", "backup_passphrase_second", "email_address", "email_imap_host", "email_imap_port", "email_smtp_host", "email_smtp_port", "email_password", "do_action"]

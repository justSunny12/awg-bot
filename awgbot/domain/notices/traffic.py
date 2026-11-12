"""traffic.py — часть пакета notices (см. __init__): уведомления о трафике,
сроках и месячных сбросах."""
from __future__ import annotations

from awgbot.render import subscription as _sub, traffic as _traffic


# Тексты уведомлений (сухие, без слов про оплату — ТЗ 6.5).
_MONTH_CUT_MINUTES = 30 * 24 * 60             # порог, который месяцу не показываем

# слова сроков подписки — render/subscription (общие с шаблонами событий)
_TXT_EXPIRED_CLIENT = _sub.TXT_EXPIRED_CLIENT
_left_label = _sub.left_label
_TXT_EXPIRING_CLIENT = _sub.TXT_EXPIRING_CLIENT
_TXT_EXPIRING_CLIENT_GRACE = _sub.TXT_EXPIRING_CLIENT_GRACE
_TXT_EXPIRING_ADMIN = _sub.TXT_EXPIRING_ADMIN
_TXT_EXPIRED_ADMIN = _sub.TXT_EXPIRED_ADMIN

# ── Тексты месячного сброса и потребления (слова — render/traffic) ───────────

_gb_limit = _traffic.gb_limit
_reset_client_text = _traffic.reset_client_text
_reset_friend_text = _traffic.reset_friend_text

# link — имя устройства ссылкой на его карточку (self.dev_link), name — имя
# профиля ссылкой (self.cl_link): строит помощник в base.py
_dev_warn_text = _traffic.dev_warn_text
_dev_over_text = _traffic.dev_over_text
_friend_dev_over_host_text = _traffic.friend_dev_over_host_text
_cli_warn_text = _traffic.cli_warn_text
_cli_bonus_text = _traffic.cli_bonus_text
_cli_bonus_admin_text = _traffic.cli_bonus_admin_text
_cli_limit_off_text = _traffic.cli_limit_off_text
_cli_limit_off_admin_text = _traffic.cli_limit_off_admin_text
_cli_over_text = _traffic.cli_over_text
_cli_over_admin_text = _traffic.cli_over_admin_text
_admin_self_over_text = _traffic.admin_self_over_text
_admin_dev_over_text = _traffic.admin_dev_over_text

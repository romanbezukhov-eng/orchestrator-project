# Маленькие вспомогательные функции.
from datetime import datetime
import config


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def make_step(service, step, status, message, started, issues=None):
    # Один шаг процесса - это обычный словарь
    if issues is None:
        issues = []
    return {
        "service": service,
        "step": step,
        "status": status,
        "message": message,
        "started_at": started,
        "finished_at": now(),
        "issues": issues,
    }


def status_by_share(bad, total):
    # Статус по доле плохих строк
    if total == 0:
        return "error"
    share = bad / total
    if share <= config.GOOD_SHARE:
        return "success"
    elif share <= config.BAD_SHARE:
        return "warning"
    else:
        return "error"

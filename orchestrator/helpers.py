# Вспомогательные функции: время, статусы, проверка дат, ИНН и ISIN.
from datetime import datetime
import re
import config

ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
STD_ISIN_RE = re.compile(r"^[A-Z]{2}[A-Z0-9]{10}$")


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def make_step(service, step, status, message, started, issues=None):
    # Один шаг процесса — словарь единого формата для БД, консоли и GUI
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
    # Статус по доле проблемных строк
    if total == 0:
        return "error"
    if bad == 0:
        return "success"
    share = bad / total
    if share <= config.GOOD_SHARE:
        return "success"
    elif share <= config.BAD_SHARE:
        return "warning"
    else:
        return "error"


def is_valid_iso_date(value):
    text = str(value or "").strip()
    if len(text) >= 10:
        date_part = text[:10]
        if ISO_DATE_RE.match(date_part):
            try:
                dt = datetime.strptime(date_part, "%Y-%m-%d")
                return 1990 <= dt.year <= 2100
            except ValueError:
                return False
    return False


def extract_iso_date(value):
    text = str(value or "").strip()
    if len(text) >= 10 and ISO_DATE_RE.match(text[:10]):
        return text[:10]
    if len(text) == 8 and text.isdigit():
        return f"{text[:4]}-{text[4:6]}-{text[6:8]}"
    return ""


def is_valid_number(value):
    text = str(value or "").strip().replace(",", ".")
    if not text:
        return False
    try:
        float(text)
        return True
    except ValueError:
        return False


def is_valid_inn(value):
    # Проверка ИНН РФ: 10 цифр (юрлица) или 12 цифр (ИП/физлица) + контрольные цифры
    inn = str(value or "").strip()
    if not inn.isdigit() or inn.strip("0") == "":
        return False
    digits = [int(ch) for ch in inn]
    if len(digits) == 10:
        weights = [2, 4, 10, 3, 5, 9, 4, 6, 8]
        check = (sum(w * d for w, d in zip(weights, digits[:9])) % 11) % 10
        return digits[9] == check
    if len(digits) == 12:
        w1 = [7, 2, 4, 10, 3, 5, 9, 4, 6, 8]
        w2 = [3, 7, 2, 4, 10, 3, 5, 9, 4, 6, 8]
        c1 = (sum(w * d for w, d in zip(w1, digits[:10])) % 11) % 10
        c2 = (sum(w * d for w, d in zip(w2, digits[:11])) % 11) % 10
        return digits[10] == c1 and digits[11] == c2
    return False


def check_isin_value(value):
    # Возвращает (ok_or_severity, описание_проблемы):
    # ("ok", ""), ("warning", "ISIN с временным хвостом NEW"), ("error", "некорректный формат ISIN")
    isin = str(value or "").strip()
    if not isin:
        return "error", "пустой код ISIN"
    if isin.upper().endswith("NEW"):
        return "warning", "ISIN с временным хвостом NEW"
    if not STD_ISIN_RE.match(isin):
        return "error", "некорректный формат ISIN (ожидается 12 символов ISO 6166)"
    return "ok", ""

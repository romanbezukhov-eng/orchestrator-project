# Настройки проекта: пути, адреса сервисов, таймауты и пороги качества данных.
import json
import os

# Папка orchestrator и корневая папка всего проекта
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_DIR = os.path.dirname(BASE_DIR)

DATA_DIR = os.path.join(PROJECT_DIR, "data")               # очищенные CSV-таблицы
DB_PATH = os.path.join(PROJECT_DIR, "orchestrator.db")     # файл базы SQLite
ISSUES_CSV = os.path.join(PROJECT_DIR, "issues_report.csv")
REPORT_HTML = os.path.join(PROJECT_DIR, "report.html")     # HTML-дашборд отчёта
RULES_PATH = os.path.join(BASE_DIR, "rules.json")          # правила валидации данных
ETL_SQL_PATH = os.path.join(BASE_DIR, "etl_status.sql")    # SQL ETL-скрипт итогового статуса

# Адреса микросервисов расчёта рисков
BROKER_URL = "http://127.0.0.1:8001/run"
TRADING_BOOK_URL = "http://127.0.0.1:8002/run"

# Параметры HTTP-вызовов и повторных попыток при сбоях
REQUEST_TIMEOUT = 10
MAX_RETRIES = 3
RETRY_DELAY = 1.0


def _load_thresholds():
    if os.path.exists(RULES_PATH):
        with open(RULES_PATH, encoding="utf-8") as f:
            data = json.load(f)
        thresholds = data.get("thresholds", {})
        return (
            float(thresholds.get("good_share", 0.01)),
            float(thresholds.get("bad_share", 0.05)),
            str(data.get("default_report_date", "2024-11-30")),
        )
    return 0.01, 0.05, "2024-11-30"


# Пороги по доле проблемных строк (из rules.json):
# до GOOD_SHARE (1%) - success, до BAD_SHARE (5%) - warning, выше - error
GOOD_SHARE, BAD_SHARE, DEFAULT_REPORT_DATE = _load_thresholds()

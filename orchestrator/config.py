# Настройки проекта: пути, адреса сервисов, пороги.
import os

# Папка orchestrator и папка всего проекта
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_DIR = os.path.dirname(BASE_DIR)

DATA_DIR = os.path.join(PROJECT_DIR, "data")             # тут лежат CSV
DB_PATH = os.path.join(PROJECT_DIR, "orchestrator.db")   # файл базы SQLite
ISSUES_CSV = os.path.join(PROJECT_DIR, "issues_report.csv")

# Адреса заглушек микросервисов
BROKER_URL = "http://127.0.0.1:8001/run"
TRADING_BOOK_URL = "http://127.0.0.1:8002/run"

# Пороги по доле плохих строк (пока условные, надо согласовать с руководителем)
GOOD_SHARE = 0.01   # до 1% плохих строк - success
BAD_SHARE = 0.05    # от 1% до 5% - warning, больше 5% - error

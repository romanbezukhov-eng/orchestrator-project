# Заглушка микросервиса 2: торговая книга.
#
# Запуск (из папки проекта):
#   uvicorn services.trading_book_service:app --port 8002

import time
from fastapi import FastAPI, Header

app = FastAPI()


@app.post("/run")
def run(x_process_id: str = Header(...)):
    print("Торговая книга: получен процесс", x_process_id)

    time.sleep(2)  # делаем вид, что считаем

    return {
        "process_id": x_process_id,
        "service": "trading_book",
        "status": "success",
        "message": "заглушка: расчёт выполнен",
    }

# TODO: добавить параметр, чтобы заглушка могла вернуть error
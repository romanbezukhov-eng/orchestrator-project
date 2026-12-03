# Заглушка микросервиса 1: брокер (рыночный риск по клиентам).
# Настоящего сервиса у нас нет, поэтому он только делает вид, что считает.
#
# Запуск (из папки проекта):
#   uvicorn services.broker_service:app --port 8001

import time
from fastapi import FastAPI, Header

app = FastAPI()


@app.post("/run")
def run(x_process_id: str = Header(...)):
    # x_process_id - это заголовок X-Process-ID, его присылает оркестратор
    print("Брокер: получен процесс", x_process_id)

    time.sleep(2)  # делаем вид, что считаем

    return {
        "process_id": x_process_id,
        "service": "broker",
        "status": "success",
        "message": "заглушка: расчёт выполнен",
    }

# TODO: добавить параметр, чтобы заглушка могла вернуть error (проверить обработку сбоя)
# TODO: заменить на настоящий расчёт, когда будет методика

# Оркестратор бизнес-процессов (кейс 3)

Оркестратор проверяет входные данные, запускает два микросервиса-заглушки
(брокер и торговая книга), записывает статусы шагов в базу и печатает отчёт.

## Структура проекта

```
orchestrator-project/
├── README.md
├── requirements.txt
├── .gitignore
├── data/                        # CSV-файлы с данными
├── docs/                        # BPMN-диаграмма, исследование, речь
├── services/                    # заглушки микросервисов (FastAPI)
│   ├── broker_service.py
│   └── trading_book_service.py
└── orchestrator/                # сам оркестратор
    ├── main.py                  # запуск процесса и отчёт
    ├── validator.py             # проверки данных
    ├── db.py                    # работа с базой SQLite
    ├── helpers.py               # мелкие функции
    └── config.py                # пути, адреса, пороги
```

## Как запустить

1. Положить CSV в папку `data/`.
2. Установить библиотеки: `pip install -r requirements.txt`
3. В первом терминале (из папки проекта): `uvicorn services.broker_service:app --port 8001`
4. Во втором терминале: `uvicorn services.trading_book_service:app --port 8002`
5. В третьем терминале: `python orchestrator/main.py`

После запуска появятся файл базы `orchestrator.db` и отчёт `issues_report.csv`.
Если заглушки не запущены, оркестратор покажет на шаге "Расчёт" ошибку "сервис не отвечает".

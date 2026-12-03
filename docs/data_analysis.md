# Анализ таблиц в `data/` и подготовка данных для оркестратора

## 1. Обзор исходного архива (`Данные.7z`)

В исходном архиве содержались **31 CSV-файл** (28 уникальных таблиц и 3 дублирующихся слепка за разные часы выгрузки) и **2 справочных файла Excel** (`Книга1.xlsx` — привязка таблиц к бизнес-контурам, `f0409634_атрибутный состав.xlsx` — форма ОВП).

При первичном анализе выявлены следующие системные проблемы сырых выгрузок:
1. **Разнородные кодировки и разделители**: часть файлов (`olb_rtsclients`, `olb_rtsparameters`) была выгружена в `CP1251` с разделителем `;`, часть — в `UTF-8` с `;`, а выгрузки Calypso/Cbonds — с разделителем `$`.
2. **Пустые и избыточные технические колонки**: например, в `cbonds_emissions` из 274 столбцов **85 были полностью пустыми**, в `calypso_live_trades` из 109 столбцов **32 пустых**, в `cbonds_tradings_stocks` — **14 пустых**, в `calypso_vtb_securities_positions` — **12 пустых**.
3. **Несогласованные отчётные даты и форматы дат**: даты варьировались от `2022-05-31` и `2023-08-31` до `2024-11-30`, формат в разных таблицах отличался (`20241130`, `2024-11-30`, `2024-11-30 00:00:00.000`), а в 60 строках `olb_rtsposition` стояла заглушка `1970-01-01`.
4. **Разрывы ссылочной целостности из-за независимого сэмплирования**:
   - `olb_rtsposition.account` → `olb_rtsclients.account`: отсутствовало **94,96%** счетов (`2373` из `2499`);
   - `olb_rtsposition.instr_short` → `olb_rtscontract.instr_short`: отсутствовало **94,44%** контрактов;
   - `calypso_repo_trades.product_code_isin` → справочники `cbonds_*`: `0` из `837`;
   - `calypso_rmdataitems.elementid` → `calypso_riskmeasureelement.id`: `0` из `1000`.
5. **Аномалии бизнес-атрибутов**:
   - обезличенные ИНН вида `1350000000`, `0000000252` с неверной контрольной цифрой ФНС;
   - в `cbonds_stocks` `100%` бумаг (`1000` из `1000`) имели временный суффикс `NEW` у кода ISIN (`PAL3009691M9NEW`);
   - строковые литералы `'None'` и `'(None)'` вместо значений.

---

## 2. Отбор таблиц и очистка атрибутного состава

Для работы двух целевых контуров оркестратора (**Брокер** и **Торговая книга**) отобраны **19 необходимых таблиц**, приведённых к единому стандарту (`UTF-8-SIG`, разделитель `;`, единая отчётная дата `2024-11-30`, формат дат `YYYY-MM-DD`, **0 пустых столбцов и 0 пустых ячеек**):

### Контур 1: Брокер (`broker`)
| Таблица | Исходно столбцов (пустых) | Оставлено столбцов | Строк | Ключевые поля и назначение |
| :--- | :---: | :---: | :---: | :--- |
| `olb_rtsclients.csv` | 27 (0) | **9** | 900 | `account`, лимиты, вариационная маржа, `coef_go`, `actualdate` |
| `olb_rtscontract.csv` | 40 (0) | **12** | 700 | `instr_short`, `base_asset`, `lot`, `go_buy`, `go_sell`, `clearing_quote`, `mat_date`, `actualdate` |
| `olb_rtsparameters.csv` | 27 (1) | **9** | 700 | `short_isin`, `step_price`, `price_min_step`, `open_pos_count`, `mat_date`, `actualdate` |
| `olb_rtsposition.csv` | 19 (0) | **11** | 800 | `account`, `instr_short`, `cur_net`, `price`, `market_risk`, `lk1`, `lk2`, `actualdate` |
| `olb_remains.csv` | 13 (1) | **9** | 800 | `accountnumber`, `securitycode`, `positionvalue`, `currentamount`, `actualdate` |

### Контур 2: Торговая книга и рыночные справочники (`trading_book`)
| Таблица | Исходно столбцов (пустых) | Оставлено столбцов | Строк | Ключевые поля и назначение |
| :--- | :---: | :---: | :---: | :--- |
| `calypso_live_trades.csv` | 109 (32) | **14** | 1000 | `trade_id`, `product_type`, `value_date`, `book`, `counterparty_attribute_inn`, `current_notional`, `pricer_npv_rub_cbr_amt` |
| `calypso_repo_trades.csv` | 32 (0) | **14** | 600 | `trade_id`, `product_code_isin`, `repo_current_principal`, `coll_value`, `haircut`, `value_date` |
| `calypso_vtb_securities_positions.csv` | 65 (12) | **12** | 800 | `position_id`, `product_code_isin`, `issuer_attr_inn`, `position_quantity`, `vtb_nominal`, `trade_price`, `value_date` |
| `calypso_riskmeasureelement.csv` | 5 (0) | **3** | 600 | `id`, `name`, `oper_date` |
| `calypso_riskmeasure.csv` | 13 (2) | **7** | 600 | `riskmeasureelementid`, `riskmeasure`, `riskmeasureccy`, `rmmktdata`, `rmunderlying`, `report`, `oper_date` |
| `calypso_rmdataitems.csv` | 8 (0) | **6** | 800 | `tradeid`, `elementid`, `valuedate`, `reportref`, `value`, `oper_date` |
| `calypso_marketdataexportreport_vtb_allcurvesquotes2.csv` | 19 (3) | **10** | 629 | `value_date`, `name`, `quotetype`, `bid`, `ask`, `mid`, `close`, `oper_date` |
| `cbonds_trading_grounds.csv` | 21 (0) | **6** | 505 | `id`, `name_rus`, `country_name_rus`, `currency`, `mic`, `operdate` |
| `cbonds_emissions.csv` | 274 (85) | **10** | 1083 | `id`, `isin_code`, `emitent_id`, `emitent_inn`, `nominal_price`, `maturity_date`, `operdate` |
| `cbonds_stocks.csv` | 57 (9) | **9** | 513 | `id`, `isin`, `emitent_id`, `emitent_inn`, `nominal_price`, `country_name_rus`, `operdate` |
| `cbonds_tradings.csv` | 77 (5) | **10** | 700 | `id`, `emission_id`, `isin_code`, `trading_ground_id`, `mid_price`, `indicative_yield`, `operdate` |
| `cbonds_tradings_stocks.csv` | 47 (14) | **11** | 700 | `id`, `isin`, `place_id`, `open_price`, `last_price`, `max_price`, `min_price`, `operdate` |
| `cbonds_emission_ratings.csv` | 28 (1) | **7** | 600 | `id`, `emission_id`, `emission_isin_code`, `agency_name_rus`, `scale_point_name`, `operdate` |
| `cbonds_emitent_ratings.csv` | 36 (12) | **8** | 600 | `id`, `emitent_id`, `emitent_inn`, `agency_name_rus`, `scale_point_name`, `operdate` |

### Исключённые избыточные / внеконтурные таблицы из архива
- **Дублирующиеся выгрузки за более раннее время**: `calypso_marketdataexportreport_vtb_allcurvesquotes2_202610261406.csv`, `calypso_mrm_qrm_pao_check_livetrades_202610271058.csv`, `calypso_trade_202610271224.csv`.
- **Таблицы стороннего контура КРС (по 6 тестовых строк)**: `ads_tis_deriv_secur_positions_deriv_sp.csv`, `ads_tis_securities_portfolio_securities_prf.csv`, `ukvoodm_fxir_trades_std.csv`, `ukvoodm_pmcmdty_tr.csv`, `ukvoodm_fxir_trades_cf.csv`.
- **Вспомогательные/дублирующие staging-выгрузки**: `calypso_trade_*`, `calypso_mrm_qrm_pao_check_livetrades_*`, `calypso_pao_mortage_amortization_*`, `rudata_ratingshistory_*`.

---

## 3. Архитектура процесса оркестрации (BPMN-схема)

```mermaid
flowchart TD
    Start(["Старт процесса"]) --> CheckParam["Проверка параметра запуска (report_date)"]
    CheckParam -- "Некорректная дата" --> StopErr(["Остановка до создания процесса"])
    CheckParam -- "Корректная дата" --> CreateProc["Регистрация Process ID в SQLite (status = NEW)"]
    CreateProc --> Fork{"Параллельный запуск контуров"}

    subgraph Broker ["Контур: Брокер (olb_*)"]
        B1["1. Проверка файлов и колонок"] --> B2["2. Проверка даты загрузки"]
        B2 --> B3["3. Проверка атрибутов (пустоты, числа, даты)"]
        B3 --> B4["4. Проверка уникальности ключей"]
        B4 --> B5["5. Проверка связей между таблицами"]
        B5 -- "status != error" --> B6["6. Вызов микросервиса Брокер (с retry)"]
        B5 -- "status == error" --> BSkip["Пропуск расчёта (skipped)"]
    end

    subgraph TradingBook ["Контур: Торговая книга (calypso_*, cbonds_*)"]
        T1["1. Проверка файлов и колонок"] --> T2["2. Проверка даты загрузки"]
        T2 --> T3["3. Проверка атрибутов (пустоты, даты, ИНН, ISIN)"]
        T3 --> T4["4. Проверка уникальности ключей"]
        T4 --> T5["5. Проверка связей между таблицами"]
        T5 -- "status != error" --> T6["6. Вызов микросервиса Торговая книга (с retry)"]
        T5 -- "status == error" --> TSkip["Пропуск расчёта (skipped)"]
    end

    Fork --> B1
    Fork --> T1
    B6 --> Join{"Сбор результатов"}
    BSkip --> Join
    T6 --> Join
    TSkip --> Join
    Join --> ETL["SQL ETL (etl_status.sql): расчёт итогового статуса из step_run"]
    ETL --> Reports["Генерация issues_report.csv и report.html"]
    Reports --> Finish(["Завершение процесса"])
```

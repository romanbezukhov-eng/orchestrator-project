-- ETL-скрипт агрегации итогового статуса процесса из таблицы выполненных шагов step_run.
-- Приоритет статусов: error > warning > skipped (если все шаги пропущены) > success.
UPDATE process
SET
    finished_at = COALESCE(
        (SELECT MAX(finished_at) FROM step_run WHERE step_run.process_id = process.process_id),
        strftime('%Y-%m-%d %H:%M:%S', 'now', 'localtime')
    ),
    status = COALESCE(
        (
            SELECT CASE
                WHEN SUM(CASE WHEN status = 'error' THEN 1 ELSE 0 END) > 0 THEN 'error'
                WHEN SUM(CASE WHEN status = 'warning' THEN 1 ELSE 0 END) > 0 THEN 'warning'
                WHEN COUNT(*) > 0 AND SUM(CASE WHEN status = 'skipped' THEN 1 ELSE 0 END) = COUNT(*) THEN 'skipped'
                WHEN COUNT(*) = 0 THEN 'error'
                ELSE 'success'
            END
            FROM step_run
            WHERE step_run.process_id = process.process_id
        ),
        'error'
    )
WHERE process_id = :process_id;

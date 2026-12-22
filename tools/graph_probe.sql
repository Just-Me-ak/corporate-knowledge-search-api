-- Синтетическая проверка расширения поиска. Запускать в отдельной сессии psql.
-- Производственные таблицы не используются. Все объекты исчезнут после ROLLBACK.
BEGIN;
CREATE TEMP TABLE facts (
    space text, collection text, subject text, predicate text, object text,
    evidence text, validity daterange, accepted boolean
);
INSERT INTO facts VALUES
    ('factory','general','Пуск линии','requires','Допуск','Инструкция 7, п. 4','[2025-01-01,)',true),
    ('factory','general','Допуск','approved_by','Начальник смены','Приказ 5, п. 1','[2025-01-01,2026-01-01)',true),
    ('factory','general','Допуск','approved_by','Главный инженер','Приказ 8, п. 2','[2026-01-01,)',true),
    ('factory','general','Допуск','approved_by','Директор','Черновик','[2025-01-01,)',false),
    ('factory','restricted','Допуск','approved_by','Заместитель','Приложение 3, п. 1','[2026-01-01,)',true),
    ('logistics','general','Выдача груза','requires','Допуск','Регламент 12, п. 7','[2025-01-01,)',true),
    ('logistics','general','Допуск','approved_by','Старший диспетчер','Порядок 3, п. 2','[2025-01-01,)',true);

-- Простейшая цепочка фиксированной длины. Область и права задаёт доверенный сервер.
CREATE TEMP VIEW paths AS
WITH requests(id, space, start_node, day, grants) AS (
    VALUES (1,'factory','Пуск линии',date '2025-12-31',ARRAY['general']),
           (2,'factory','Пуск линии',date '2026-01-01',ARRAY['general']),
           (3,'logistics','Выдача груза',date '2026-01-01',ARRAY['general']),
           (4,'factory','Пуск линии',date '2026-01-01',ARRAY['restricted']),
           (5,'factory','Пуск линии',date '2026-01-01',ARRAY[]::text[])
), visible AS (
    SELECT r.id, r.start_node, f.*
    FROM requests r JOIN facts f ON f.space = r.space
    WHERE f.accepted AND f.collection = ANY(r.grants) AND f.validity @> r.day
)
SELECT a.id, a.start_node, b.object AS approver, a.evidence AS first_doc, b.evidence AS second_doc
FROM visible a JOIN visible b ON a.id = b.id AND a.object = b.subject
WHERE a.subject = a.start_node AND a.predicate = 'requires' AND b.predicate = 'approved_by';

SELECT * FROM paths ORDER BY id;
DO $$
BEGIN
    IF (SELECT array_agg(id ORDER BY id) FROM paths) IS DISTINCT FROM ARRAY[1,2,3]
       OR (SELECT array_agg(approver ORDER BY id) FROM paths) IS DISTINCT FROM
          ARRAY['Начальник смены','Главный инженер','Старший диспетчер'] THEN
        RAISE EXCEPTION 'Ошибка обхода по датам, области доступа или типам связей';
    END IF;
END $$;
ROLLBACK;

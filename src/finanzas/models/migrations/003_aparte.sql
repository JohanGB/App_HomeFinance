-- v2 → v3: gastos que no cuentan en el presupuesto mensual.
--   'servicio': facturas de servicios públicos del hogar.
--   'extra': gastos por fuera, con la persona que los hizo (opcional).
--
-- Van en su propia tabla y no en `gasto` con una marca: así ninguna consulta del
-- presupuesto o de los análisis puede sumarlos por olvidar un filtro.

CREATE TABLE persona (
    id     INTEGER PRIMARY KEY,
    nombre TEXT NOT NULL CHECK (length(trim(nombre)) > 0),
    clave  TEXT NOT NULL UNIQUE CHECK (length(clave) > 0)
);

-- "Energía" como servicio y como extra son conceptos distintos.
CREATE TABLE concepto (
    id     INTEGER PRIMARY KEY,
    tipo   TEXT NOT NULL CHECK (tipo IN ('servicio', 'extra')),
    nombre TEXT NOT NULL CHECK (length(trim(nombre)) > 0),
    clave  TEXT NOT NULL CHECK (length(clave) > 0),
    UNIQUE (tipo, clave),
    UNIQUE (id, tipo)
);

CREATE TABLE aparte (
    id             INTEGER PRIMARY KEY,
    tipo           TEXT NOT NULL CHECK (tipo IN ('servicio', 'extra')),
    concepto_id    INTEGER NOT NULL,
    persona_id     INTEGER
                   REFERENCES persona (id) ON UPDATE RESTRICT ON DELETE RESTRICT,
    total_cent     INTEGER NOT NULL
                   CHECK (typeof(total_cent) = 'integer' AND total_cent > 0),
    ocurrido_en    TEXT NOT NULL
                   CHECK (strftime('%Y-%m-%dT%H:%M:%S', ocurrido_en) IS ocurrido_en),
    nota           TEXT,
    creado_en      TEXT NOT NULL,
    actualizado_en TEXT NOT NULL,
    CHECK (tipo = 'extra' OR persona_id IS NULL),
    FOREIGN KEY (concepto_id, tipo) REFERENCES concepto (id, tipo)
        ON UPDATE RESTRICT ON DELETE RESTRICT
);

CREATE INDEX ix_aparte_analitica
    ON aparte (tipo, ocurrido_en, total_cent, concepto_id, persona_id);
CREATE INDEX ix_aparte_concepto ON aparte (concepto_id, tipo);
CREATE INDEX ix_aparte_persona ON aparte (persona_id);

-- Mismo rastro que `auditoria`: copia del registro antes de editarlo o borrarlo.
CREATE TABLE auditoria_aparte (
    id            INTEGER PRIMARY KEY,
    aparte_id     INTEGER NOT NULL,
    accion        TEXT NOT NULL CHECK (accion IN ('UPDATE', 'DELETE')),
    antes         TEXT NOT NULL CHECK (json_valid(antes)),
    registrado_en TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now', 'localtime'))
);

CREATE INDEX ix_auditoria_aparte ON auditoria_aparte (aparte_id, id DESC);

CREATE VIEW v_aparte_auditable AS
SELECT a.id AS aparte_id,
       json_object(
           'tipo', a.tipo,
           'concepto', c.nombre,
           'persona', p.nombre,
           'total_cent', a.total_cent,
           'ocurrido_en', a.ocurrido_en,
           'nota', a.nota
       ) AS antes
  FROM aparte AS a
  JOIN concepto AS c ON c.id = a.concepto_id
  LEFT JOIN persona AS p ON p.id = a.persona_id;

CREATE TRIGGER tr_aparte_auditar_update
BEFORE UPDATE ON aparte
BEGIN
    INSERT INTO auditoria_aparte (aparte_id, accion, antes)
    SELECT aparte_id, 'UPDATE', antes FROM v_aparte_auditable WHERE aparte_id = OLD.id;
END;

CREATE TRIGGER tr_aparte_auditar_delete
BEFORE DELETE ON aparte
BEGIN
    INSERT INTO auditoria_aparte (aparte_id, accion, antes)
    SELECT aparte_id, 'DELETE', antes FROM v_aparte_auditable WHERE aparte_id = OLD.id;
END;

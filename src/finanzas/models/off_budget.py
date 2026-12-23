"""Gastos que no cuentan en el presupuesto: servicios públicos y extras.

Viven en la tabla `aparte`, así que ninguna consulta de `Repository` los ve.
"""

from __future__ import annotations

import sqlite3

from .database import Database, WriteAuthorization, now_local
from .entities import (
    OffBudgetExpense,
    OffBudgetInput,
    OffBudgetSummary,
    Total,
    ValidationError,
    normalize_timestamp,
    to_cents,
)
from .repository import average_of, closed_months_range, month_range, period_range, place_key

SERVICIO, EXTRA = "servicio", "extra"
KINDS = (SERVICIO, EXTRA)
SIN_PERSONA = "Sin especificar"
# Atajos mientras no haya facturas registradas.
COMMON_SERVICES = ("Energía", "Agua", "Gas", "Internet", "Aseo", "Celular")

_SELECT = (
    "SELECT a.id, a.tipo, c.nombre AS concepto, p.nombre AS persona, a.total_cent, "
    "a.ocurrido_en, a.nota FROM aparte AS a JOIN concepto AS c ON c.id = a.concepto_id "
    "LEFT JOIN persona AS p ON p.id = a.persona_id "
)
_SUM_SQL = (
    "SELECT COALESCE(SUM(total_cent), 0) AS total_cent, "
    "COUNT(DISTINCT substr(ocurrido_en, 1, 7)) AS meses FROM aparte "
    "WHERE tipo = :tipo AND ocurrido_en >= :desde AND ocurrido_en < :hasta"
)
_BY_SQL = {
    "concepto": """
        SELECT c.nombre AS etiqueta, SUM(a.total_cent) AS total_cent, COUNT(*) AS transacciones
          FROM aparte AS a JOIN concepto AS c ON c.id = a.concepto_id
         WHERE a.tipo = :tipo AND a.ocurrido_en >= :desde AND a.ocurrido_en < :hasta
         GROUP BY a.concepto_id""",
    "persona": f"""
        SELECT COALESCE(p.nombre, '{SIN_PERSONA}') AS etiqueta,
               SUM(a.total_cent) AS total_cent, COUNT(*) AS transacciones
          FROM aparte AS a LEFT JOIN persona AS p ON p.id = a.persona_id
         WHERE a.tipo = :tipo AND a.ocurrido_en >= :desde AND a.ocurrido_en < :hasta
         GROUP BY a.persona_id""",
}


def _check_kind(tipo: str) -> str:
    if tipo not in KINDS:
        raise ValidationError(f"Tipo de gasto desconocido: {tipo!r}")
    return tipo


class OffBudgetRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    # ----------------------------------------------------------------- lectura
    def summary(self, tipo: str, mes: str, mes_actual: str) -> OffBudgetSummary:
        _check_kind(tipo)
        with self.db.read() as conn:
            def total(bounds: dict[str, str]) -> sqlite3.Row:
                return conn.execute(_SUM_SQL, {"tipo": tipo, **bounds}).fetchone()

            month, year = total(month_range(mes)), total(period_range(mes[:4]))
            closed = total(closed_months_range(mes_actual))
        return OffBudgetSummary(month["total_cent"], year["total_cent"],
                                average_of(closed["total_cent"], closed["meses"]))

    def list(self, tipo: str, mes: str) -> list[OffBudgetExpense]:
        sql = _SELECT + ("WHERE a.tipo = :tipo AND a.ocurrido_en >= :desde AND "
                         "a.ocurrido_en < :hasta ORDER BY a.ocurrido_en DESC, a.id DESC")
        with self.db.read() as conn:
            rows = conn.execute(sql, {"tipo": _check_kind(tipo), **month_range(mes)}).fetchall()
        return [OffBudgetExpense(**dict(r)) for r in rows]

    def get(self, aparte_id: int) -> OffBudgetExpense | None:
        with self.db.read() as conn:
            row = conn.execute(_SELECT + "WHERE a.id = ?", (aparte_id,)).fetchone()
        return OffBudgetExpense(**dict(row)) if row else None

    def totals_by(self, tipo: str, dimension: str, period: str) -> list[Total]:
        """De mayor a menor, en un mes ('YYYY-MM') o un año ('YYYY')."""
        if dimension not in _BY_SQL:
            raise ValidationError(f"Dimensión desconocida: {dimension!r}")
        with self.db.read() as conn:
            rows = conn.execute(_BY_SQL[dimension],
                                {"tipo": _check_kind(tipo), **period_range(period)}).fetchall()
        return sorted(
            (Total(place_key(r["etiqueta"]), r["etiqueta"], r["total_cent"], r["transacciones"])
             for r in rows),
            key=lambda t: (-t.total_cent, t.etiqueta.casefold()),
        )

    def concepts(self, tipo: str, limit: int = 6) -> list[str]:
        """Los más usados. En servicios, completa con los comunes que falten."""
        with self.db.read() as conn:
            names = [r["nombre"] for r in conn.execute(
                "SELECT c.nombre FROM concepto AS c JOIN aparte AS a ON a.concepto_id = c.id "
                "WHERE c.tipo = ? GROUP BY c.id ORDER BY COUNT(*) DESC, c.clave LIMIT ?",
                (_check_kind(tipo), limit))]
        if tipo == SERVICIO:
            seen = {place_key(n) for n in names}
            names += [n for n in COMMON_SERVICES if place_key(n) not in seen]
        return names[:limit]

    def people(self) -> list[str]:
        """Personas con al menos un gasto, para la lista desplegable."""
        with self.db.read() as conn:
            return [r["nombre"] for r in conn.execute(
                "SELECT nombre FROM persona AS p "
                "WHERE EXISTS (SELECT 1 FROM aparte WHERE persona_id = p.id) ORDER BY clave")]

    def audit_trail(self, aparte_id: int) -> list[sqlite3.Row]:
        with self.db.read() as conn:
            return conn.execute(
                "SELECT accion, antes, registrado_en FROM auditoria_aparte "
                "WHERE aparte_id = ? ORDER BY id DESC", (aparte_id,)).fetchall()

    # --------------------------------------------------------------- escritura
    def add(self, tipo: str, data: OffBudgetInput,
            session: WriteAuthorization | None = None) -> int:
        """Como los gastos normales: registrar no pide PIN, salvo que el entorno lo exija."""
        clean = self._validate(_check_kind(tipo), data)
        now = now_local()
        with self.db.capture(session) as conn:
            cursor = conn.execute(
                "INSERT INTO aparte (tipo, concepto_id, persona_id, total_cent, ocurrido_en, "
                "nota, creado_en, actualizado_en) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (tipo, self._concept_id(conn, tipo, clean["concepto"]),
                 self._person_id(conn, clean["persona"]), clean["total_cent"],
                 clean["ocurrido_en"], clean["nota"], now, now))
            return int(cursor.lastrowid)

    def update(self, aparte_id: int, data: OffBudgetInput, session: WriteAuthorization) -> None:
        with self.db.write(session) as conn:
            row = conn.execute("SELECT tipo FROM aparte WHERE id = ?", (aparte_id,)).fetchone()
            if row is None:
                raise ValidationError(f"No existe el registro {aparte_id}.")
            clean = self._validate(row["tipo"], data)
            conn.execute(
                "UPDATE aparte SET concepto_id = ?, persona_id = ?, total_cent = ?, "
                "ocurrido_en = ?, nota = ?, actualizado_en = ? WHERE id = ?",
                (self._concept_id(conn, row["tipo"], clean["concepto"]),
                 self._person_id(conn, clean["persona"]), clean["total_cent"],
                 clean["ocurrido_en"], clean["nota"], now_local(), aparte_id))

    def delete(self, aparte_id: int, session: WriteAuthorization) -> None:
        with self.db.write(session) as conn:
            if conn.execute("DELETE FROM aparte WHERE id = ?", (aparte_id,)).rowcount == 0:
                raise ValidationError(f"No existe el registro {aparte_id}.")

    # ------------------------------------------------------------------ apoyo
    @staticmethod
    def _validate(tipo: str, data: OffBudgetInput) -> dict:
        concepto = " ".join((data.concepto or "").split())
        if not place_key(concepto):
            raise ValidationError("Escribe qué servicio es." if tipo == SERVICIO
                                  else "Escribe en qué se gastó.")
        total_cent = to_cents(data.total)
        if total_cent <= 0:
            raise ValidationError("El valor debe ser mayor que cero.")
        persona = " ".join((data.persona or "").split())
        if persona and tipo == SERVICIO:
            raise ValidationError("Los servicios públicos no llevan persona.")
        return {"concepto": concepto, "total_cent": total_cent,
                "persona": persona if place_key(persona) else None,
                "ocurrido_en": normalize_timestamp(data.ocurrido_en),
                "nota": (data.nota or "").strip() or None}

    @staticmethod
    def _concept_id(conn: sqlite3.Connection, tipo: str, nombre: str) -> int:
        key = place_key(nombre)
        conn.execute("INSERT INTO concepto (tipo, nombre, clave) VALUES (?, ?, ?) "
                     "ON CONFLICT (tipo, clave) DO NOTHING", (tipo, nombre, key))
        return conn.execute("SELECT id FROM concepto WHERE tipo = ? AND clave = ?",
                            (tipo, key)).fetchone()[0]

    @staticmethod
    def _person_id(conn: sqlite3.Connection, nombre: str | None) -> int | None:
        if nombre is None:
            return None
        key = place_key(nombre)
        conn.execute("INSERT INTO persona (nombre, clave) VALUES (?, ?) "
                     "ON CONFLICT (clave) DO NOTHING", (nombre, key))
        return conn.execute("SELECT id FROM persona WHERE clave = ?", (key,)).fetchone()[0]

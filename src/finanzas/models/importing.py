"""Lectura del CSV de gastos que exporta Billive (o cualquier otro programa).

Columnas: `fecha` (AAAA-MM-DD), `lugar`, `total` y `referencia` son obligatorias;
`categoria` y `nota`, opcionales. `referencia` identifica cada gasto en su origen y
evita importarlo dos veces.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass

from .entities import ExpenseInput, ValidationError

REQUIRED = ("fecha", "lugar", "total", "referencia")
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
# Punto decimal y sin separador de miles: así "1.500" no puede leerse como mil quinientos.
_AMOUNT = re.compile(r"[0-9]+(\.[0-9]{2})?")


@dataclass(frozen=True)
class ImportRow:
    referencia: str
    data: ExpenseInput


@dataclass(frozen=True)
class ImportSummary:
    nuevos: int
    repetidos: int
    total_cent: int
    parecidos: int = 0  # nuevos que coinciden en fecha y valor con un gasto ya registrado


def parse_csv(content: bytes) -> list[ImportRow]:
    """Lee el archivo completo o falla: nunca devuelve una parte."""
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValidationError("El archivo no está en UTF-8.") from exc
    reader = csv.DictReader(io.StringIO(text, newline=""))
    missing = [c for c in REQUIRED if c not in (reader.fieldnames or [])]
    if missing:
        raise ValidationError(f"Al archivo le faltan columnas: {', '.join(missing)}.")
    rows: list[ImportRow] = []
    seen: set[str] = set()
    for raw in reader:
        where = f"Renglón {reader.line_num}"
        value = {k: (v or "").strip() for k, v in raw.items() if isinstance(k, str)}
        if None in raw:
            raise ValidationError(f"{where}: tiene más columnas que el encabezado.")
        if not value["referencia"]:
            raise ValidationError(f"{where}: falta la referencia.")
        if value["referencia"] in seen:
            raise ValidationError(f"{where}: la referencia está repetida en el archivo.")
        if not value["lugar"]:
            raise ValidationError(f"{where}: falta el lugar.")
        if not _DATE.fullmatch(value["fecha"]):
            raise ValidationError(f"{where}: la fecha debe ser AAAA-MM-DD.")
        if not _AMOUNT.fullmatch(value["total"]):
            raise ValidationError(f"{where}: el total debe ser un número como 12500 o 12500.50.")
        seen.add(value["referencia"])
        rows.append(ImportRow(value["referencia"], ExpenseInput(
            value["total"], value["lugar"], ocurrido_en=value["fecha"],
            nota=value.get("nota") or None, categoria=value.get("categoria") or None)))
    if not rows:
        raise ValidationError("El archivo no tiene gastos.")
    return rows

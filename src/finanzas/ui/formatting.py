"""Formato colombiano de dinero y fechas, y color de la barra de presupuesto.

Sin dependencias de Flet: se prueba como lógica pura.
"""

from __future__ import annotations

import calendar
import colorsys
import re
from datetime import date, datetime
from decimal import Decimal

from ..models.entities import ValidationError

MONTHS = [
    "Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio",
    "Julio", "Agosto", "Septiembre", "Octubre", "Noviembre", "Diciembre",
]
_SHORT = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]

_THOUSANDS_DOT = re.compile(r"\d{1,3}(\.\d{3})+")
_THOUSANDS_COMMA = re.compile(r"\d{1,3}(,\d{3})+")
_PLAIN = re.compile(r"\d+(\.\d+)?")


def parse_money(text: str) -> Decimal:
    """Lee montos como se escriben en Colombia.

    "25.000" son veinticinco mil, no veinticinco: un punto seguido de tres dígitos
    se toma como separador de miles. La coma decimal también se acepta.
    """
    raw = (text or "").replace("$", "").replace(" ", "").replace(" ", "").strip()
    if not raw:
        raise ValidationError("Escribe un valor.")
    if "." in raw and "," in raw:
        decimal_sep = "," if raw.rfind(",") > raw.rfind(".") else "."
        thousands = "." if decimal_sep == "," else ","
        raw = raw.replace(thousands, "").replace(decimal_sep, ".")
    elif "," in raw:
        raw = raw.replace(",", "") if _THOUSANDS_COMMA.fullmatch(raw) else raw.replace(",", ".")
    elif "." in raw and _THOUSANDS_DOT.fullmatch(raw):
        raw = raw.replace(".", "")
    if not _PLAIN.fullmatch(raw):
        raise ValidationError(f"Valor no válido: {text!r}")
    return Decimal(raw)


def _group(value: int) -> str:
    return f"{value:,}".replace(",", ".")


def format_money(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    pesos, rest = divmod(abs(cents), 100)
    text = f"{sign}$ {_group(pesos)}"
    return f"{text},{rest:02d}" if rest else text


def format_compact(pesos: float) -> str:
    """Etiquetas cortas para ejes: 1,2 M · 45 mil · 900."""
    value = abs(pesos)
    if value >= 1_000_000:
        number, suffix = value / 1_000_000, " M"
    elif value >= 1_000:
        number, suffix = value / 1_000, " mil"
    else:
        return f"{value:.0f}"
    text = f"{number:.1f}".rstrip("0").rstrip(".").replace(".", ",")
    return text + suffix


def money_input(cents: int) -> str:
    """Valor para precargar un campo de texto al editar."""
    pesos, rest = divmod(cents, 100)
    return f"{_group(pesos)},{rest:02d}" if rest else _group(pesos)


# ------------------------------------------------------------------------ fechas
def current_month() -> str:
    return date.today().strftime("%Y-%m")


def shift_month(mes: str, delta: int) -> str:
    year, month = map(int, mes.split("-"))
    index = year * 12 + (month - 1) + delta
    return f"{index // 12:04d}-{index % 12 + 1:02d}"


def month_label(mes: str) -> str:
    year, month = map(int, mes.split("-"))
    return f"{MONTHS[month - 1]} {year}"


def days_in_month(mes: str) -> int:
    year, month = map(int, mes.split("-"))
    return calendar.monthrange(year, month)[1]


def format_when(iso: str) -> str:
    """Solo el día: la app no pide la hora."""
    moment = datetime.fromisoformat(iso)
    return f"{moment.day} {_SHORT[moment.month - 1]}"


def format_date_long(iso: str) -> str:
    moment = datetime.fromisoformat(iso)
    return f"{moment.day} de {MONTHS[moment.month - 1].lower()} de {moment.year}"


def date_input(value: date | str) -> str:
    """Fecha para un campo de texto: DD/MM/AAAA."""
    if isinstance(value, str):
        value = datetime.fromisoformat(value).date()
    return f"{value:%d/%m/%Y}"


_DATE_DMY = re.compile(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})")
_DATE_ISO = re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})")


def parse_date(text: str) -> date | None:
    """DD/MM/AAAA (también con - o .) o AAAA-MM-DD. Vacío devuelve None."""
    raw = (text or "").strip()
    if not raw:
        return None
    if match := _DATE_DMY.fullmatch(raw):
        day, month, year = map(int, match.groups())
    elif match := _DATE_ISO.fullmatch(raw):
        year, month, day = map(int, match.groups())
    else:
        raise ValidationError("Usa el formato DD/MM/AAAA.")
    try:
        return date(year, month, day)
    except ValueError as exc:
        raise ValidationError(f"Esa fecha no existe: {raw}") from exc


def picked_date(value: date | datetime) -> date:
    """Fecha elegida en el calendario.

    Flet entrega la medianoche local convertida a UTC: en Bogotá, el 2 de noviembre
    llega como 2026-11-02T05:00Z. Pasarla a la zona local evita guardar el día anterior.
    """
    if isinstance(value, datetime):
        return (value.astimezone() if value.tzinfo else value).date()
    return value


MONTH_INITIALS = ["E", "F", "M", "A", "M", "J", "J", "A", "S", "O", "N", "D"]


def short_month(month: int) -> str:
    return _SHORT[month - 1]


# ------------------------------------------------------------------ presupuesto
GREEN_HUES = (140.0, 105.0)    # 0 % → 49,9 %
YELLOW_HUES = (55.0, 38.0)     # 50 % → 84,9 %
RED_HUES = (15.0, 0.0)         # 85 % → 100 % (y más)


def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * max(0.0, min(1.0, t))


def budget_hue(pct: float) -> float:
    """Tono HSL según el porcentaje gastado.

    Cada tramo conserva su color (verde, amarillo, rojo) y dentro de él el tono se
    desplaza linealmente hacia el siguiente, así la barra avisa antes del salto.
    """
    if pct < 50:
        return _lerp(*GREEN_HUES, pct / 50)
    if pct < 85:
        return _lerp(*YELLOW_HUES, (pct - 50) / 35)
    return _lerp(*RED_HUES, (pct - 85) / 15)


def budget_color(pct: float | None) -> str:
    if pct is None:
        return "#8A8F98"
    red, green, blue = colorsys.hls_to_rgb(budget_hue(pct) / 360, 0.45, 0.72)
    return "#{:02X}{:02X}{:02X}".format(*(round(c * 255) for c in (red, green, blue)))


def average_text(average) -> tuple[str, str]:
    """(promedio mensual, de dónde sale), a partir de `MonthlyAverage` o None."""
    if average is None:
        return "Promedio mensual: aún no hay", "Aparece cuando cierre el primer mes con gastos."
    months = "1 mes con gastos" if average.meses == 1 else f"{average.meses} meses con gastos"
    return (f"Promedio mensual: {format_money(average.promedio_cent)}",
            f"{months[0].upper()}{months[1:]}, sin contar el actual.")


def daily_average(stats) -> tuple[str, str]:
    """(valor, detalle) del promedio por día del mes elegido. No mezcla otros meses."""
    month = month_label(stats.mes)
    if not stats.transacciones:
        return "Sin gastos", month
    days = f"{stats.dias} día{'s' if stats.dias != 1 else ''}"
    until = ", hasta hoy" if stats.en_curso else ""
    return (format_money(stats.diario_cent),
            f"{month}{until}: {format_money(stats.total_cent)} en {days}")


def stats_tiles(stats) -> list[tuple[str, str, str]]:
    """(título, valor, detalle) de cada dato del mes, a partir de `MonthStats`."""
    if not stats.transacciones:
        return []
    count = f"{stats.transacciones} gasto{'s' if stats.transacciones != 1 else ''}"
    previous = MONTHS[int(shift_month(stats.mes, -1)[5:7]) - 1].lower()
    change = stats.cambio_pct
    if change is None:
        compared = ("Sin comparar", f"Faltan datos de {previous}")
    else:
        rounded = round(change)
        value = "Igual" if rounded == 0 else f"{abs(rounded)} % {'más' if rounded > 0 else 'menos'}"
        compared = (value, f"Que en {previous}" + (", mismos días" if stats.en_curso else ""))
    return [
        ("Por compra", format_money(stats.por_compra_cent), f"En {count}"),
        ("Frente al mes anterior", *compared),
        ("Compra más alta", format_money(stats.mayor_cent),
         f"{stats.mayor_lugar} · {format_when(stats.mayor_fecha)}"),
    ]


def import_message(preview) -> str:
    """Texto de confirmación de una importación (`ImportSummary`)."""
    lines = [f"Entran {preview.nuevos} gastos por {format_money(preview.total_cent)}."]
    if preview.repetidos:
        lines.append(f"{preview.repetidos} ya estaban importados y se omiten.")
    if preview.parecidos:
        lines.append(f"Ojo: {preview.parecidos} coinciden en fecha y valor con un gasto ya "
                     "registrado. Si los anotaste a mano, quedarían dos veces.")
    return "\n\n".join(lines)

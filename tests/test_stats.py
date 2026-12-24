"""Tarjeta de estadísticas: promedio por día y demás datos del mes elegido."""

from datetime import date

import pytest

from finanzas.models.entities import ExpenseInput, MonthStats
from finanzas.ui import formatting as fmt


def spend(repo, *rows):
    for when, amount, place in rows:
        repo.add_expense(ExpenseInput(amount, place, ocurrido_en=when))


def test_closed_month_uses_all_its_days(repo):
    spend(repo, ("2026-10-02", "100000", "a"), ("2026-10-31", "100000", "a"),
          ("2026-11-05", "50000", "Tienda"), ("2026-11-30", "250000", "Mercado"))
    s = repo.month_stats("2026-11", date(2026, 12, 23))
    assert (s.dias, s.total_cent, s.transacciones, s.en_curso) == (30, 30_000_000, 2, False)
    assert (s.diario_cent, s.por_compra_cent) == (1_000_000, 15_000_000)
    assert s.anterior_cent == 20_000_000 and s.cambio_pct == pytest.approx(50)
    assert (s.mayor_cent, s.mayor_lugar) == (25_000_000, "Mercado")


def test_current_month_compares_the_same_days(repo):
    spend(repo, ("2026-11-01", "100000", "a"), ("2026-11-10", "100000", "a"),
          ("2026-11-11", "900000", "a"), ("2026-12-10", "100000", "a"),
          ("2026-12-11", "700000", "futuro"))
    s = repo.month_stats("2026-12", date(2026, 12, 10))
    assert (s.dias, s.en_curso, s.total_cent, s.anterior_cent) == (10, True, 10_000_000, 20_000_000)
    assert s.cambio_pct == pytest.approx(-50)


@pytest.mark.parametrize("mes, hoy, dias, en_curso", [
    ("2026-12", date(2026, 12, 31), 31, False),   # último día: el mes está completo
    ("2026-03", date(2026, 3, 30), 30, True),     # febrero no tiene día 30
    ("2027-01", date(2026, 12, 23), 0, False),    # mes futuro
])
def test_month_limits(repo, mes, hoy, dias, en_curso):
    s = repo.month_stats(mes, hoy)
    assert (s.dias, s.en_curso, s.diario_cent, s.cambio_pct) == (dias, en_curso, 0, None)


def test_long_month_never_counts_itself_as_previous(repo):
    spend(repo, ("2026-02-01", "100000", "a"), ("2026-03-01", "500000", "a"))
    assert repo.month_stats("2026-03", date(2026, 3, 30)).anterior_cent == 10_000_000


def test_first_partial_month_is_not_compared(repo):
    spend(repo, ("2026-09-28", "50000", "a"), ("2026-10-05", "800000", "a"))
    assert repo.month_stats("2026-10", date(2026, 12, 1)).cambio_pct is None


def test_texts():
    s = MonthStats("2026-12", 10, 10_000_000, 1, True, 20_000_000, 10_000_000, "Éxito",
                   "2026-12-10T00:00:00")
    assert fmt.stats_tiles(s) == [
        ("Por compra", "$ 100.000", "En 1 gasto"),
        ("Frente al mes anterior", "50 % menos", "Que en noviembre, mismos días"),
        ("Compra más alta", "$ 100.000", "Éxito · 10 dic"),
    ]
    assert fmt.daily_average(s) == ("$ 10.000", "Diciembre 2026, hasta hoy: $ 100.000 en 10 días")
    empty = MonthStats("2026-12", 10, 0, 0, True)
    assert fmt.daily_average(empty) == ("Sin gastos", "Diciembre 2026")
    assert fmt.stats_tiles(empty) == []


def test_average_ignores_other_months(repo):
    spend(repo, ("2026-11-05", "300000", "a"))
    before = repo.month_stats("2026-11", date(2026, 12, 23))
    spend(repo, ("2026-10-05", "900000", "a"), ("2026-12-05", "900000", "a"))
    after = repo.month_stats("2026-11", date(2026, 12, 23))
    assert before.diario_cent == after.diario_cent == 1_000_000

"""Promedio mensual, servicios públicos y extras."""

import json
import sqlite3

import pytest

from finanzas.models.database import Database, ReadOnlyError
from finanzas.models.entities import ExpenseInput, MonthlyAverage, OffBudgetInput, ValidationError
from finanzas.models.off_budget import (
    _SUM_SQL,
    COMMON_SERVICES,
    EXTRA,
    SERVICIO,
    SIN_PERSONA,
    OffBudgetRepository,
)
from finanzas.models.repository import _AVERAGE_SQL, Repository, closed_months_range, month_range
from finanzas.ui import formatting as fmt
from finanzas.ui.controller import AppController

from test_models import make_v1
from test_sync import FakeDrive


@pytest.fixture
def aparte(db):
    return OffBudgetRepository(db)


def bill(total="50000", concepto="Energía", when="2026-11-05", **extra):
    return OffBudgetInput(total, concepto, ocurrido_en=when, **extra)


# ------------------------------------------------------------- promedio mensual
def test_average_uses_closed_months_with_expenses(repo):
    assert repo.monthly_average("2026-12") is None
    for when, amount in [("2026-08-10", "100000"), ("2026-08-20", "100000"),
                         ("2026-10-31", "400000"), ("2026-12-01", "9000000")]:
        repo.add_expense(ExpenseInput(amount, "x", ocurrido_en=when))
    # Septiembre y noviembre no tienen registros y diciembre está en curso.
    assert repo.monthly_average("2026-12") == MonthlyAverage(30_000_000, 2)


def test_average_window_is_twelve_months(repo):
    assert closed_months_range("2026-01") == {
        "desde": "2025-01-01T00:00:00", "hasta": "2026-01-01T00:00:00"}
    repo.add_expense(ExpenseInput("900000", "viejo", ocurrido_en="2024-12-31"))
    repo.add_expense(ExpenseInput("100000", "x", ocurrido_en="2025-01-01"))
    assert repo.monthly_average("2026-01") == MonthlyAverage(10_000_000, 1)


def test_average_rounds_to_pesos_and_reads_only_the_index(repo, db):
    for month in ("08", "09", "10"):
        repo.add_expense(ExpenseInput("100" if month != "10" else "101", "x",
                                      ocurrido_en=f"2026-{month}-01"))
    assert repo.monthly_average("2026-11").promedio_cent == 10_000
    with db.read() as conn:
        plan = " ".join(r["detail"] for r in conn.execute(
            "EXPLAIN QUERY PLAN " + _AVERAGE_SQL, closed_months_range("2026-11")))
    assert "COVERING INDEX ix_gasto_analitica" in plan


def test_average_text():
    assert "cierre el primer mes" in fmt.average_text(None)[1]
    assert fmt.average_text(MonthlyAverage(250_000_000, 5)) == (
        "Promedio mensual: $ 2.500.000", "5 meses con gastos, sin contar el actual.")
    assert fmt.average_text(MonthlyAverage(100, 1))[1].startswith("1 mes con gastos,")


# --------------------------------------------------------- fuera del presupuesto
def test_off_budget_never_reaches_budget_analysis_or_average(repo, aparte):
    repo.add_expense(ExpenseInput("10000", "Tienda", ocurrido_en="2026-11-05", categoria="Mercado"))
    before = (repo.budget_status("2026-11"), repo.daily_totals("2026-11"),
              repo.monthly_totals(2026), repo.scatter_points("2026-11"),
              repo.list_expenses("2026-11"), repo.monthly_average("2026-12"),
              [repo.totals_by(d, "2026") for d in ("categoria", "lugar", "producto")])
    aparte.add(SERVICIO, bill("300000"))
    aparte.add(EXTRA, bill("700000", "Regalo", persona="Ana"))
    assert before == (repo.budget_status("2026-11"), repo.daily_totals("2026-11"),
                      repo.monthly_totals(2026), repo.scatter_points("2026-11"),
                      repo.list_expenses("2026-11"), repo.monthly_average("2026-12"),
                      [repo.totals_by(d, "2026") for d in ("categoria", "lugar", "producto")])


def test_summary_and_list_keep_kinds_and_months_apart(aparte):
    aparte.add(SERVICIO, bill("100000", "Energía", "2026-10-05"))
    aparte.add(SERVICIO, bill("200000", "energia", "2026-11-05"))
    aparte.add(SERVICIO, bill("60000", "Agua", "2026-11-09"))
    aparte.add(EXTRA, bill("999000", "Viaje", "2026-11-09"))
    s = aparte.summary(SERVICIO, "2026-11", "2026-12")
    assert (s.mes_cent, s.anio_cent) == (26_000_000, 36_000_000)
    assert s.promedio == MonthlyAverage(18_000_000, 2)
    assert [x.concepto for x in aparte.list(SERVICIO, "2026-11")] == ["Agua", "Energía"]
    assert [(t.etiqueta, t.total_cent) for t in aparte.totals_by(SERVICIO, "concepto", "2026")] == [
        ("Energía", 30_000_000), ("Agua", 6_000_000)]


def test_person_is_optional_and_deduplicated(aparte):
    assert aparte.people() == []
    aparte.add(EXTRA, bill(concepto="Regalo", persona="  María   José "))
    aparte.add(EXTRA, bill("20000", "Taxi", persona="maria jose"))
    aparte.add(EXTRA, bill("5000", "Dulces"))
    assert aparte.people() == ["María José"]
    assert [(t.etiqueta, t.total_cent) for t in aparte.totals_by(EXTRA, "persona", "2026-11")] == [
        ("María José", 7_000_000), (SIN_PERSONA, 500_000)]


def test_person_leaves_the_list_when_nothing_uses_it(aparte, session):
    typo = aparte.add(EXTRA, bill(concepto="Taxi", persona="Anna"))
    aparte.update(typo, bill(concepto="Taxi", persona="Ana"), session)
    assert aparte.people() == ["Ana"]


def test_services_do_not_take_a_person(aparte, db):
    with pytest.raises(ValidationError):
        aparte.add(SERVICIO, bill(persona="Ana"))
    extra = aparte.add(EXTRA, bill(concepto="x", persona="Ana"))
    raw = sqlite3.connect(db.path)
    raw.execute("PRAGMA foreign_keys = ON")
    with pytest.raises(sqlite3.IntegrityError):
        raw.execute("UPDATE aparte SET tipo = 'servicio' WHERE id = ?", (extra,))
    raw.close()


@pytest.mark.parametrize("data", [
    bill("0"), bill("-1"), bill(concepto="  "), bill(when="2026-02-30"), bill("abc")])
def test_rejects_invalid_form(aparte, data):
    with pytest.raises(ValidationError):
        aparte.add(SERVICIO, data)


def test_rejects_unknown_kind_and_dimension(aparte):
    with pytest.raises(ValidationError):
        aparte.add("otro", bill())
    with pytest.raises(ValidationError):
        aparte.totals_by(EXTRA, "lugar", "2026")


def test_suggestions_start_with_common_services(aparte):
    assert aparte.concepts(SERVICIO) == list(COMMON_SERVICES)
    assert aparte.concepts(EXTRA) == []
    aparte.add(SERVICIO, bill(concepto="Gas natural"))
    aparte.add(SERVICIO, bill(concepto="energia"))
    names = aparte.concepts(SERVICIO)
    assert names[:2] == ["energia", "Gas natural"] and "Energía" not in names and len(names) == 6


def test_edits_need_unlock_and_leave_a_trail(aparte, session):
    item = aparte.add(EXTRA, bill("50000", "Regalo", persona="Ana", nota="cumpleaños"))
    with pytest.raises(ReadOnlyError):
        aparte.delete(item, None)
    aparte.update(item, bill("60000", "Regalo"), session)
    assert aparte.get(item).persona is None and aparte.get(item).nota is None
    aparte.delete(item, session)
    assert aparte.get(item) is None
    trail = aparte.audit_trail(item)
    assert [r["accion"] for r in trail] == ["DELETE", "UPDATE"]
    old = json.loads(trail[1]["antes"])
    assert (old["persona"], old["total_cent"], old["nota"]) == ("Ana", 5_000_000, "cumpleaños")
    for call in (lambda: aparte.delete(item, session), lambda: aparte.update(item, bill(), session)):
        with pytest.raises(ValidationError):
            call()


def test_capture_policy_also_applies(aparte, db, session):
    with db.write(session) as conn:
        conn.execute("UPDATE meta SET valor = '1' WHERE clave = 'captura_requiere_pin'")
    with pytest.raises(ReadOnlyError):
        aparte.add(EXTRA, bill(concepto="x"))
    assert aparte.add(EXTRA, bill(concepto="x"), session)


def test_summary_reads_only_the_index(db):
    with db.read() as conn:
        plan = " ".join(r["detail"] for r in conn.execute(
            "EXPLAIN QUERY PLAN " + _SUM_SQL, {"tipo": EXTRA, **month_range("2026-11")}))
    assert "COVERING INDEX ix_aparte_analitica" in plan


def test_v2_file_migrates_without_touching_expenses(tmp_path):
    """El archivo que hoy tiene la app: v2, con gastos, categoría y presupuesto."""
    from importlib import resources
    path = tmp_path / "v2.db"
    make_v1(path)
    conn = sqlite3.connect(path)
    conn.executescript(resources.files("finanzas.models").joinpath(
        "migrations", "002_categoria.sql").read_text("utf-8"))
    conn.executescript("PRAGMA user_version = 2;"
                       "INSERT INTO categoria VALUES (1, 'Mercado', 'mercado');"
                       "UPDATE gasto SET categoria_id = 1;"
                       "INSERT INTO presupuesto VALUES ('2026-01', 9000000);")
    tables = ("meta", "gasto", "categoria", "lugar", "presupuesto", "auditoria")
    before = {t: conn.execute(f"SELECT * FROM {t}").fetchall() for t in tables}
    conn.commit()
    conn.close()
    db = Database.open(path)
    with db.read() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 3
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert {t: [tuple(r) for r in conn.execute(f"SELECT * FROM {t}")] for t in tables} == before
    assert Repository(db).budget_status("2026-10").porcentaje == pytest.approx(100 * 5000 / 90000)
    assert OffBudgetRepository(db).add(SERVICIO, bill()) == 1


# --------------------------------------------------------------- controlador
@pytest.fixture
def ctrl(tmp_path):
    controller = AppController(tmp_path / "app", gateway=FakeDrive(), mode="desktop")
    controller.open_environment(controller.create_environment("casa"))
    controller.engine.active.security.rounds = 4
    controller.setup_pin("4827")
    return controller


def test_boards_group_services_by_service_and_extras_by_person(ctrl):
    ctrl.add_off_budget(SERVICIO, bill("80000", "Agua", "2026-03-02"))
    ctrl.add_off_budget(SERVICIO, bill())
    ctrl.add_off_budget(EXTRA, bill("30000", "Regalo", persona="Ana"))
    services = ctrl.off_budget_board(SERVICIO, "2026-11")
    assert [t.etiqueta for t in services.totals] == ["Energía"]
    assert services.summary.anio_cent == 13_000_000
    assert [t.etiqueta for t in ctrl.off_budget_board(SERVICIO, "2026-11", "anio").totals] == [
        "Agua", "Energía"]
    assert [t.etiqueta for t in ctrl.off_budget_board(EXTRA, "2026-11").totals] == ["Ana"]
    assert ctrl.off_budget_options(EXTRA) == (["Regalo"], ["Ana"])
    assert ctrl.off_budget_options(SERVICIO)[1] == []
    assert ctrl.dashboard("2026-11").budget.gastado_cent == 0


def test_off_budget_changes_are_synced(ctrl):
    item = ctrl.add_off_budget(EXTRA, bill(concepto="x"))
    assert ctrl.sync_in_background() is not None
    with pytest.raises(ReadOnlyError):
        ctrl.delete_off_budget(item)
    ctrl.unlock("4827")
    ctrl.update_off_budget(item, bill("1", "y"))
    ctrl.delete_off_budget(item)
    assert ctrl.off_budget_board(EXTRA, "2026-11").expenses == []

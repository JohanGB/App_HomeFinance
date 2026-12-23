"""Importación de gastos desde CSV: todo o nada, sin duplicar y con PIN."""

import pytest

from finanzas.models.database import ReadOnlyError
from finanzas.models.entities import ExpenseInput, ValidationError
from finanzas.models.importing import parse_csv
from finanzas.ui.controller import AppController
from finanzas.ui.formatting import import_message

from test_sync import FakeDrive

HEADER = "fecha,lugar,categoria,total,nota,referencia\n"
# Con BOM y fin de línea de Windows, como lo escribe Billive.
CSV = ("\ufeff" + HEADER + "2026-10-02,SUPERMERCADO DEMO,Mercado,17000.00,Banco *1234 · factura SUP1,billive:a\n"
       '2026-10-05,"CAJERO, CALLE 72",,200000,,billive:b\n').replace("\n", "\r\n").encode()


def csv_of(*lines):
    return (HEADER + "\n".join(lines) + "\n").encode()


def test_import_writes_every_field(repo, session):
    result = repo.import_expenses(parse_csv(CSV), session)
    assert (result.nuevos, result.repetidos, result.total_cent) == (2, 0, 21_700_000)
    cash, market = repo.list_expenses("2026-10")
    assert (market.lugar, market.categoria, market.total_cent, market.ocurrido_en, market.nota) == (
        "SUPERMERCADO DEMO", "Mercado", 1_700_000, "2026-10-02T00:00:00", "Banco *1234 · factura SUP1")
    assert (cash.lugar, cash.categoria, cash.nota) == ("CAJERO, CALLE 72", None, None)


def test_second_import_only_adds_what_is_new(repo, session):
    repo.import_expenses(parse_csv(CSV), session)
    more = CSV + "2026-10-09,Ara,Mercado,5000,,billive:c\r\n".encode()
    preview = repo.preview_import(parse_csv(more))
    assert (preview.nuevos, preview.repetidos, preview.total_cent) == (1, 2, 500_000)
    assert repo.import_expenses(parse_csv(more), session).nuevos == 1
    assert len(repo.list_expenses("2026-10")) == 3


def test_deleted_import_does_not_come_back(repo, session):
    repo.import_expenses(parse_csv(CSV), session)
    repo.delete_expense(repo.list_expenses("2026-10")[0].id, session)
    assert repo.import_expenses(parse_csv(CSV), session).nuevos == 0
    assert len(repo.list_expenses("2026-10")) == 1


def test_preview_warns_about_hand_typed_expense_and_writes_nothing(repo, session):
    repo.add_expense(ExpenseInput("17000", "D1", ocurrido_en="2026-10-02T18:30:00"))
    preview = repo.preview_import(parse_csv(CSV))
    assert (preview.nuevos, preview.parecidos) == (2, 1)
    assert "1 coinciden" in import_message(preview) and "$ 217.000" in import_message(preview)
    assert len(repo.list_expenses("2026-10")) == 1


def test_import_requires_unlock(repo, session):
    session.revoke()
    with pytest.raises(ReadOnlyError):
        repo.import_expenses(parse_csv(CSV), session)
    assert repo.list_expenses("2026-10") == []


def test_invalid_row_imports_nothing(repo, session):
    rows = parse_csv(csv_of("2026-10-02,Ara,,5000,,a", "2026-02-30,Ara,,5000,,b"))
    with pytest.raises(ValidationError):
        repo.import_expenses(rows, session)
    assert repo.list_expenses("2026-10") == []


@pytest.mark.parametrize("line,text", [
    ("02/10/2026,Ara,,5000,,a", "fecha"), ("2026-10-02,,,5000,,a", "lugar"),
    ("2026-10-02,Ara,,1.500,,a", "total"), ('2026-10-02,Ara,,"1,500",,a', "total"),
    ("2026-10-02,Ara,,-5000,,a", "total"), ("2026-10-02,Ara,,5000,,", "referencia"),
    ("2026-10-02,Ara,,5000,,a,sobra", "columnas"),
    ("2026-10-02,Ara,,5000,,a\n2026-10-03,Ara,,5000,,a", "repetida"),
])
def test_bad_rows_say_which_line(line, text):
    with pytest.raises(ValidationError, match=text) as error:
        parse_csv(csv_of(line))
    assert "Renglón" in str(error.value)


@pytest.mark.parametrize("content", [b"", HEADER.encode(), b"fecha,total\n2026-10-02,5\n", "ñ".encode("latin-1")])
def test_bad_files_are_rejected(content):
    with pytest.raises(ValidationError):
        parse_csv(content)


def test_controller_flow(tmp_path):
    ctrl = AppController(tmp_path, gateway=FakeDrive(), mode="desktop")
    ctrl.create_environment("casa")
    ctrl.open_environment(ctrl.catalog().environments[0])
    ctrl.env.security.rounds = 4
    ctrl.setup_pin("4827")
    ctrl.unlock("4827")
    rows, preview = ctrl.preview_import(CSV)
    assert preview.nuevos == 2 and ctrl.import_expenses(rows).nuevos == 2
    assert ctrl.dashboard("2026-10").budget.gastado_cent == 21_700_000

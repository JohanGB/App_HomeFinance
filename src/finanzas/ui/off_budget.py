"""Secciones "Servicios" y "Extras": gastos que no cuentan en el presupuesto."""

from __future__ import annotations

from datetime import date, datetime
from typing import TYPE_CHECKING, Any

import flet as ft

from ..models.entities import OffBudgetExpense, OffBudgetInput, ValidationError
from ..models.off_budget import EXTRA, SERVICIO, SIN_PERSONA
from ..models.repository import OTROS
from . import formatting as fmt
from .controller import OffBudgetBoard

if TYPE_CHECKING:
    from .app import FinanzasApp

TEXTS = {
    SERVICIO: {
        "titulo": "Servicios públicos", "agrupado": "Por servicio", "lista": "Facturas pagadas",
        "vacio": "No hay facturas este mes. Usa el botón +.",
        "nuevo": "Nueva factura", "editar": "Editar factura", "concepto": "Servicio *",
        "fecha": "Fecha de pago", "borrar": "¿Eliminar esta factura?",
    },
    EXTRA: {
        "titulo": "Gastos extra", "agrupado": "Por persona", "lista": "Movimientos",
        "vacio": "No hay gastos extra este mes. Usa el botón +.",
        "nuevo": "Nuevo gasto extra", "editar": "Editar gasto extra", "concepto": "En qué se gastó *",
        "fecha": "Fecha", "borrar": "¿Eliminar este gasto?",
    },
}
_NOBODY, _OTHER = "", "+"  # claves de la lista; ningún nombre guardado puede ser igual


class OffBudgetSection:
    def __init__(self, app: "FinanzasApp") -> None:
        self.app = app
        self.scope = "mes"
        self.summary_box = ft.Column(
            spacing=6, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        self.group_title = ft.Text(weight=ft.FontWeight.W_600, expand=True)
        self.scope_button = ft.SegmentedButton(
            segments=[ft.Segment(value="mes", label=ft.Text("Mes")),
                      ft.Segment(value="anio", label=ft.Text("Año"))],
            selected=[self.scope], show_selected_icon=False, on_change=self.on_scope_change,
        )
        self.bars_box = ft.Column(spacing=12)
        self.list_title = ft.Text(weight=ft.FontWeight.W_600)
        self.list_box = ft.Column(spacing=0)

    @property
    def controls(self) -> list[ft.Control]:
        return [
            self.app.card(self.summary_box),
            self.app.card(ft.Column(
                [ft.Row([self.group_title, self.scope_button]), self.bars_box], spacing=12)),
            ft.Container(self.list_title, padding=ft.Padding.only(left=20, top=8)),
            self.list_box,
        ]

    async def on_scope_change(self, e) -> None:
        self.scope = (e.control.selected or ["mes"])[0]
        await self.app.refresh()

    # ----------------------------------------------------------------- pintar
    def render(self, board: OffBudgetBoard) -> None:
        texts, muted = TEXTS[board.tipo], ft.Colors.ON_SURFACE_VARIANT
        self.summary_box.controls = [
            ft.Text(texts["titulo"], weight=ft.FontWeight.W_600),
            ft.Text(fmt.format_money(board.summary.mes_cent), size=24, weight=ft.FontWeight.BOLD),
            ft.Text("No cuenta en el presupuesto mensual.", color=muted, size=12),
            ft.Text(f"En {board.mes[:4]}: {fmt.format_money(board.summary.anio_cent)}"),
        ]
        if board.tipo == SERVICIO:
            self.summary_box.controls.append(self.app.average_line(board.summary.promedio))
        self.group_title.value = texts["agrupado"]
        self.scope_button.selected = [self.scope]
        self.bars_box.controls = self._bars(board) or [
            ft.Text("Sin gastos en este periodo.", color=muted)]
        self.list_title.value = texts["lista"]
        self.list_box.controls = [
            ft.ListTile(
                title=ft.Text(x.concepto, max_lines=1),
                subtitle=ft.Text(" · ".join(filter(None, [
                    fmt.format_when(x.ocurrido_en), x.persona, x.nota])), max_lines=1),
                trailing=ft.Text(fmt.format_money(x.total_cent), size=15,
                                 weight=ft.FontWeight.W_600),
                data=x, on_click=self.on_click,
            )
            for x in board.expenses
        ] or [ft.Container(ft.Text(texts["vacio"], color=muted), padding=20)]

    def _bars(self, board: OffBudgetBoard) -> list[ft.Control]:
        if not board.totals:
            return []
        grand = sum(t.total_cent for t in board.totals)
        top = max(t.total_cent for t in board.totals)
        rows = []
        for t in board.totals:
            row = self.app.bar_row(t, top, grand)
            if t.clave == OTROS and board.others:
                row.tooltip = ", ".join(o.etiqueta for o in board.others)
            rows.append(row)
        return rows

    # ---------------------------------------------------------------- detalle
    async def on_click(self, e) -> None:
        item: OffBudgetExpense = e.control.data
        app, texts = self.app, TEXTS[item.tipo]

        async def edit(e):
            app.page.pop_dialog()
            if await app.ensure_unlocked():
                await self.form(item.tipo, item)

        async def delete(e):
            app.page.pop_dialog()
            if await app.ensure_unlocked() and await app.confirm(
                texts["borrar"], f"{item.concepto} · {fmt.format_money(item.total_cent)}"
            ):
                if (await app.call(app.ctrl.delete_off_budget, item.id))[0]:
                    app.toast("Eliminado")
                    await app.refresh()

        app.page.show_dialog(ft.AlertDialog(
            title=ft.Text(item.concepto),
            content=ft.Column(
                [
                    ft.Text(fmt.format_money(item.total_cent), size=24, weight=ft.FontWeight.BOLD),
                    ft.Text(fmt.format_date_long(item.ocurrido_en)),
                    *([ft.Text(f"Lo hizo {item.persona}")] if item.persona else []),
                    *([ft.Text(item.nota, italic=True)] if item.nota else []),
                ],
                tight=True,
            ),
            scrollable=True,
            actions=[
                ft.TextButton("Eliminar", icon=ft.Icons.DELETE_OUTLINE, on_click=delete),
                ft.TextButton("Editar", icon=ft.Icons.EDIT, on_click=edit),
                ft.TextButton("Cerrar", on_click=lambda e: app.page.pop_dialog()),
            ],
        ))

    # ------------------------------------------------------------- formulario
    async def form(self, tipo: str, item: OffBudgetExpense | None = None) -> None:
        app, texts = self.app, TEXTS[tipo]
        ok, options = await app.call(app.ctrl.off_budget_options, tipo)
        if not ok:
            return
        concepts, people = options
        total = ft.TextField(
            label="Valor *", prefix="$ ", keyboard_type=ft.KeyboardType.NUMBER, autofocus=True,
            value=fmt.money_input(item.total_cent) if item else "",
        )
        concept = ft.TextField(
            label=texts["concepto"], capitalization=ft.TextCapitalization.SENTENCES,
            value=item.concepto if item else "",
        )

        def pick(name: str):
            def handler(e):
                concept.value, concept.error = name, None
                concept.update()
            return handler

        chips = ft.Row([ft.Chip(label=ft.Text(n), on_click=pick(n)) for n in concepts],
                       wrap=True, spacing=6)
        original_date = fmt.date_input(item.ocurrido_en) if item else None
        when = ft.TextField(
            label=texts["fecha"], hint_text="DD/MM/AAAA", keyboard_type=ft.KeyboardType.DATETIME,
            value=original_date or fmt.date_input(date.today()), expand=True,
        )
        note = ft.TextField(label="Nota", multiline=True, max_lines=3,
                            value=(item.nota or "") if item else "")
        person = PersonField(people, item.persona if item else None)

        def pick_date(e):
            def on_date(ev):
                if ev.control.value:
                    when.value, when.error = fmt.date_input(fmt.picked_date(ev.control.value)), None
                    when.update()

            try:
                current = fmt.parse_date(when.value) or date.today()
            except ValidationError:
                current = date.today()
            app.page.show_dialog(ft.DatePicker(
                value=datetime(current.year, current.month, current.day), on_change=on_date,
                first_date=datetime(2000, 1, 1), last_date=datetime(2100, 12, 31),
            ))

        async def save(e):
            total.error = when.error = None
            field = total
            try:
                amount = fmt.parse_money(total.value)
                field = when
                chosen = fmt.parse_date(when.value) or date.today()
            except ValidationError as exc:
                field.error = str(exc)
                app.page.update()
                return
            occurred: Any = item.ocurrido_en if item and when.value.strip() == original_date else chosen
            data = OffBudgetInput(str(amount), concept.value or "", ocurrido_en=occurred,
                                  persona=person.value if tipo == EXTRA else None, nota=note.value)
            if item is None:
                ok, _ = await app.call(app.ctrl.add_off_budget, tipo, data)
            else:
                ok, _ = await app.call(app.ctrl.update_off_budget, item.id, data)
            if ok:
                app.page.pop_dialog()
                app.toast("Guardado" if item is None else "Actualizado")
                await app.refresh()

        app.page.show_dialog(ft.AlertDialog(
            modal=True,
            title=ft.Text(texts["nuevo"] if item is None else texts["editar"]),
            content=ft.Container(
                ft.Column(
                    [
                        # Los extras casi nunca se repiten: sus atajos solo estorban.
                        total, concept, *([chips] if tipo == SERVICIO else []),
                        *(person.controls if tipo == EXTRA else []),
                        ft.Row([when, ft.IconButton(ft.Icons.CALENDAR_MONTH, on_click=pick_date)]),
                        note,
                    ],
                    tight=True, spacing=10,
                ),
                width=420,
            ),
            scrollable=True,
            actions=[ft.TextButton("Cancelar", on_click=lambda e: app.page.pop_dialog()),
                     ft.FilledButton("Guardar", on_click=save)],
        ))


class PersonField:
    """Quién hizo el gasto (opcional).

    Sin registros es un campo de texto. Con registros es una lista desplegable con las
    personas ya usadas, más "Otra persona…" para escribir una nueva.
    """

    def __init__(self, people: list[str], current: str | None) -> None:
        self.text = ft.TextField(label="Quién hizo el gasto (opcional)" if not people else "Nombre",
                                 capitalization=ft.TextCapitalization.WORDS, visible=not people)
        self.dropdown = ft.Dropdown(
            label="Quién hizo el gasto (opcional)", value=current or _NOBODY, expand=True,
            options=[ft.DropdownOption(key=_NOBODY, text=SIN_PERSONA),
                     *[ft.DropdownOption(key=n, text=n) for n in people],
                     ft.DropdownOption(key=_OTHER, text="Otra persona…")],
            on_select=self._on_select,
        ) if people else None

    def _on_select(self, e) -> None:
        self.text.visible = self.dropdown.value == _OTHER
        self.text.update()

    @property
    def controls(self) -> list[ft.Control]:
        return [ft.Row([self.dropdown]), self.text] if self.dropdown else [self.text]

    @property
    def value(self) -> str | None:
        if self.dropdown is None or self.dropdown.value == _OTHER:
            return self.text.value or None
        return self.dropdown.value or None

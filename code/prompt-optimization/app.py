"""Flet UI for the document labeling and prompt optimization workspace."""

from __future__ import annotations

import argparse
import asyncio
import csv
import io
import json
import os
import re
import secrets
from bisect import bisect_right
from collections import defaultdict, deque
from copy import deepcopy
from datetime import datetime, timezone
from inspect import isawaitable
from tempfile import TemporaryDirectory

import flet as ft
from flet import canvas as cv
from flet_web.fastapi.flet_app import FletApp

from document_upload import MAX_FILE_BYTES, MAX_FILES, UploadDocuments
from lab import (
    DEMO_EVALUATOR_NAME, IF_CONSTANTS, IF_NA, QUICK_TEST_LIMIT, LabError, Workspace,
    ordered_nodes, ranked_validation_runs, render_prompt,
)


# Ink on warm paper, with mint reserved for active workflow and graph output.
NAVY = "#142635"
NAV_ACTIVE = "#254251"
NAV_MUTED = "#AABBC4"
PAPER = "#F6F5F0"
WHITE = "#FFFFFF"
INK = "#172D3B"
MUTED = "#53656D"
RULE = "#D8E0DE"
SUBTLE = "#EFF3F2"
TEAL = "#126153"
MINT = "#B7F1DA"
PALE = "#E8F5EE"
INDIGO = "#4D5189"
LAVENDER = "#EEEDF8"
RED = "#8D3433"
BLUSH = "#F9EDEB"
GOLD = "#74520F"
CREAM = "#FAF0D7"
DEMO_SURFACE = "#FFF0E3"
DEMO_BORDER = "#D79765"
DEMO_INK = "#7D390E"

NAV = {
    "documents": ("Documents", ft.Icons.DESCRIPTION_OUTLINED),
    "rubric": ("Rubric", ft.Icons.ACCOUNT_TREE_OUTLINED),
    "evaluation": ("Evaluation", ft.Icons.SHOW_CHART_ROUNDED),
    "project": ("Project", ft.Icons.SETTINGS_OUTLINED),
}
KINDS = {"question": "Question", "and": "AND", "or": "OR", "ifthen": "IF"}
KIND_ICONS = {
    "question": ft.Icons.HELP_OUTLINE_ROUNDED,
    "and": ft.Icons.CALL_MERGE_ROUNDED,
    "or": ft.Icons.CALL_MERGE_ROUNDED,
    "ifthen": ft.Icons.ALT_ROUTE_ROUNDED,
}
GATE_RULES = (
    ("AND", "Any No", "No"),
    ("", "All Yes", "Yes"),
    ("", "Otherwise", "N/A"),
    ("OR", "Any Yes", "Yes"),
    ("", "All No", "No"),
    ("", "Otherwise", "N/A"),
    ("IF", "Condition is Yes", "THEN result"),
    ("", "Condition is No", "ELSE result"),
    ("", "Condition is N/A", "N/A"),
)
# IF input slots keep their labels and wire styles even with disconnected inputs.
IF_STYLES = (
    (GOLD, "#F9D98D", [1, 4]),
    (TEAL, "#8BE2C7", None),
    (INDIGO, "#C6BFF4", [5, 4]),
)
IF_NODE_HEIGHT = 106
IF_THEN_Y = 68
IF_ELSE_Y = 93
IF_CONTROL_INSET = 26
FIELDS = (
    ("question", "Question", "Ask one yes/no question about the document."),
    ("context", "Context", "Definitions, scope, and any decision rules."),
    ("examples", "Few-shot examples", "Examples with the intended answers."),
    ("scenarios", "Scenarios", "Situations the evaluator should recognize."),
    ("non_examples", "Non-examples", "Near misses that should not count."),
)
LABELS = {
    None: ("Unlabeled", MUTED, SUBTLE),
    "yes": ("Yes", TEAL, PALE),
    "no": ("No", RED, BLUSH),
    "na": ("N/A", INDIGO, LAVENDER),
}
SPLITS = {
    "unassigned": ("Unassigned", MUTED, SUBTLE),
    "train": ("Training", INDIGO, LAVENDER),
    "validation": ("Validation", TEAL, PALE),
    "test": ("Held-out test", GOLD, CREAM),
}
SPLIT_OPTIONS = [(key, style[0]) for key, style in SPLITS.items()]
QUICK_TEST_SPLITS = ("train", "unassigned", "validation")
VALIDATION_GUIDANCE = "In Documents, assign documents to Validation and save labels for this indicator."
ID_PATTERN = re.compile(r"[A-Za-z][A-Za-z0-9_-]*")


def action(callback, *args):
    """Keep UI mutations on the page loop, including async run handlers."""

    async def handler(_):
        result = callback(*args)
        if isawaitable(result):
            await result

    return handler


def change(callback, *, dropdown=False):
    async def handler(event):
        value = event.data if dropdown and isinstance(event.data, str) else event.control.value
        callback(value)

    return handler


def text(value, size=14, color=INK, bold=False, **kwargs):
    return ft.Text(
        str(value), size=size, color=color,
        weight=ft.FontWeight.W_700 if bold else None, **kwargs,
    )


def eyebrow(value, color=TEAL):
    return text(value, 11, color, True, style=ft.TextStyle(letter_spacing=1.25))


def trunc(value, size=14, color=INK, bold=False, *, italic=False):
    return text(value, size, color, bold, italic=italic, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS)


def column(*controls, spacing=12, **kwargs):
    return ft.Column(
        list(controls), spacing=spacing,
        horizontal_alignment=ft.CrossAxisAlignment.STRETCH, **kwargs,
    )


def wrap(*controls, spacing=8):
    return ft.Row(list(controls), spacing=spacing, wrap=True, run_spacing=spacing)


def panel(*controls, padding=20, color=WHITE, **kwargs):
    return ft.Container(
        column(*controls), padding=padding, bgcolor=color,
        border=ft.Border.all(1, RULE), border_radius=16, **kwargs,
    )


def demo_box(title, description, *controls):
    return ft.Container(
        column(
            eyebrow(title, DEMO_INK),
            text(description, 13, DEMO_INK),
            *controls,
            spacing=6,
        ),
        padding=12,
        bgcolor=DEMO_SURFACE,
        border=ft.Border.all(1, DEMO_BORDER),
        border_radius=10,
    )


def divider():
    return ft.Divider(height=1, color=RULE)


def tag(value, color=TEAL, bg=PALE):
    return ft.Container(
        text(value, 11, color, True),
        padding=ft.Padding.symmetric(horizontal=9, vertical=4),
        bgcolor=bg, border_radius=7,
    )


def constant_option(key, label):
    display, color, background = LABELS[label]
    return ft.DropdownOption(
        key=key, text=f"{display} (constant)",
        content=ft.Row([
            ft.Container(
                text(display.upper(), 11, color, True),
                padding=ft.Padding.symmetric(horizontal=10, vertical=4),
                bgcolor=background, border_radius=24,
            ),
            text("Constant", 12, MUTED),
        ], spacing=8, tight=True),
    )


def button(label, callback, *args, icon=None, primary=False, plain=False, **kwargs):
    handler = action(callback, *args) if callback is not None else None
    style = ft.ButtonStyle(
        shape=ft.RoundedRectangleBorder(radius=9),
        text_style=ft.TextStyle(size=13, weight=ft.FontWeight.W_600),
        padding=ft.Padding.symmetric(horizontal=13, vertical=10),
    )
    if primary:
        return ft.FilledButton(
            label, icon=icon, bgcolor=TEAL, color=WHITE, style=style,
            on_click=handler, **kwargs,
        )
    style.color = TEAL
    if plain:
        return ft.TextButton(label, icon=icon, style=style, on_click=handler, **kwargs)
    style.side = ft.BorderSide(1, RULE)
    return ft.OutlinedButton(
        label, icon=icon, style=style, on_click=handler, **kwargs,
    )


def tile(content, callback, *args, selected=False, tooltip=None, **kwargs):
    return ft.OutlinedButton(
        content=content, on_click=action(callback, *args), tooltip=tooltip,
        style=ft.ButtonStyle(
            bgcolor=PALE if selected else WHITE, color=INK,
            side=ft.BorderSide(1, "#83B9A7" if selected else RULE),
            shape=ft.RoundedRectangleBorder(radius=10),
            padding=ft.Padding.symmetric(vertical=9, horizontal=11),
            alignment=ft.Alignment.CENTER_LEFT,
        ),
        **kwargs,
    )


def icon_button(icon, label, callback, *args, **kwargs):
    return ft.IconButton(
        icon=icon, tooltip=label, icon_size=19, icon_color=TEAL,
        visual_density=ft.VisualDensity.COMPACT, on_click=action(callback, *args), **kwargs,
    )


def input_border():
    return {
        ft.ControlState.DEFAULT: ft.OutlineInputBorder(border_radius=9, side=ft.BorderSide(1, RULE)),
        ft.ControlState.FOCUSED: ft.OutlineInputBorder(border_radius=9, side=ft.BorderSide(2, TEAL)),
    }


def field(label, value="", callback=None, *, lines=1, hint=None, **kwargs):
    return ft.TextField(
        label=label, value=value, hint_text=hint,
        multiline=lines > 1, min_lines=lines if lines > 1 else None,
        max_lines=max(lines, 7) if lines > 1 else 1, text_size=14,
        border=input_border(),
        cursor_color=TEAL, filled=True, fill_color="#FBFCFA",
        on_change=change(callback) if callback else None, **kwargs,
    )


def select(label, value, options, callback, **kwargs):
    return ft.Dropdown(
        label=label, value=value,
        options=[option if isinstance(option, ft.DropdownOption) else ft.DropdownOption(*option) for option in options],
        on_select=change(callback, dropdown=True), text_size=13,
        border=input_border(),
        expanded_insets=ft.Padding.all(0), menu_height=300, **kwargs,
    )


def connection_select(label, value, options, callback, **kwargs):
    disconnected = ft.DropdownOption(
        key="", text="Not connected", content=text("Not connected", 13, MUTED, italic=True),
    )
    return select(
        label, value, [disconnected, *options], callback,
        text_style=ft.TextStyle(size=13, color=MUTED, italic=True) if value == "" else None,
        **kwargs,
    )


def heading(title, subtitle=None):
    return column(
        text(title, 18, INK, True),
        *([text(subtitle, 13, MUTED)] if subtitle else []), spacing=4,
    )


def empty(icon, title, detail):
    return ft.Container(
        column(ft.Icon(icon, size=24, color=TEAL), text(title, 15, INK, True), text(detail, 13, MUTED), spacing=7),
        padding=16, border_radius=10, bgcolor=SUBTLE,
    )


def when(value):
    dt = datetime.fromisoformat(value)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def stamp(value):
    return when(value).astimezone(timezone.utc).strftime("%b %d, %Y · %H:%M UTC")


def parse_import(mode, title, body):
    if mode == "single":
        items = [{"title": title, "text": body}]
    elif mode == "json":
        items = json.loads(body)
    else:
        reader = csv.DictReader(io.StringIO(body.lstrip("\ufeff")), strict=True)
        if reader.fieldnames != ["title", "text"] and set(reader.fieldnames or ()) != {"title", "text"}:
            raise ValueError("Use a CSV header with the columns title and text.")
        items = list(reader)

    if not isinstance(items, list) or not items:
        raise ValueError("Provide at least one document. JSON must be an array.")
    for index, item in enumerate(items, 1):
        if (
            not isinstance(item, dict) or None in item
            or any(not isinstance(item.get(key), str) or not item[key].strip() for key in ("title", "text"))
        ):
            raise ValueError(f"Document {index} needs a non-empty title and text.")
    return [{"title": item["title"].strip(), "text": item["text"]} for item in items]


def graph_layers(nodes):
    """Lay out shared dependencies once, without requiring a valid draft."""
    ids = {node["id"] for node in nodes}
    prerequisites, consumers = {}, defaultdict(list)
    for node in nodes:
        key = node["id"]
        prerequisites[key] = set(node.get("inputs", [])) & ids
        for source in prerequisites[key]:
            consumers[source].append(key)
    queue = deque(node["id"] for node in nodes if not prerequisites[node["id"]])
    depth = dict.fromkeys(ids, 0)
    resolved = set()
    while queue:
        key = queue.popleft()
        resolved.add(key)
        for other in consumers[key]:
            depth[other] = max(depth[other], depth[key] + 1)
            prerequisites[other].remove(key)
            if not prerequisites[other]:
                queue.append(other)
    groups = defaultdict(list)
    next_depth = max((depth[key] for key in resolved), default=-1) + 1
    for node in nodes:
        key = node["id"]
        if key not in resolved:
            depth[key] = next_depth
            next_depth += 1
        groups[depth[key]].append(node)
    return [groups[index] for index in sorted(groups)]


def if_inputs(inputs):
    """Read three slots without changing a stored two-input IF."""
    slots = [*inputs[:3], "", "", ""]
    return [slots[0], slots[1] or IF_NA, slots[2] or IF_NA]


def stroke(color, width=1, dash=None):
    return ft.Paint(
        color=color, stroke_width=width, style=ft.PaintingStyle.STROKE,
        stroke_cap=ft.StrokeCap.ROUND, stroke_dash_pattern=dash,
    )


def arrow_tip(x, y, paint, *, down=False):
    if down:
        return [cv.Line(x - 4, y - 5, x, y, paint), cv.Line(x + 4, y - 5, x, y, paint)]
    return [cv.Line(x - 5, y - 4, x, y, paint), cv.Line(x - 5, y + 4, x, y, paint)]


def if_card_content(width, key, inputs, sources, fill):
    valve = width - IF_CONTROL_INSET
    then_y, else_y = IF_THEN_Y, IF_ELSE_Y
    control, when_yes, when_no = [stroke(ink, 1.7, dash) for ink, _, dash in IF_STYLES]
    outlet = stroke(NAVY, 1.9)
    shapes = [
        cv.Line(valve, 1, valve, then_y - 11, control),
        *arrow_tip(valve, then_y - 11, stroke(GOLD, 1.6), down=True),
        cv.Line(1, then_y, valve, then_y, when_yes),
        cv.Path([
            cv.Path.MoveTo(1, else_y),
            cv.Path.LineTo(valve - 33, else_y),
            cv.Path.CubicTo(valve - 11, else_y, valve - 13, then_y, valve, then_y),
        ], when_no),
        cv.Circle(valve, then_y, 9, outlet),
        cv.Line(valve, then_y, width - 1, then_y, outlet),
        *arrow_tip(width - 3, then_y, outlet),
    ]
    for slot, (x, y) in enumerate(((valve, 4), (4, then_y), (4, else_y))):
        ink, _, _ = IF_STYLES[slot]
        supplied = inputs[slot] in sources or (slot > 0 and inputs[slot] in IF_CONSTANTS)
        shapes.extend([
            cv.Circle(x, y, 3, ft.Paint(color=ink if supplied else fill)),
            cv.Circle(x, y, 3, stroke(ink, 1.2)),
        ])

    return ft.Stack([
        cv.Canvas(shapes, width=width, height=IF_NODE_HEIGHT),
        text(key, 13, NAVY, True, left=10, top=5, width=valve - 18,
             max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
        text("IF SELECTOR", 9, NAVY, True, left=10, top=23),
        text("IF", 9, GOLD, True, left=valve - 17, top=then_y - 24),
        text(if_branch_label("THEN", inputs[1]), 9, TEAL, True, left=10, top=53),
        text(if_branch_label("ELSE", inputs[2]), 9, INDIGO, True, left=10, top=78),
    ], width=width, height=IF_NODE_HEIGHT)


def if_branch_label(role, source):
    if source in IF_CONSTANTS:
        return f"{role} = {LABELS[IF_CONSTANTS[source]][0].upper()}"
    return role


def canvas_text(x, y, value, *, color=MUTED, size=11, bold=False, alignment=ft.Alignment.CENTER):
    return cv.Text(x, y, value, alignment=alignment, style=ft.TextStyle(
        size=size, color=color, weight=ft.FontWeight.W_700 if bold else None,
    ))


def compact(value):
    return " ".join(value.split())


def matches_query(query, *values):
    haystack = " ".join(map(str, values)).casefold()
    return all(term in haystack for term in query.casefold().split())


def quick_test_defaults(documents):
    """Prefer uncovered labels and splits before adding redundant examples."""
    # Use per-group queues to pick a varied sample without sorting the corpus.
    groups = defaultdict(deque)
    for doc in documents:
        groups[doc["label"], doc["split"]].append(doc["id"])
    selected, labels, splits = [], set(), set()
    while groups and len(selected) < QUICK_TEST_LIMIT:
        def priority(group):
            label, split = group
            new_label, new_split = label not in labels, split not in splits
            return new_label + new_split, new_label, -QUICK_TEST_SPLITS.index(split)

        group = max(groups, key=priority)
        selected.append(groups[group].popleft())
        if not groups[group]:
            del groups[group]
        labels.add(group[0])
        splits.add(group[1])
    return selected


def document_passages(source):
    """Return readable anchors as character ranges into the unchanged source."""
    lines = [line.span() for line in re.finditer(r"[^\r\n]+", source) if line[0].strip()]
    # Ordinarily each line gets an anchor. Group very line-dense documents to
    # avoid sending thousands of controls at once to the client.
    stride = max(1, (len(lines) + 799) // 800)
    for i in range(0, len(lines), stride):
        start = lines[i][0]
        end = lines[min(i + stride, len(lines)) - 1][1]
        while end - start > 760:
            # A long unbroken paragraph still needs useful places to attach notes.
            cuts = list(re.finditer(r"\s+", source[start + 380:start + 760]))
            stop = start + (380 + cuts[-1].end() if cuts else 760)
            if source[start:stop].strip():
                yield start, stop
            start = stop
        if source[start:end].strip():
            yield start, end


def selection_range(source, start, end):
    """Translate Flutter's UTF-16 offsets to Python string indices."""
    encoded = source.encode("utf-16-le")
    if not 0 <= start < end <= len(encoded) // 2:
        return None
    try:
        left = len(encoded[:start * 2].decode("utf-16-le"))
        right = len(encoded[:end * 2].decode("utf-16-le"))
    except UnicodeDecodeError:
        return None
    return (left, right) if source[left:right].strip() else None


class LabUI:
    def __init__(self, page, store, *, upload_dir=None):
        self.page = page
        self.store = store
        self.editor = store.role == "editor"
        self.view = "documents"
        self.doc_id = None
        self.annotation_drafts = {}
        self.document_tab = "source"
        self.refresh_documents()

        if self.editor:
            self.browser = page.web or isinstance(page.session.connection, FletApp)
            self.uploader = UploadDocuments(
                page, store.add_documents, self.documents_added,
                lambda message: self.notify(message, error=True), upload_dir=upload_dir,
            )
            self.project = store.project()
            self.project_form = dict(self.project)
            self.indicator_id = None
            self.rubric_sessions = {}
            self.run_busy = False
            self.run_job = None
            self.run_feedback = {}
            self.preview_results = {}

        page.title = "Prompt Lab"
        page.padding = 0
        page.bgcolor = PAPER
        page.theme_mode = ft.ThemeMode.LIGHT
        page.theme = ft.Theme(use_material3=True, color_scheme_seed=TEAL)
        self.surface = ft.Container(width=1360)
        self.scroll = ft.Column(
            [self.surface], expand=True, spacing=0, scroll=ft.ScrollMode.AUTO,
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
        )
        self.desk = ft.Container(width=1360, expand=True)
        self.fixed = ft.Column(
            [self.desk], expand=True, horizontal_alignment=ft.CrossAxisAlignment.CENTER,
        )
        self.root = column(expand=True, spacing=0)
        self.layout = None
        self.fixed_layout = None
        page.on_resize = self.resize
        self.render()
        page.add(self.root)

    def measure(self):
        width = self.page.width or 1200
        side = width >= 984
        available = width - (224 if side else 0)
        return side, available >= 760, available >= 520

    async def resize(self, _):
        if self.measure() != self.layout:
            self.render()

    def render(self):
        layout = self.measure()
        side, self.split, self.roomy = layout
        fixed = self.view == "documents"
        if layout != self.layout or fixed != self.fixed_layout:
            viewport = self.fixed if fixed else self.scroll
            self.root.controls = (
                [ft.Row([self.chrome_slot(), viewport], spacing=0, expand=True,
                         vertical_alignment=ft.CrossAxisAlignment.STRETCH)]
                if side else [self.chrome_slot(), viewport]
            )
            self.layout = layout
            self.fixed_layout = fixed
        self.chrome.content = self.navigation(side)
        surface = self.desk if fixed else self.surface
        surface.padding = ft.Padding(
            top=(20 if fixed else 28) if self.roomy else (10 if fixed else 20),
            left=30 if self.roomy else 14, right=30 if self.roomy else 14,
            bottom=(18 if self.roomy else 10) if fixed else 35,
        )
        surface.content = {
            "documents": self.documents_view,
            "rubric": self.rubric_view,
            "evaluation": self.evaluation_view,
            "project": self.project_view,
        }[self.view]()

    def chrome_slot(self):
        self.chrome = ft.Container(bgcolor=NAVY)
        return self.chrome

    async def go(self, view):
        if not self.editor or view == self.view:
            return
        self.view = view
        self.refresh_documents()
        if view in {"rubric", "evaluation"}:
            self.refresh_scope()
        self.render()
        if view != "documents":
            await self.scroll_to()

    async def scroll_to(self, key=None):
        self.page.update()
        if key:
            await self.scroll.scroll_to(scroll_key=key, duration=230)
        else:
            await self.scroll.scroll_to(offset=0)

    def navigation(self, side):
        brand = ft.Row(
            [
                ft.Container(
                    ft.Icon(ft.Icons.HUB_OUTLINED, size=20, color=NAVY), bgcolor=MINT,
                    padding=8, border_radius=10,
                ),
                column(text("Prompt Lab", 17, WHITE, True),
                       eyebrow("WORKSPACE" if self.editor else "LABELING DESK", NAV_MUTED), spacing=1),
            ],
            spacing=10,
        )
        nav = []
        if self.editor:
            for key, (name, icon) in NAV.items():
                active = self.view == key
                color = MINT if active else NAV_MUTED
                content = (
                    ft.Row([ft.Icon(icon, size=18, color=color), text(name, 14, WHITE if active else color, active)])
                    if side else
                    ft.Column([ft.Icon(icon, size=18, color=color), text(name, 10, color, active)],
                              spacing=2, tight=True, horizontal_alignment=ft.CrossAxisAlignment.CENTER)
                )
                nav.append(ft.TextButton(
                    content, on_click=action(self.go, key), expand=None if side else True,
                    style=ft.ButtonStyle(
                        bgcolor=NAV_ACTIVE if active else NAVY,
                        alignment=ft.Alignment.CENTER_LEFT if side else ft.Alignment.CENTER,
                        shape=ft.RoundedRectangleBorder(radius=9),
                        padding=ft.Padding.symmetric(horizontal=10 if side else 0, vertical=9 if side else 6),
                    ),
                ))
        role = "Editor" if self.editor else "Labeler"
        if side:
            self.chrome.width = 224
            self.chrome.padding = ft.Padding.symmetric(horizontal=16, vertical=24)
            return column(
                brand,
                ft.Container(height=15),
                eyebrow("WORKBENCH" if self.editor else "REVIEW QUEUE", NAV_MUTED),
                *(nav or [ft.Container(
                    ft.Row([ft.Icon(NAV["documents"][1], size=18, color=MINT), text("Documents", 14, WHITE, True)]),
                    padding=10, bgcolor=NAV_ACTIVE, border_radius=9,
                )]),
                ft.Container(expand=True),
                ft.Divider(height=1, color=NAV_ACTIVE),
                wrap(tag(role, MINT, NAV_ACTIVE), text("Access mode", 11, NAV_MUTED)),
                spacing=8,
            )
        self.chrome.width = None
        self.chrome.padding = ft.Padding(left=12, right=12, top=10, bottom=8)
        return column(
            ft.Row([brand, tag(role, MINT, NAV_ACTIVE)], alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
            *([ft.Row(nav, spacing=4)] if nav else []), spacing=8,
        )

    def hero(self, kicker, title, summary, *buttons):
        copy = column(
            eyebrow(kicker), text(title, 34 if self.roomy else 28, INK, True),
            text(summary, 14, MUTED), spacing=4,
        )
        if buttons and self.split:
            copy.expand = True
            return ft.Row([copy, wrap(*buttons)], spacing=20, vertical_alignment=ft.CrossAxisAlignment.END)
        return column(copy, *([wrap(*buttons)] if buttons else []))

    def notify(self, message, *, error=False):
        self.page.update()
        self.page.show_dialog(ft.SnackBar(
            text(message, 14, WHITE), bgcolor=RED if error else NAVY,
            show_close_icon=True, duration=5500 if error else 2500,
        ))

    def modal(self, title, *controls, submit, confirm, icon=None):
        error = text("", 13, RED, visible=False)
        form = column(*controls, error, width=450)

        def apply():
            try:
                complete = submit()
            except (LabError, ValueError, csv.Error) as exc:
                error.value = str(exc)
                error.visible = True
                return
            self.page.pop_dialog()
            if complete:
                complete()
                self.page.update()

        self.page.show_dialog(ft.AlertDialog(
            title=text(title, 21, INK, True), content=form, bgcolor=WHITE,
            modal=True, scrollable=True, inset_padding=ft.Padding.symmetric(horizontal=16, vertical=20),
            actions=[button("Cancel", self.page.pop_dialog, plain=True),
                     button(confirm, apply, primary=True, icon=icon)],
        ))

    # Documents and manual ground truth

    def refresh_documents(self):
        self.docs = self.store.documents()
        self.indicators = self.store.indicators()
        self.label_counts = self.store.annotation_counts()
        if not any(doc["id"] == self.doc_id for doc in self.docs):
            self.doc_id = self.docs[0]["id"] if self.docs else None

    def documents_view(self):
        header = ft.Row([
            text("Documents", 28 if self.roomy else 22, INK, True, expand=True),
            *([self.upload_button()] if self.editor else []),
        ], spacing=8)
        if self.doc_id is None:
            return column(
                header,
                panel(
                    empty(
                        ft.Icons.DESCRIPTION_OUTLINED, "No documents to review",
                        "Upload a set of documents or paste content to begin."
                        if self.editor else "Documents will appear here when an editor adds them.",
                    ),
                    wrap(
                        *([button("Paste documents", self.import_documents, plain=True)] if self.editor else []),
                        button("Refresh", self.reload_documents, icon=ft.Icons.REFRESH_ROUNDED, plain=True),
                    ),
                ),
            )

        index = next(i for i, doc in enumerate(self.docs) if doc["id"] == self.doc_id)
        doc = self.docs[index]
        self.current_annotations = self.store.annotations(doc["id"])
        self.mobile_indicator_label = None
        tabs = []
        if not self.split:
            self.mobile_indicator_label = text("", 13, TEAL, True)
            self.document_tabs = ft.Row([
                tile(text("Source", 13, TEAL, True), self.switch_document_tab, "source",
                     selected=self.document_tab == "source", expand=True),
                tile(self.mobile_indicator_label, self.switch_document_tab, "indicators",
                     selected=self.document_tab == "indicators", expand=True),
            ], spacing=8)
            tabs = [self.document_tabs]

        # Toggling reuses the current panes and draft fields instead of reloading data.
        self.source = self.source_pane(doc)
        self.labels = self.annotation_pane(doc["id"])
        self.document_panes = ft.Row(
            [self.source, self.labels], expand=True, spacing=12,
            vertical_alignment=ft.CrossAxisAlignment.STRETCH,
        )
        if not self.split:
            self.source.visible = self.document_tab == "source"
            self.labels.visible = self.document_tab == "indicators"
        return column(header, self.document_toolbar(doc, index), *tabs, self.document_panes, spacing=10)

    def document_toolbar(self, doc, index):
        prev_id = self.docs[index - 1]["id"] if index else None
        next_id = self.docs[index + 1]["id"] if index + 1 < len(self.docs) else None
        jump = (
            button("Jump to document", self.jump_to_document, icon=ft.Icons.SEARCH_ROUNDED)
            if self.roomy else
            icon_button(ft.Icons.SEARCH_ROUNDED, "Jump to document", self.jump_to_document)
        )
        position = f"DOCUMENT {index + 1} / {len(self.docs)}" if self.roomy else f"{index + 1}/{len(self.docs)}"
        position_label = trunc(position, 11, MUTED, True)
        position_label.expand = True
        split = doc["split"]
        split_badge = tag(*SPLITS[split])
        if self.editor:
            split_badge = ft.PopupMenuButton(
                content=ft.Container(
                    ft.Row([
                        text(SPLITS[split][0], 11, SPLITS[split][1], True),
                        ft.Icon(ft.Icons.EXPAND_MORE_ROUNDED, size=14, color=SPLITS[split][1]),
                    ], spacing=2, tight=True),
                    padding=ft.Padding.symmetric(horizontal=7, vertical=3),
                    bgcolor=SPLITS[split][2], border_radius=7,
                ),
                items=[
                    ft.PopupMenuItem(
                        content=label, checked=key == split,
                        on_click=action(self.change_document_split, doc["id"], key),
                    )
                    for key, label in SPLIT_OPTIONS
                ],
                tooltip="Change document split", padding=0,
                menu_position=ft.PopupMenuPosition.UNDER, bgcolor=WHITE,
            )
        return ft.Container(
            ft.Row([
                icon_button(ft.Icons.CHEVRON_LEFT_ROUNDED, "Previous document", self.open_document, prev_id,
                            disabled=prev_id is None),
                icon_button(ft.Icons.CHEVRON_RIGHT_ROUNDED, "Next document", self.open_document, next_id,
                            disabled=next_id is None),
                column(
                    ft.Row([position_label, split_badge], spacing=5),
                    text(
                        doc["title"], 16, INK, True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS,
                        tooltip=doc["title"],
                    ),
                    spacing=1, expand=True,
                ),
                jump,
                icon_button(ft.Icons.REFRESH_ROUNDED, "Refresh documents and annotations", self.reload_documents),
            ], spacing=4 if not self.roomy else 8),
            bgcolor=WHITE, border=ft.Border.all(1, RULE), border_radius=12,
            padding=ft.Padding.symmetric(horizontal=5 if not self.roomy else 10, vertical=5),
        )

    def change_document_split(self, doc_id, split):
        if not self.editor:
            return
        try:
            self.store.set_document_split(doc_id, split)
        except LabError as exc:
            self.notify(str(exc), error=True)
            return
        self.reload_documents()
        self.notify(f"Document split updated · {SPLITS[split][0]}.")

    def open_document(self, doc_id):
        if doc_id is not None and doc_id != self.doc_id:
            self.doc_id = doc_id
            self.render()

    def jump_to_document(self):
        results = ft.ListView(height=min(292, max(95, int((self.page.height or 740) * .38))), spacing=6)
        query, split_filter = "", "all"

        def pick(doc_id):
            self.page.pop_dialog()
            self.open_document(doc_id)
            self.page.update()

        def filter_results():
            results.controls = [
                tile(
                    ft.Row([
                        text(f"{index:02d}", 11, MUTED, True),
                        column(
                            text(doc["title"], 13, INK, True, max_lines=2, overflow=ft.TextOverflow.ELLIPSIS),
                            text(SPLITS[doc["split"]][0], 11, SPLITS[doc["split"]][1], True),
                            spacing=2, expand=True,
                        ),
                        tag(f"{self.label_counts.get(doc['id'], 0)}/{len(self.indicators)}"),
                    ], spacing=9),
                    pick, doc["id"], selected=doc["id"] == self.doc_id, tooltip=doc["title"],
                )
                for index, doc in enumerate(self.docs, 1)
                if (split_filter == "all" or doc["split"] == split_filter)
                and matches_query(query, index, doc["title"], doc["split"], SPLITS[doc["split"]][0])
            ] or [text("No matching documents.", 13, MUTED)]

        def search(value):
            nonlocal query
            query = value or ""
            filter_results()

        def set_filter(value):
            nonlocal split_filter
            split_filter = value or "all"
            filter_results()

        filter_results()
        self.page.show_dialog(ft.AlertDialog(
            title=text("Jump to document", 21, INK, True),
            content=column(
                field("Search by title, number or split", callback=search, autofocus=True,
                      prefix_icon=ft.Icons.SEARCH_ROUNDED),
                select("Document split", "all", [("all", "All splits"), *SPLIT_OPTIONS], set_filter),
                text("Counts show saved labels out of all indicators.", 12, MUTED), results, width=450,
            ),
            actions=[button("Close", self.page.pop_dialog, plain=True)],
            scrollable=True, bgcolor=WHITE, inset_padding=ft.Padding.symmetric(horizontal=16, vertical=16),
        ))

    def switch_document_tab(self, tab):
        if tab != self.document_tab:
            self.document_tab = tab
            # Reuse the existing controls so a toggle does not reload data or fields.
            for item, selected in zip(self.document_tabs.controls, (tab == "source", tab == "indicators")):
                item.style.bgcolor = PALE if selected else WHITE
                item.style.side = ft.BorderSide(1, "#83B9A7" if selected else RULE)
            self.source.visible = tab == "source"
            self.labels.visible = tab == "indicators"

    @staticmethod
    def desk_pane(header, body, *, flex, color=WHITE):
        return ft.Container(
            column(
                ft.Container(header, padding=ft.Padding.symmetric(horizontal=14, vertical=9)),
                divider(), body, spacing=0,
            ),
            expand=flex, bgcolor=color, border=ft.Border.all(1, RULE), border_radius=14,
            clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
        )

    def source_pane(self, doc):
        self.passage_list = ft.ListView(expand=True, spacing=6, padding=11, scroll=ft.ScrollMode.AUTO)
        self.note_count = text("", 12, MUTED)
        self.selection_note_button = button(
            "Note selection", self.add_selection_note, plain=True, visible=False,
            tooltip="Add a note to the last selected text",
        )
        self.fill_source(doc)
        return self.desk_pane(
            column(
                ft.Row([
                    text("Source text", 16, INK, True, expand=True),
                    self.selection_note_button, self.note_count,
                ], spacing=6),
                text("Use + Note for a passage, or select words to note a specific excerpt.", 12, MUTED), spacing=3,
            ),
            self.passage_list, flex=6, color="#FBFAF6",
        )

    def fill_source(self, doc):
        self.source_selection = None
        self.selection_note_button.visible = False
        notes = self.store.document_comments(doc["id"])
        self.note_count.value = f"{len(notes)} note{'s' if len(notes) != 1 else ''}"
        source = doc["text"]
        passages = list(document_passages(source))
        ends = [end for _, end in passages]
        attached = defaultdict(list)
        for note in notes:
            index = bisect_right(ends, note["start"])
            if index < len(passages) and passages[index][0] < note["end"]:
                attached[index].append(note)
            else:
                attached[None].append(note)
        self.passage_list.controls = [
            self.source_passage(doc, start, end, i + 1, attached[i])
            for i, (start, end) in enumerate(passages)
        ] or [empty(ft.Icons.SUBJECT_ROUNDED, "No source text", "This document has no readable passages.")]
        if attached[None]:
            self.passage_list.controls.append(panel(
                heading("Other notes", "These notes are not attached to a visible passage."),
                *(self.passage_note(doc, note, quote=True) for note in attached[None]), padding=12,
            ))

    def source_passage(self, doc, start, end, number, notes):
        passage = doc["text"][start:end]

        async def select_excerpt(event):
            if self.view != "documents" or self.doc_id != doc["id"]:
                return
            span = selection_range(passage, event.selection.start, event.selection.end)
            if span:
                self.source_selection = doc, start + span[0], start + span[1]
                self.selection_note_button.visible = True

        return ft.Container(
            column(
                ft.Row([
                    eyebrow(f"PASSAGE {number:02d}", MUTED),
                    button("+ Note", self.add_passage_note, doc, start, end, number, plain=True,
                           tooltip=f"Add note to passage {number}"),
                ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
                text(passage, 15, selectable=True, on_selection_change=select_excerpt,
                     style=ft.TextStyle(height=1.48)),
                *(self.passage_note(doc, note, quote=(note["start"], note["end"]) != (start, end))
                  for note in notes),
                spacing=5,
            ),
            padding=ft.Padding(left=12, top=2, right=8, bottom=12),
            bgcolor=WHITE, border=ft.Border.all(1, RULE), border_radius=10, key=f"passage-{start}",
        )

    def add_selection_note(self):
        if self.source_selection is not None:
            self.add_passage_note(*self.source_selection, excerpt=True)

    def passage_note(self, doc, note, *, quote=False):
        excerpt = compact(doc["text"][note["start"]:note["end"]]) if quote else ""
        if len(excerpt) > 92:
            excerpt = excerpt[:89] + "…"
        return ft.Container(
            ft.Row([
                ft.Icon(ft.Icons.STICKY_NOTE_2_OUTLINED, color=GOLD, size=16),
                column(
                    *([text(f"“{excerpt}”", 12, GOLD, True, selectable=True)] if excerpt else []),
                    text(note["body"], 13, INK, selectable=True), spacing=2, expand=True,
                ),
                icon_button(ft.Icons.DELETE_OUTLINE, "Delete this note", self.delete_passage_note, doc, note),
            ], spacing=6),
            bgcolor=CREAM, border_radius=8, padding=ft.Padding(left=9, right=3, top=3, bottom=3),
        )

    def add_passage_note(self, doc, start, end, number=None, *, excerpt=False):
        body = field("Note", lines=3, autofocus=True, hint="Leave a comment on this text.")
        snippet = compact(doc["text"][start:end])
        if len(snippet) > 180:
            snippet = snippet[:177] + "…"

        def submit():
            value = (body.value or "").strip()
            if not value:
                raise LabError("Enter a note before adding it.")
            self.store.add_document_comment(doc["id"], start, end, value)
            return lambda: self.update_source(doc, "Note added.")

        self.modal(
            "Note on selected text" if excerpt else f"Note on passage {number:02d}",
            text(snippet, 13, MUTED), body,
            submit=submit, confirm="Add note",
        )

    def delete_passage_note(self, doc, note):
        def submit():
            self.store.delete_document_comment(doc["id"], note["id"])
            return lambda: self.update_source(doc, "Note deleted.")

        self.modal(
            "Delete this note?", text("The source text and indicator labels will not change.", 13, MUTED),
            submit=submit, confirm="Delete note",
        )

    def update_source(self, doc, message):
        if self.view == "documents" and self.doc_id == doc["id"]:
            self.fill_source(doc)
        self.notify(message)

    def annotation_pane(self, doc_id):
        self.annotation_progress = text("", 12, MUTED)
        self.annotation_save = button("Save labels", self.save_annotations, doc_id, primary=True)
        self.annotation_list = ft.ListView(expand=True, spacing=9, padding=11, scroll=ft.ScrollMode.AUTO)
        self.fill_annotations(doc_id)
        return self.desk_pane(
            ft.Row([
                column(text("Indicators", 16, INK, True), self.annotation_progress, spacing=3, expand=True),
                *([self.annotation_save] if self.indicators else []),
            ], spacing=5),
            self.annotation_list, flex=5,
        )

    def fill_annotations(self, doc_id):
        if self.indicators:
            self.annotation_list.controls = [
                text("N/A is out of scope. Unlabeled decisions are not scored.", 12, MUTED),
                *(self.annotation_card(doc_id, indicator) for indicator in self.indicators),
            ]
        else:
            self.annotation_list.controls = [empty(
                ft.Icons.FACT_CHECK_OUTLINED, "No indicators defined",
                "Add an indicator to start labeling documents." if self.editor
                else "An editor needs to define indicators before you can add labels.",
            )]
            if self.editor:
                self.annotation_list.controls.append(button(
                    "Add indicator", self.edit_indicator, icon=ft.Icons.ADD,
                ))
        self.update_annotation_progress(doc_id)

    def update_annotation_progress(self, doc_id):
        total = len(self.indicators)
        count = self.label_counts.get(doc_id, 0)
        dirty = sum(key[0] == doc_id for key in self.annotation_drafts)
        self.annotation_progress.value = (
            f"{count} of {total} labels saved" + (f" · {dirty} unsaved" if dirty else "")
            if total else "No labels to record yet"
        )
        self.annotation_save.disabled = not dirty
        if self.mobile_indicator_label is not None:
            self.mobile_indicator_label.value = f"Indicators · {count}/{total}" + (" *" if dirty else "")

    def annotation_card(self, doc_id, indicator):
        key = doc_id, indicator["id"]
        stored = self.current_annotations.get(indicator["id"], {})
        current = stored.get("label"), stored.get("explanation", "")
        basis, (label, explanation) = self.annotation_drafts.get(key, (current, current))
        dirty = text("Unsaved", 11, GOLD, True, visible=key in self.annotation_drafts)

        def edit(*, label=..., explanation=...):
            base, (old_label, old_explanation) = self.annotation_drafts.get(key, (current, current))
            new = old_label if label is ... else label, old_explanation if explanation is ... else explanation
            if new == base == current:
                self.annotation_drafts.pop(key, None)
            else:
                self.annotation_drafts[key] = base, new
            dirty.visible = key in self.annotation_drafts
            self.update_annotation_progress(doc_id)

        async def set_label(event):
            selection = event.data if isinstance(event.data, list) else event.control.selected
            if selection and selection[0] in ("yes", "no", "na", "none"):
                choice = selection[0]
                edit(label=None if choice == "none" else choice)

        rationale = field(
            "Rationale (optional)", explanation, lambda value: edit(explanation=value or ""),
            lines=2, hint="Why did you choose this label?", visible=bool(explanation),
        )

        async def show_rationale():
            rationale.visible = True
            rationale_action.visible = False
            self.page.update()
            await rationale.focus()

        rationale_action = ft.Row([button("+ Rationale", show_rationale, plain=True)], visible=not explanation)
        choices = ft.SegmentedButton(
            [ft.Segment(key or "none", label=LABELS[key][0]) for key in ("yes", "no", "na", None)],
            selected=[label or "none"], show_selected_icon=False, on_change=set_label,
            style=ft.ButtonStyle(
                color={ft.ControlState.SELECTED: TEAL, ft.ControlState.DEFAULT: INK},
                bgcolor={ft.ControlState.SELECTED: MINT, ft.ControlState.DEFAULT: WHITE},
                side=ft.BorderSide(1, RULE), visual_density=ft.VisualDensity.COMPACT,
                padding=ft.Padding.symmetric(horizontal=8, vertical=7),
                text_style=ft.TextStyle(size=12, weight=ft.FontWeight.W_600),
            ),
        )
        conflict = []
        if basis != current:
            conflict = [
                text(f"The saved label has changed to {LABELS[current[0]][0]}. "
                     "Load the saved version to review it.", 12, RED),
                ft.Row([button("Load saved version", self.reset_annotation, key, plain=True)]),
            ]
        return panel(
            ft.Row([text(indicator["name"], 15, INK, True, expand=True), dirty], spacing=5),
            *([text(indicator["description"], 13, MUTED, selectable=True)] if indicator["description"] else []),
            choices,
            rationale, rationale_action,
            *conflict, padding=11, color="#FBFCFA", key=f"indicator-{indicator['id']}",
        )

    def reload_documents(self):
        self.refresh_documents()
        self.render()

    def reset_annotation(self, key):
        def reset():
            self.annotation_drafts.pop(key, None)
            self.refresh_annotation_pane(key[0])

        self.modal(
            "Load saved label and rationale?",
            text("Your unsaved edits to this indicator on this document will be discarded.", 13, MUTED),
            submit=lambda: reset, confirm="Load saved",
        )

    def refresh_annotation_pane(self, doc_id):
        self.label_counts = self.store.annotation_counts()
        if self.view == "documents" and self.doc_id == doc_id:
            self.current_annotations = self.store.annotations(doc_id)
            self.fill_annotations(doc_id)

    def save_annotations(self, doc_id):
        if self.doc_id != doc_id:
            return
        saved, errors = 0, []
        for indicator in self.indicators:
            key = doc_id, indicator["id"]
            if key not in self.annotation_drafts:
                continue
            basis, (label, explanation) = self.annotation_drafts[key]
            try:
                self.store.annotate(*key, label, explanation, expected=basis)
            except LabError as exc:
                errors.append(f"{indicator['name']}: {exc}")
            else:
                self.annotation_drafts.pop(key)
                saved += 1
        self.refresh_annotation_pane(doc_id)
        if errors:
            prefix = f"Saved {saved}. " if saved else ""
            self.notify(prefix + errors[0] + (f" (+{len(errors) - 1} more)" if len(errors) > 1 else ""), error=True)
        elif saved:
            self.notify(f"Saved changes to {saved} indicator{'s' if saved != 1 else ''}.")

    def upload_button(self):
        # Browser file selection must originate in the native click gesture.
        callback = None if self.browser else self.uploader.pick
        options = {"action": self.uploader.pick_action} if self.browser else {}
        return button("Upload files", callback, icon=ft.Icons.UPLOAD_FILE_OUTLINED, primary=True, **options)

    def documents_added(self, added):
        self.refresh_documents()
        self.render()
        self.notify(f"Added {len(added)} document{'s' if len(added) != 1 else ''}.")

    def import_documents(self):
        if not self.editor:
            return
        mode = "single"
        title = field("Document title")
        body = field("Document text", lines=5)
        hint = text("Add one document. All indicators start unlabeled.", 13, MUTED)

        def set_mode(value):
            nonlocal mode
            mode = value
            title.visible = mode == "single"
            body.label = {"single": "Document text", "json": "JSON array", "csv": "CSV rows"}[mode]
            hint.value = {
                "single": "Add one document. All indicators start unlabeled.",
                "json": 'Paste an array such as [{"title":"Report A","text":"Document text"}].',
                "csv": "Use a title,text header. Quote text containing commas or line breaks.",
            }[mode]

        def submit():
            added = self.store.add_documents(parse_import(mode, title.value or "", body.value or ""))
            return lambda: self.documents_added(added)

        self.modal(
            "Paste documents",
            select("Format", mode, [("single", "Single document"), ("json", "JSON"), ("csv", "CSV")], set_mode),
            hint, title, body, submit=submit, confirm="Import",
        )

    # Rubric authoring

    def refresh_scope(self, indicator_id=None):
        available = [indicator["id"] for indicator in self.indicators]
        desired = self.indicator_id if indicator_id is None else indicator_id
        scope = desired if desired in available else available[0] if available else None
        if scope != self.indicator_id:
            if self.indicator_id is not None:
                self.rubric_sessions[self.indicator_id] = (
                    self.saved, self.rubric, self.node_id, self.run_version, self.run_id,
                )
            self.indicator_id = scope
            if scope in self.rubric_sessions:
                self.saved, self.rubric, self.node_id, self.run_version, self.run_id = self.rubric_sessions.pop(scope)
            elif scope is not None:
                self.saved = self.store.draft(indicator_id=scope)
                self.rubric = deepcopy(self.saved["rubric"])
                nodes = self.rubric["nodes"]
                self.node_id = next((node["id"] for node in nodes if node["kind"] == "question"),
                                    nodes[0]["id"] if nodes else None)
                self.run_version, self.run_id = "draft", None
        if scope is not None:
            self.versions = self.store.versions(indicator_id=scope)
            self.runs = self.store.runs(indicator_id=scope)
            if self.run_version != "draft" and not any(str(item["id"]) == self.run_version for item in self.versions):
                self.run_version = "draft"
            if not any(item["id"] == self.run_id for item in self.runs):
                self.run_id = self.runs[-1]["id"] if self.runs else None
            self.evaluation_labeled = self.store.indicator_annotation_count(scope, split="validation")

    def choose_indicator(self, value):
        if value and int(value) != self.indicator_id:
            self.refresh_scope(int(value))
            self.render()

    def indicator_scope(self):
        active = next(indicator for indicator in self.indicators if indicator["id"] == self.indicator_id)
        picker = select(
            "Indicator", str(self.indicator_id),
            [(str(item["id"]), item["name"]) for item in self.indicators], self.choose_indicator,
        )
        return panel(
            eyebrow("INDICATOR SCOPE"), picker, text(active["description"], 13, MUTED, selectable=True),
            padding=14,
        )

    def no_indicator_scope(self, kicker, title):
        return column(
            self.hero(kicker, title, "Rubrics and evaluation history belong to individual indicators."),
            panel(
                empty(ft.Icons.FACT_CHECK_OUTLINED, "No indicators defined", "Create an indicator to get started."),
                ft.Row([button("Add indicator", self.edit_indicator, icon=ft.Icons.ADD, primary=True)]),
            ),
        )

    def node(self, node_id):
        return next((node for node in self.rubric["nodes"] if node["id"] == node_id), None)

    def rubric_view(self):
        if self.indicator_id is None:
            return self.no_indicator_scope("02 / AUTHORING", "Rubric workbench")
        self.draft_status = text("", 12, MUTED, True)
        self.validation = text("", 13, MUTED, expand=True)
        self.validation_icon = ft.Icon(ft.Icons.CHECK_CIRCLE_OUTLINE, size=17)
        self.save_buttons = []
        self.commit_button = button("Commit version", self.commit_rubric, icon=ft.Icons.BOOKMARK_ADD_OUTLINED)
        self.save_button()
        self.rubric_run_slot = ft.Container()
        nodes = self.rubric["nodes"]
        detail = self.node_editor(self.node(self.node_id))
        if self.split:
            sidebar = self.node_list()
            sidebar.width = 253
            detail.expand = True
            editor = ft.Row([sidebar, detail], spacing=16, vertical_alignment=ft.CrossAxisAlignment.START)
        else:
            editor = column(detail, self.node_list())
        view = column(
            self.hero(
                "02 / AUTHORING", "Rubric workbench",
                "Define evidence as atomic questions, then wire the decision for the selected indicator.",
                self.commit_button, self.save_buttons[0],
            ),
            self.indicator_scope(),
            wrap(
                tag(f"{sum(node['kind'] == 'question' for node in nodes)} questions"),
                tag(f"{sum(node['kind'] != 'question' for node in nodes)} logic gates", INDIGO, LAVENDER),
                self.draft_status,
                button("Reload", self.reload_rubric, plain=True, icon=ft.Icons.REFRESH_ROUNDED),
            ),
            self.graph_panel(), self.rubric_run_slot, editor, self.version_panel(), spacing=16,
        )
        self.refresh_rubric_runs()
        return view

    def save_button(self):
        control = button("Save draft", self.save_draft, primary=True, icon=ft.Icons.SAVE_OUTLINED)
        self.save_buttons.append(control)
        return control

    def update_draft_status(self):
        dirty = self.rubric != self.saved["rubric"]
        self.draft_status.value = "Unsaved edits" if dirty else f"Saved draft · r{self.saved['revision']}"
        self.draft_status.color = GOLD if dirty else MUTED
        running_draft = self.run_job == (self.indicator_id, "validation", None)
        for control in self.save_buttons:
            control.disabled = not dirty or running_draft
        try:
            ordered_nodes(self.rubric)
        except LabError as exc:
            if not self.rubric["nodes"]:
                message, icon, color = "Add a node to start the graph.", ft.Icons.WARNING_AMBER_ROUNDED, "#F9D98D"
            else:
                message, icon, color = str(exc), ft.Icons.CANCEL_OUTLINED, "#FF9B9C"
            valid = False
        else:
            valid = True
            message = "Valid graph · All nodes contribute to the final output."
            icon, color = ft.Icons.CHECK_CIRCLE_OUTLINE, MINT
        self.validation.value, self.validation.color = message, color
        self.validation_icon.icon, self.validation_icon.color = icon, color
        self.commit_button.disabled = not valid or running_draft
        self.update_rubric_run_status(valid, dirty)

    def update_rubric_run_status(self, valid, dirty):
        self.quick_test_button.disabled = not valid or self.run_busy
        self.validation_button.disabled = not valid or self.run_busy or not self.evaluation_labeled
        self.validation_button.tooltip = (
            "Save pending edits, then score every labeled validation document."
            if dirty else "Score every labeled validation document and save the run in Evaluation."
        )
        self.rubric_run_hint.value = (
            VALIDATION_GUIDANCE if not self.evaluation_labeled
            else f"{self.evaluation_labeled} labeled for validation"
            + (" · Validation saves pending edits first." if dirty else " · Validation is saved in Evaluation.")
        )

    def graph_panel(self):
        nodes = self.rubric["nodes"]
        source = self.rubric["output"] if self.node(self.rubric["output"]) else ""
        decision_picker = ft.PopupMenuButton(
            content=ft.Container(
                ft.Row([
                    text("Output", 12, NAV_MUTED, True),
                    text(source or "Not connected", 13, WHITE if source else NAV_MUTED,
                         expand=True, italic=not source, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                    ft.Icon(ft.Icons.EXPAND_MORE_ROUNDED, size=16, color=NAV_MUTED),
                ], spacing=7),
                padding=ft.Padding.symmetric(horizontal=10, vertical=7),
                bgcolor=NAV_ACTIVE, border_radius=9,
                border=ft.Border.all(1, "#395464"),
            ),
            items=[
                ft.PopupMenuItem(
                    content=text("Not connected", 13, MUTED, italic=True),
                    checked=not source, on_click=action(self.set_output, ""),
                ),
                *(ft.PopupMenuItem(content=node["id"], checked=node["id"] == source,
                                   on_click=action(self.set_output, node["id"])) for node in nodes),
            ],
            disabled=not nodes, width=184 if self.roomy else None,
            expand=None if self.roomy else True, padding=0,
            menu_position=ft.PopupMenuPosition.UNDER, bgcolor=WHITE,
            shape=ft.RoundedRectangleBorder(radius=10),
            tooltip="Final decision source",
        )
        title = text(
            "DECISION GRAPH: ", 16, MINT, True,
            spans=[ft.TextSpan("Rubric flow", style=ft.TextStyle(color=WHITE))],
        )
        header = ft.Row([
            title,
            ft.IconButton(
                icon=ft.Icons.INFO_OUTLINE_ROUNDED, icon_size=18, icon_color=NAV_MUTED,
                tooltip="Logic gate help", visual_density=ft.VisualDensity.COMPACT,
                on_click=action(self.show_gate_help),
            ),
        ], spacing=4)
        controls = [decision_picker, button("Add node", self.add_node, icon=ft.Icons.ADD, primary=True)]
        if self.roomy:
            header.expand = True
            toolbar = ft.Row([header, *controls], spacing=8)
        else:
            toolbar = column(header, ft.Row(controls, spacing=8), spacing=8)
        return ft.Container(
            column(
                toolbar, self.graph(nodes),
                ft.Row([self.validation_icon, self.validation], spacing=7,
                       vertical_alignment=ft.CrossAxisAlignment.START),
                spacing=10,
            ),
            bgcolor=NAVY, border_radius=16, padding=16 if self.roomy else 12,
        )

    def graph(self, nodes):
        groups = graph_layers(nodes)
        # Keep hit targets a usable size; large graphs scroll rather than shrinking labels.
        nw, nh, gap = (150, 58, 16) if self.roomy else (128, 54, 14)
        out_size = 46
        outset = 10
        dx = nw + (108 if self.split else 75)
        width = 2 * outset + len(groups) * dx + out_size
        sources = {node["id"] for node in nodes}
        selectors = {node["id"] for node in nodes if node["kind"] == "ifthen"}
        heights = {key: IF_NODE_HEIGHT if key in selectors else nh for key in sources}
        column_heights = [sum(heights[node["id"]] for node in group) + (len(group) - 1) * gap for group in groups]
        content_height = max(column_heights, default=nh)
        top = 32 if selectors else 24
        height = top + content_height + 24
        pos = {}
        for col, (group, group_height) in enumerate(zip(groups, column_heights)):
            y = top + (content_height - group_height) / 2
            for node in group:
                key = node["id"]
                pos[key] = (outset + col * dx, y)
                y += heights[key] + gap
        # The permanent endpoint mirrors the stored output. It isn't a rubric
        # node, so it adds no model call and doesn't change saved graphs.
        final = object()
        pos[final] = (outset + len(groups) * dx, top + (content_height - out_size) / 2)
        output = self.rubric["output"]
        linked = output in sources
        connections = [(node["id"], node.get("inputs", [])) for node in nodes]
        if linked:
            connections.append((final, [output]))
        edges = []
        for target, incoming in connections:
            right, target_y = pos[target]
            selector = target in selectors
            # Preserve semantic slots, including when two ports share a source.
            inputs = if_inputs(incoming) if selector else [source for source in incoming if source in sources]
            for slot, source in enumerate(inputs):
                if source not in sources:
                    continue  # Constants and disconnected inputs have no incoming wire.
                left, y = pos[source]
                left += nw
                y += IF_THEN_Y if source in selectors else nh / 2
                if selector:
                    _, color, dash = IF_STYLES[slot]
                    line_width = 1.8
                else:
                    selected = target is final or self.node_id in (source, target)
                    color, dash = (MINT if selected else "#7F9DAA"), None
                    line_width = 2.4 if selected else 1.5
                    if right <= left:
                        color, line_width = "#F9D98D", 1.4

                control = selector and slot == 0
                across_columns = right - left > dx or right <= left
                if control:
                    end_x, end_y = right + nw - IF_CONTROL_INSET, target_y - 1
                    # Approach the top port in the gap above the selector.
                    above = target_y - 9
                    gutter = max(2, right - 17)
                    path = [cv.Path.MoveTo(left, y)]
                    if across_columns:
                        exit_x = left + 9
                        path.extend([
                            cv.Path.LineTo(exit_x, y), cv.Path.LineTo(exit_x, 6),
                            cv.Path.LineTo(gutter, 6), cv.Path.LineTo(gutter, above),
                        ])
                    else:
                        exit_x = left + 13
                        path.extend([cv.Path.LineTo(exit_x, y), cv.Path.LineTo(exit_x, above)])
                    path.extend([cv.Path.LineTo(end_x, above), cv.Path.LineTo(end_x, end_y)])
                else:
                    end_x = right - 1
                    if selector:
                        end_y = target_y + (IF_THEN_Y if slot == 1 else IF_ELSE_Y)
                    elif target is final:
                        end_y = target_y + out_size / 2
                    else:
                        end_y = target_y + nh * (0.2 + 0.6 * ((slot + 1) / (len(inputs) + 1)))
                    if across_columns:
                        # Route skip-level links and cycles above cards. IF roles
                        # use separate rails instead of sharing the same line.
                        if selector:
                            rail, exit_gap, entry_gap = (16, 13, 13) if slot == 1 else (22, 19, 9)
                        else:
                            rail, exit_gap, entry_gap = (11, 6, 8) if right <= left else (11, 13, 13)
                        exit_x, entry_x = left + exit_gap, max(2, right - entry_gap)
                        path = [
                            cv.Path.MoveTo(left, y), cv.Path.LineTo(exit_x, y),
                            cv.Path.LineTo(exit_x, rail), cv.Path.LineTo(entry_x, rail),
                            cv.Path.LineTo(entry_x, end_y), cv.Path.LineTo(end_x, end_y),
                        ]
                    else:
                        middle = left + (right - left) / 2
                        path = [
                            cv.Path.MoveTo(left, y),
                            cv.Path.CubicTo(middle, y, middle, end_y, end_x, end_y),
                        ]
                edges.extend([
                    cv.Path(path, stroke(color, line_width, dash)),
                    *arrow_tip(end_x, end_y, stroke(color, line_width), down=control),
                ])

        cards = []
        for node in nodes:
            key, kind = node["id"], node["kind"]
            x, y = pos[key]
            is_output = key == output
            selected = key == self.node_id
            fill = MINT if is_output else "#E3EEF3" if kind == "question" else LAVENDER
            selector = key in selectors
            if selector:
                slots = if_inputs(node.get("inputs", []))
                content = if_card_content(nw, key, slots, sources, fill)
                roles = ("IF", "THEN", "ELSE")
                tooltip = f"{key} · IF selector" + "\n" + " · ".join(
                    f"{role}: {source if source in sources else LABELS[IF_CONSTANTS[source]][0] if slot and source in IF_CONSTANTS else 'Not connected'}"
                    for slot, (role, source) in enumerate(zip(roles, slots))
                )
            else:
                subtitle = KINDS[kind].upper()
                if kind == "question" and node.get("answer_type") == "ternary":
                    subtitle += " (nullable)"
                content = column(
                    trunc(key, 13, NAVY, True),
                    trunc(subtitle, 9, NAVY, True),
                    spacing=2,
                )
                tooltip = f"{key} · {KINDS[kind]}"
            cards.append(ft.FilledButton(
                content,
                tooltip=tooltip + (" · Final output" if is_output else ""),
                on_click=action(self.open_node, key),
                left=x, top=y, width=nw, height=heights[key], bgcolor=fill, color=NAVY,
                style=ft.ButtonStyle(
                    shape=ft.RoundedRectangleBorder(radius=9), alignment=ft.Alignment.CENTER_LEFT,
                    padding=ft.Padding.all(0) if selector else ft.Padding.symmetric(horizontal=10, vertical=6),
                    side=ft.BorderSide(2.5, "#42A98B" if selected else fill),
                ),
            ))
        final_x, final_y = pos[final]
        final_card = ft.Container(
            text("Out", 12, NAVY, True),
            left=final_x, top=final_y, width=out_size, height=out_size, key="final-decision",
            alignment=ft.Alignment.CENTER,
            bgcolor="#CFD5D9", border_radius=out_size / 2,
            tooltip=f"Final decision from {output}" if linked else "Final decision: not connected",
        )
        cards.append(final_card)
        board = ft.Stack([cv.Canvas(edges, width=width, height=height), *cards], width=width, height=height)
        # Keep the legend outside the panning region so it never covers a wire
        # or a node. On compact screens reserve a top band rather than width.
        legend = ft.Container(
            column(*(
                ft.Row([
                    ft.Container(width=8, height=8, bgcolor=fill, border_radius=2),
                    text(label, 10, WHITE),
                ], spacing=5, tight=True)
                for label, fill in (("QUESTION", "#E3EEF3"), ("GATE", LAVENDER), ("OUTPUT SOURCE", MINT))
            ), spacing=2, tight=True),
            bgcolor=NAV_ACTIVE, border=ft.Border.all(1, "#395464"), border_radius=7,
            padding=ft.Padding.symmetric(horizontal=7, vertical=4), right=7, top=6, width=110,
        )
        top_inset = 59 if not self.roomy else 0
        viewport = ft.Container(
            ft.Column([
                ft.Row([board], scroll=ft.ScrollMode.AUTO, spacing=0, tight=True),
            ], scroll=ft.ScrollMode.AUTO, spacing=0),
            padding=ft.Padding(top=top_inset, right=124 if self.roomy else 0, left=0, bottom=0),
            height=min(300, height + 12) + top_inset, bgcolor="#1A3141", border_radius=10,
        )
        return ft.Stack([viewport, legend], fit=ft.StackFit.PASS_THROUGH)

    def node_list(self):
        nodes = self.rubric["nodes"]
        widgets = [
            tile(
                ft.Row([
                    ft.Icon(KIND_ICONS[n["kind"]], color=TEAL if n["kind"] == "question" else INDIGO, size=17),
                    text(n["id"], 13, INK, True, expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                    *([tag("OUT")] if n["id"] == self.rubric["output"] else []),
                ], spacing=6),
                self.open_node, n["id"], selected=n["id"] == self.node_id, tooltip=n["id"],
            )
            for n in nodes
        ]
        return panel(
            heading("Node index", "Jump directly to a question or gate."),
            *(widgets if len(widgets) <= 6 else [ft.ListView(widgets, height=260, spacing=5)]),
            *([] if widgets else [text("No nodes in this draft.", 13, MUTED)]),
            padding=13,
        )

    def node_editor(self, node):
        if not node:
            return panel(
                empty(ft.Icons.ACCOUNT_TREE_OUTLINED, "No node selected", "Add or select a node in the diagram."),
                key="node-inspector",
            )
        kind, key = node["kind"], node["id"]
        is_output = self.rubric["output"] == key
        demo = []
        if kind == "question":
            nullable = node.get("answer_type", "binary") == "ternary"
            toggle = ft.Switch(
                label="Nullable", value=nullable,
                on_change=change(lambda value: self.set_nullable(node, value)),
            )
            null_condition = field(
                "N/A when", node.get("null_condition", ""),
                lambda value: self.edit_question(node, "null_condition", value),
                hint="e.g. The ticket is a test or simulation.", disabled=not nullable,
                expand=True if self.roomy else None,
            )
            answer_options = (
                ft.Row([toggle, null_condition], spacing=12) if self.roomy
                else column(toggle, null_condition, spacing=6)
            )
            inputs = [answer_options]
            inputs.extend(
                field(title, node[name], lambda value, name=name: self.edit_question(node, name, value),
                      lines=2, hint=hint)
                for name, title, hint in FIELDS
            )
            if os.getenv("OFFLINE_DEMO", "").strip().lower() == "true":
                demo.append(demo_box(
                    "OFFLINE DEMO ONLY",
                    "The demo looks for these phrases in the document. They are not part of the model prompt.",
                    field(
                        "Demo terms", node.get("demo_terms", ""),
                        lambda value: self.edit_question(node, "demo_terms", value),
                        hint="Comma-separated phrases", lines=2,
                    ),
                    *([field(
                        "N/A demo terms", node.get("demo_na_terms", ""),
                        lambda value: self.edit_question(node, "demo_na_terms", value),
                        hint="Comma-separated phrases; checked before Yes terms", lines=2,
                    )] if nullable else []),
                ))
        else:
            inputs = self.gate_editor(node)
        return panel(
            wrap(eyebrow("NODE INSPECTOR"), tag(KINDS[kind], INDIGO, LAVENDER),
                 *([tag("Output")] if is_output else [])),
            heading(key, "Atomic question" if kind == "question" else None),
            *inputs,
            divider(),
            wrap(
                self.save_button(),
                *([button("Preview prompt", self.preview_prompt, key, icon=ft.Icons.SUBJECT_ROUNDED)] if kind == "question" else []),
                *([] if is_output else [button("Set as output", self.set_output, key, icon=ft.Icons.FLAG_OUTLINED)]),
                button("Remove", self.remove_node, key, plain=True, icon=ft.Icons.DELETE_OUTLINE),
            ),
            *demo,
            padding=17 if self.roomy else 12, key="node-inspector",
        )

    def gate_editor(self, node):
        inputs = node["inputs"]
        other_ids = [item["id"] for item in self.rubric["nodes"] if item["id"] != node["id"]]
        options = [(key, key) for key in other_ids]
        if node["kind"] == "ifthen":
            slots = if_inputs(inputs)
            choices = []
            for index, label in enumerate(("IF condition", "THEN when Yes", "ELSE when No")):
                value = slots[index]
                constants = IF_CONSTANTS if index else {}
                items = [
                    *(constant_option(key, label) for key, label in constants.items()),
                    *options,
                ]
                missing = bool(value) and value not in other_ids and value not in constants
                picker = connection_select if index == 0 else select
                choices.append(picker(
                    label, (None if index else "") if missing else value, items,
                    lambda value, i=index: self.set_if_input(node, i, value),
                    error_text="Choose a valid source for this input." if missing else None,
                ))
            return choices

        rows = [
            ft.Row([
                ft.Icon(ft.Icons.ARROW_FORWARD_ROUNDED, color=TEAL, size=17),
                text(source or "(empty input)", 13, INK, True, expand=True),
                ft.IconButton(
                    ft.Icons.CLOSE_ROUNDED, tooltip=f"Disconnect {source or 'empty input'}", icon_size=18,
                    on_click=action(self.disconnect_input, node, i),
                ),
            ], spacing=8)
            for i, source in enumerate(inputs)
        ]
        available = [item for item in options if item[0] not in inputs]
        return [
            heading("Incoming connections", "Choose at least two source nodes."),
            *rows,
            select("Connect input", None, available, lambda value: self.connect_input(node, value),
                   disabled=not available),
        ]

    def connect_input(self, node, source):
        if source and source not in node["inputs"]:
            node["inputs"].append(source)
            self.render()

    def disconnect_input(self, node, index):
        del node["inputs"][index]
        self.render()

    def set_if_input(self, node, index, source):
        slots = if_inputs(node["inputs"])
        source = source or (IF_NA if index else "")
        if source in IF_CONSTANTS:
            if index == 0:
                return
        elif source and (source == node["id"] or not self.node(source)):
            return
        slots[index] = source
        node["inputs"] = slots
        self.render()

    def edit_question(self, node, field_name, value):
        node[field_name] = value or ""
        self.update_draft_status()

    def set_nullable(self, node, value):
        node["answer_type"] = "ternary" if value else "binary"
        self.render()

    async def open_node(self, node_id):
        self.node_id = node_id
        self.render()
        if not self.split:
            await self.scroll_to("node-inspector")

    def set_output(self, node_id):
        if node_id == "" or self.node(node_id):
            self.rubric["output"] = node_id
            self.render()

    def add_node(self):
        kind = "question"
        identifier = field("Node ID", hint="e.g. deadline_stated", autofocus=True)

        def choose(value):
            nonlocal kind
            kind = value

        def submit():
            key = (identifier.value or "").strip()
            if not ID_PATTERN.fullmatch(key):
                raise LabError("Node IDs start with a letter and use letters, numbers, hyphens or underscores.")
            if self.node(key):
                raise LabError(f"A node named {key} already exists.")
            if len(self.rubric["nodes"]) >= 256:
                raise LabError("A rubric can have up to 256 nodes.")
            node = {"id": key, "kind": kind}
            if kind == "question":
                node.update({name: "" for name, *_ in FIELDS})
                node.update(answer_type="binary", demo_terms="", demo_na_terms="", null_condition="")
            else:
                node["inputs"] = ["", IF_NA, IF_NA] if kind == "ifthen" else []
            self.rubric["nodes"].append(node)
            if len(self.rubric["nodes"]) == 1:
                self.rubric["output"] = key
            self.node_id = key
            return self.render

        self.modal(
            "Add rubric node", identifier, select("Type", kind, list(KINDS.items()), choose),
            text("Use questions to generate answers, and gates to combine them.", 13, MUTED),
            submit=submit, confirm="Add node", icon=ft.Icons.ADD,
        )

    def remove_node(self, key):
        def submit():
            self.rubric["nodes"] = [node for node in self.rubric["nodes"] if node["id"] != key]
            for node in self.rubric["nodes"]:
                if node["kind"] == "ifthen":
                    if key in node["inputs"]:
                        node["inputs"] = [
                            (IF_NA if index else "") if source == key else source
                            for index, source in enumerate(node["inputs"])
                        ]
                elif "inputs" in node:
                    node["inputs"] = [source for source in node["inputs"] if source != key]
            if key == self.rubric["output"]:
                self.rubric["output"] = ""
            self.node_id = next((node["id"] for node in self.rubric["nodes"]), None)
            return self.render

        self.modal(
            "Remove node?", text(f"{key} and its connections will be removed from the draft. "
                                 "Existing versions and runs are unchanged."),
            submit=submit, confirm="Remove",
        )

    def persist_draft(self):
        if self.rubric != self.saved["rubric"]:
            self.saved = self.store.save_draft(
                self.rubric, self.saved["revision"], indicator_id=self.indicator_id,
            )

    def save_draft(self):
        try:
            self.persist_draft()
        except LabError as exc:
            self.notify(str(exc), error=True)
            return
        self.update_draft_status()
        self.notify("Draft saved.")

    def reload_rubric(self):
        def reload():
            self.saved = self.store.draft(indicator_id=self.indicator_id)
            self.rubric = deepcopy(self.saved["rubric"])
            if not self.node(self.node_id):
                self.node_id = next((node["id"] for node in self.rubric["nodes"]), None)
            self.evaluation_labeled = self.store.indicator_annotation_count(self.indicator_id, split="validation")
            self.render()

        if self.rubric != self.saved["rubric"]:
            self.modal(
                "Discard unsaved edits?", text("Reload the most recent saved draft for this indicator."),
                submit=lambda: reload, confirm="Reload draft",
            )
        else:
            reload()

    def commit_rubric(self):
        message = field("Version message", hint="What changed in this version?", autofocus=True)

        def submit():
            value = (message.value or "").strip()
            if not value:
                raise LabError("Enter a version message.")
            ordered_nodes(self.rubric)
            self.persist_draft()
            version = self.store.commit(value, self.saved["revision"], indicator_id=self.indicator_id)

            def complete():
                self.versions = self.store.versions(indicator_id=self.indicator_id)
                self.render()
                self.notify(f"Version {version['id']} committed.")

            return complete

        self.modal(
            "Commit rubric version",
            text("Save pending edits and create an immutable snapshot. Evaluate it to add a score to the trend.", 13, MUTED),
            message, submit=submit, confirm="Commit version",
        )

    def version_panel(self):
        if not self.versions:
            return panel(heading("Committed versions", "No commits yet. Commit a valid rubric to pin it for comparisons."))
        records = [
            ft.Row([
                column(text(f"v{item['id']} · {item['message']}", 14, INK, True),
                       text(stamp(item["created_at"]), 11, MUTED), spacing=2, expand=True),
                button("Inspect", self.show_rubric_snapshot, f"Version {item['id']}", item["rubric"], plain=True),
            ])
            for item in reversed(self.versions)
        ]
        history = records if len(records) <= 4 else [ft.ListView(records, height=216, spacing=5)]
        return panel(heading("Committed versions", "Immutable snapshots available as evaluation targets."),
                     divider(), *history)

    def preview_prompt(self, key):
        self.read_dialog(f"Prompt · {key}", render_prompt(self.node(key)))

    def show_gate_help(self):
        table = ft.DataTable(
            columns=[ft.DataColumn(text(title, 12, MUTED, True))
                     for title in ("Gate", "Inputs", "Result")],
            rows=[
                ft.DataRow(cells=[ft.DataCell(text(gate, 12, INK, True)),
                                  ft.DataCell(text(inputs, 12)),
                                  ft.DataCell(text(result, 12, TEAL, True))])
                for gate, inputs, result in GATE_RULES
            ],
            column_spacing=12, horizontal_margin=8, heading_row_height=32,
            data_row_min_height=31, data_row_max_height=36,
        )
        self.page.show_dialog(ft.AlertDialog(
            title=text("Logic gate help", 19, INK, True),
            content=ft.Container(
                column(
                    text(
                        "The rules below treat N/A as an abstention: there isn’t enough applicable "
                        "information to use a Yes or No answer. For example, if one input to AND "
                        "is N/A and all the others are Yes, "
                        "the result is N/A because one required answer is unknown.",
                        13, MUTED,
                    ),
                    ft.Row([table], scroll=ft.ScrollMode.AUTO),
                    spacing=10,
                ),
                width=min(350, max(180, (self.page.width or 400) - 80)),
            ),
            scrollable=True, bgcolor=WHITE, inset_padding=ft.Padding.symmetric(horizontal=16, vertical=20),
            actions=[button("Close", self.page.pop_dialog, plain=True)],
        ))

    def read_dialog(self, title, value, *, mono=False):
        self.page.show_dialog(ft.AlertDialog(
            title=text(title, 19, INK, True),
            content=ft.Container(
                text(value, 13, selectable=True, font_family="monospace" if mono else None), width=550,
            ),
            scrollable=True, bgcolor=WHITE, inset_padding=ft.Padding.symmetric(horizontal=16, vertical=20),
            actions=[button("Close", self.page.pop_dialog, plain=True)],
        ))

    def show_rubric_snapshot(self, title, rubric):
        self.read_dialog(title, json.dumps(rubric, ensure_ascii=False, indent=2), mono=True)

    # Quick previews, validation, and immutable run history

    def refresh_rubric_runs(self):
        self.quick_test_button = button(
            "Quick test", self.quick_test, icon=ft.Icons.SCIENCE_OUTLINED if self.roomy else None,
            tooltip="Preview up to five labeled documents with the current draft, without saving.",
        )
        self.validation_button = button(
            "Run validation", self.evaluate, True, primary=True,
            icon=ft.Icons.PLAY_ARROW_ROUNDED if self.roomy else None,
        )
        has_preview = self.indicator_id in self.preview_results
        controls = wrap(
            *([button("Quick test results", self.show_preview, plain=True)] if has_preview else []),
            self.quick_test_button, self.validation_button,
        )
        controls.alignment = ft.MainAxisAlignment.END
        self.rubric_run_hint = text("", 12, MUTED)
        copy = column(
            self.rubric_run_hint, *self.run_status(), spacing=4,
            expand=self.roomy or None,
        )
        footer = (
            ft.Row([copy, controls], spacing=14) if self.roomy
            else column(copy, controls, spacing=8)
        )
        self.rubric_run_slot.content = panel(footer, padding=12)
        self.update_draft_status()

    def quick_test(self):
        if not self.editor or self.run_busy or self.indicator_id is None:
            return
        scope = self.indicator_id
        documents = [
            doc for doc in self.store.evaluation_documents(scope)
            if doc["split"] in QUICK_TEST_SPLITS and doc["label"] in ("yes", "no", "na")
        ]
        selected = set(quick_test_defaults(documents))
        query = ""
        results = ft.ListView(
            height=min(292, max(100, int((self.page.height or 740) * .38))), spacing=6,
            visible=bool(documents),
        )
        selection_count = text("", 12, MUTED, expand=True)
        error = text("", 13, RED, visible=False)

        def pick(doc_id):
            if doc_id in selected:
                selected.remove(doc_id)
            elif len(selected) < QUICK_TEST_LIMIT:
                selected.add(doc_id)
            fill_results()

        def clear():
            selected.clear()
            fill_results()

        def search(value):
            nonlocal query
            query = value or ""
            fill_results()

        def fill_results():
            selection_count.value = f"{len(selected)} of {QUICK_TEST_LIMIT} selected"
            if len(selected) == QUICK_TEST_LIMIT:
                selection_count.value += " · Deselect one to add another."
            confirm.disabled = not selected or self.run_busy
            clear_button.disabled = not selected
            results.controls = [
                tile(
                    ft.Row([
                        ft.Icon(
                            ft.Icons.CHECK_BOX_ROUNDED if doc_id in selected else ft.Icons.CHECK_BOX_OUTLINE_BLANK_ROUNDED,
                            color=TEAL if doc_id in selected else MUTED, size=18,
                        ),
                        column(
                            text(doc["title"], 13, INK, True, max_lines=2, overflow=ft.TextOverflow.ELLIPSIS),
                            text(SPLITS[doc["split"]][0], 11, SPLITS[doc["split"]][1], True),
                            spacing=2, expand=True,
                        ),
                        tag(*LABELS[doc["label"]]),
                    ], spacing=8),
                    pick, doc_id, selected=doc_id in selected,
                    disabled=len(selected) >= QUICK_TEST_LIMIT and doc_id not in selected,
                    tooltip=f"{'Deselect' if doc_id in selected else 'Select'} {doc['title']}",
                )
                for doc in documents
                for doc_id in [doc["id"]]
                if matches_query(query, doc["title"], LABELS[doc["label"]][0], SPLITS[doc["split"]][0], doc["split"])
            ] or [text("No matching documents.", 13, MUTED)]

        def submit():
            if scope != self.indicator_id or self.run_busy or not 1 <= len(selected) <= QUICK_TEST_LIMIT:
                return
            try:
                ordered_nodes(self.rubric)
            except LabError as exc:
                error.value = str(exc)
                error.visible = True
                return
            snapshot = deepcopy(self.rubric)
            doc_ids = [doc["id"] for doc in documents if doc["id"] in selected]
            self.page.pop_dialog()
            self.queue_run(
                scope, "preview", None, document_ids=doc_ids, save=False, rubric_override=snapshot,
            )

        confirm = button("Run quick test", submit, primary=True)
        clear_button = button("Clear selection", clear, plain=True)
        fill_results()
        offline = self.store.evaluator_name == DEMO_EVALUATOR_NAME
        picker = [
            text("A mix of saved labels and splits is preselected where available. "
                 "Held-out test documents are excluded.", 12, MUTED),
            field("Search by title, label or split", callback=search, autofocus=True,
                  prefix_icon=ft.Icons.SEARCH_ROUNDED),
            ft.Row([selection_count, clear_button], spacing=6),
            results, error,
        ] if documents else [empty(
            ft.Icons.DESCRIPTION_OUTLINED, "No eligible labeled documents",
            "Save a label for this indicator on a training, validation, or unassigned document.",
        )]
        self.page.show_dialog(ft.AlertDialog(
            title=text("Quick test", 21, INK, True),
            content=column(
                text("Preview the current draft, including unsaved edits. Nothing is saved.", 13, MUTED),
                *([text("Offline demo: scores come from keyword matching, not a model.", 12, DEMO_INK)]
                  if offline else []),
                *picker, spacing=9, width=450,
            ),
            actions=[button("Close", self.page.pop_dialog, plain=True), *([confirm] if documents else [])],
            modal=True, scrollable=True, bgcolor=WHITE,
            inset_padding=ft.Padding.symmetric(horizontal=16, vertical=16),
        ))

    def show_preview(self):
        record = self.preview_results.get(self.indicator_id)
        if record is None:
            return
        results = record["results"]
        correct = sum(row["expected"] == row["predicted"] for row in results)
        self.page.show_dialog(ft.AlertDialog(
            title=text("Quick test results", 21, INK, True),
            content=column(
                eyebrow("QUICK TEST · NOT SAVED"),
                text(f"{record['accuracy']:.1%} accuracy · {correct} of {len(results)} matched", 15, INK, True),
                text(record["evaluator"], 12, MUTED),
                *(self.result_row(row) for row in results),
                spacing=8, width=480,
            ),
            actions=[button("Close", self.page.pop_dialog, plain=True)],
            scrollable=True, bgcolor=WHITE,
            inset_padding=ft.Padding.symmetric(horizontal=16, vertical=16),
        ))

    def run_status(self):
        if self.run_job:
            scope, kind, _ = self.run_job
            label = "Quick test" if kind == "preview" else "Validation"
            indicator = next((item["name"] for item in self.indicators if item["id"] == scope), None)
            suffix = f" for {indicator}" if indicator and scope != self.indicator_id else ""
            return [
                text(f"{label} running{suffix}… You can keep working.", 12, TEAL, True),
                ft.ProgressBar(color=TEAL),
            ]
        if self.indicator_id in self.run_feedback:
            message, error = self.run_feedback[self.indicator_id]
            return [text(message, 12, RED if error else TEAL, True)]
        return []

    def evaluation_view(self):
        if self.indicator_id is None:
            return self.no_indicator_scope("03 / MEASUREMENT", "Evaluation")
        active = next((item for item in self.runs if item["id"] == self.run_id), None)
        return column(
            self.hero(
                "03 / MEASUREMENT", "Evaluation",
                "Compare predictions with expert labels for the selected indicator.",
            ),
            self.indicator_scope(), self.evaluation_launcher(*self.run_status()),
            self.validation_leaderboard(), self.history_chart(),
            *([self.run_detail(active)] if active else []), spacing=16,
        )

    def evaluation_launcher(self, *status):
        labeled = self.evaluation_labeled
        choices = [("draft", "Working draft")] + [
            (str(item["id"]), f"v{item['id']} · {compact(item['message'])[:44]}")
            for item in reversed(self.versions)
        ]
        dirty = self.rubric != self.saved["rubric"]
        selected_draft = self.run_version == "draft"
        run_button = button(
            "Save & validate" if selected_draft and dirty else "Run validation",
            self.evaluate, primary=True, icon=ft.Icons.PLAY_ARROW_ROUNDED, disabled=self.run_busy or not labeled,
        )
        target = select("Rubric target", self.run_version, choices, self.choose_target)
        rationale = (
            VALIDATION_GUIDANCE
            if not labeled else "Pending edits will be saved before this draft is evaluated."
            if selected_draft and dirty else
            "Runs score all labeled validation documents and retain the exact rubric and rendered prompts used."
        )
        if self.roomy:
            target.expand = True
            form = ft.Row([target, run_button], spacing=10)
        else:
            form = column(target, ft.Row([run_button]))
        offline = self.store.evaluator_name == DEMO_EVALUATOR_NAME
        return panel(
            heading("Run validation"),
            *([demo_box(
                "OFFLINE DEMO",
                "No model is called. Question answers come from keyword matches, not prompt wording.",
            )] if offline else []),
            wrap(*([] if offline else [tag(self.store.evaluator_name, INDIGO, LAVENDER)]),
                 tag(f"{labeled} labeled for validation", TEAL if labeled else GOLD, PALE if labeled else CREAM)),
            form,
            text(rationale, 12, MUTED),
            *status,
            padding=16 if self.roomy else 12,
        )

    def choose_target(self, value):
        if value:
            self.run_version = value
            self.render()

    def evaluate(self, working_draft=False):
        if not self.editor or self.run_busy or self.indicator_id is None:
            return
        scope = self.indicator_id
        version_id = None if working_draft or self.run_version == "draft" else int(self.run_version)
        # Recheck before persisting a draft: another editor may have changed the
        # validation set since this browser last rendered the controls.
        self.evaluation_labeled = self.store.indicator_annotation_count(scope, split="validation")
        if not self.evaluation_labeled:
            self.refresh_run_controls()
            return
        expected_revision = None
        try:
            if version_id is None:
                ordered_nodes(self.rubric)
                self.persist_draft()
                expected_revision = self.saved["revision"]
        except LabError as exc:
            self.notify(str(exc), error=True)
            return
        self.queue_run(scope, "validation", version_id, expected_revision=expected_revision, split="validation")

    def refresh_run_controls(self):
        if self.view == "rubric" and self.indicator_id is not None:
            self.refresh_rubric_runs()
            self.page.update()
        elif self.view == "evaluation" and self.indicator_id is not None:
            self.render()
            self.page.update()

    def queue_run(self, scope, kind, version_id, **options):
        # Mark busy synchronously before handing the job to the page loop so
        # neither launcher can enqueue a second run in this browser session.
        self.run_busy = True
        self.run_job = (scope, kind, version_id)
        self.run_feedback.pop(scope, None)
        self.refresh_run_controls()
        self.page.run_task(self.finish_run, self.run_job, options)

    async def finish_run(self, job, options):
        scope, kind, version_id = job
        prefix = "Quick test" if kind == "preview" else "Validation"
        preview_completed = False
        try:
            record = await asyncio.to_thread(
                self.store.run, version_id, indicator_id=scope, **options,
            )
        except LabError as exc:
            self.run_feedback[scope] = (f"{prefix} could not run: {exc}", True)
        except Exception:
            self.run_feedback[scope] = (f"{prefix} failed unexpectedly. Try again.", True)
            raise
        else:
            if kind == "preview":
                self.preview_results[scope] = record
                preview_completed = True
            else:
                run_id = record["id"]
                if self.indicator_id == scope:
                    self.runs = self.store.runs(indicator_id=scope)
                    self.run_id = run_id
                elif scope in self.rubric_sessions:
                    self.rubric_sessions[scope] = (*self.rubric_sessions[scope][:-1], run_id)
                self.run_feedback[scope] = (
                    f"Validation #{run_id} saved to Evaluation · {record['accuracy']:.1%} accuracy.",
                    False,
                )
        finally:
            self.run_busy = False
            self.run_job = None
            if self.view in {"rubric", "evaluation"} and self.indicator_id is not None:
                self.evaluation_labeled = self.store.indicator_annotation_count(self.indicator_id, split="validation")
                self.refresh_run_controls()
        if preview_completed and self.view == "rubric" and self.indicator_id == scope:
            self.show_preview()

    @staticmethod
    def run_source(record):
        version_id = record["version_id"]
        return "Draft snapshot" if version_id is None else f"Version {version_id}"

    @staticmethod
    def run_dataset(record):
        return {"validation": "Validation", "sample": "Selected documents"}.get(record.get("split"), "All labeled")

    def validation_leaderboard(self):
        ranked = ranked_validation_runs(self.runs)
        if not ranked:
            return panel(heading("Validation leaderboard", "Complete a validation run to start ranking scores."))
        total = len(ranked[0]["results"])
        rows = [
            tile(
                ft.Row([
                    text(f"{rank:02d}", 12, MUTED, True),
                    text(f"#{record['id']} · {self.run_source(record)}", 13, INK, True,
                         expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                    tag(f"{record['accuracy']:.1%}"),
                    ft.Icon(ft.Icons.CHEVRON_RIGHT_ROUNDED, size=17, color=TEAL),
                ], spacing=6),
                self.inspect_validation_run, record["id"], selected=record["id"] == self.run_id,
                tooltip=f"Inspect validation run #{record['id']}",
            )
            for rank, record in enumerate(ranked, 1)
        ]
        return panel(
            heading(
                "Validation leaderboard",
                f"Ranks scores on {total} document{'s' if total != 1 else ''}. Only runs with the same documents, "
                "saved labels, and evaluator as the latest validation run are ranked.",
            ),
            *(rows if len(rows) <= 5 else [ft.ListView(rows, height=244, spacing=6)]),
            padding=16 if self.roomy else 12,
        )

    async def inspect_validation_run(self, run_id):
        self.select_run(run_id)
        await self.scroll_to("evaluation-run-detail")

    def history_chart(self):
        if not self.runs:
            return panel(
                heading("Accuracy history"),
                empty(ft.Icons.SHOW_CHART_ROUNDED, "No scored runs yet",
                      "Run an evaluation to start the chart. Both drafts and committed versions are retained."),
            )
        runs = self.runs
        latest_scores = {}
        for record in runs:
            if record["version_id"] is not None:
                latest_scores[record["version_id"]] = record["id"]
        selected_commits = set(latest_scores.values())
        # Positions are run order, intentionally not wall-clock intervals. That way
        # multiple evaluations in the same second remain distinct and selectable.
        left, right, top, bottom = 50, 30, 18, 158
        available = min(1360, (self.page.width or 1200) - (224 if self.layout[0] else 0))
        width = max(375, int(available) - (112 if self.roomy else 68),
                    left + right + max(1, len(runs) - 1) * 56)
        height = 191
        shapes = []
        for pct in (0, 25, 50, 75, 100):
            y = bottom - (bottom - top) * pct / 100
            shapes.append(cv.Line(left, y, width - right, y, stroke(RULE)))
            shapes.append(canvas_text(left - 9, y, f"{pct}%", alignment=ft.Alignment.CENTER_RIGHT))
        points = {
            r["id"]: (
                (left + width - right) / 2 if len(runs) == 1 else left + i * (width - right - left) / (len(runs) - 1),
                bottom - (bottom - top) * r["accuracy"],
            )
            for i, r in enumerate(runs)
        }
        trend = [points[record["id"]] for record in runs if record["id"] in selected_commits]
        for (x, y), (end_x, end_y) in zip(trend, trend[1:]):
            shapes.append(cv.Line(x, y, end_x, end_y, stroke(TEAL, 5)))
        hit_targets = []
        for record in runs:
            key = record["id"]
            x, y = points[key]
            on_trend = key in selected_commits
            active = key == self.run_id
            color = TEAL if on_trend else INDIGO
            if active:
                shapes.append(cv.Circle(x, y, 11, ft.Paint(color=MINT)))
            shapes.append(cv.Circle(x, y, 6.5 if on_trend else 5, ft.Paint(color=color)))
            if on_trend:
                shapes.append(cv.Circle(x, y, 2, ft.Paint(color=WHITE)))
            shapes.append(canvas_text(x, bottom + 17, f"#{key}", color=TEAL if active else MUTED, bold=active))
            hit_targets.append(ft.TextButton(
                "",
                tooltip=f"Run #{key} · {self.run_source(record)} · {self.run_dataset(record)} · {record['accuracy']:.1%}",
                on_click=action(self.select_run, key), left=x - 18, top=y - 18, width=36, height=36,
                style=ft.ButtonStyle(padding=0, shape=ft.CircleBorder()),
            ))
        chart = ft.Stack(
            [cv.Canvas(shapes, width=width, height=height), *hit_targets], width=width, height=height,
        )
        active = next((record for record in runs if record["id"] == self.run_id), runs[-1])
        return panel(
            heading("Accuracy history", "Exact-match accuracy · run order from left to right"),
            wrap(tag("━  Scored commit trend", TEAL, PALE), tag("●  Individual run", INDIGO, LAVENDER)),
            ft.Row([chart], scroll=ft.ScrollMode.AUTO, spacing=0, tight=True),
            text(
                "The trend connects the latest score per committed version. Older runs may include all labeled "
                "documents. Compare scores only when the evaluated documents and labels are the same.",
                12, MUTED,
            ),
            select(
                "Inspect run", str(active["id"]),
                [(str(record["id"]),
                  f"#{record['id']} · {self.run_dataset(record)} · {self.run_source(record)} · {record['accuracy']:.1%}")
                 for record in reversed(runs)],
                lambda value: self.select_run(int(value)) if value else None,
            ),
            padding=16 if self.roomy else 12,
        )

    def select_run(self, run_id):
        self.run_id = run_id
        self.render()

    def run_detail(self, record):
        target = self.run_source(record)
        correct = sum(row["expected"] == row["predicted"] for row in record["results"])
        totals = len(record["results"])
        run_head = ft.Container(
            column(
                eyebrow(f"RUN #{record['id']} / {target.upper()}", MINT),
                text(f"{record['accuracy']:.1%}", 42, WHITE, True),
                text(f"{correct} of {totals} decisions matched the recorded labels.", 13, NAV_MUTED),
                text(f"{self.run_dataset(record)} · {record['evaluator']} · {stamp(record['created_at'])}", 12, NAV_MUTED),
                spacing=5,
            ),
            padding=16, bgcolor=NAVY, border_radius=11,
        )
        return panel(
            heading("Run detail"), run_head,
            *([demo_box(
                "OFFLINE DEMO RUN",
                "This score came from keyword matching, not a model evaluation.",
            )] if record["evaluator"] == DEMO_EVALUATOR_NAME else []),
            wrap(
                button("Exact rubric", self.show_rubric_snapshot, f"Rubric · Run #{record['id']}", record["rubric"],
                       icon=ft.Icons.ACCOUNT_TREE_OUTLINED),
                button("Rendered prompts", self.show_run_prompts, record, icon=ft.Icons.SUBJECT_ROUNDED),
            ),
            divider(),
            heading("Document results", "Expected labels are captured at the start; this run retains every node answer."),
            *(self.result_row(row) for row in record["results"]),
            padding=16 if self.roomy else 12, key="evaluation-run-detail",
        )

    def result_row(self, row):
        match = row["predicted"] == row["expected"]
        tags = wrap(
            tag(f"Expected {LABELS[row['expected']][0]}", INK, SUBTLE),
            tag(f"Predicted {LABELS[row['predicted']][0]}", TEAL if match else RED, PALE if match else BLUSH),
            button("Node answers", self.show_answers, row, plain=True),
            spacing=5,
        )
        return ft.Container(
            column(text(row["title"], 14, INK, True), tags, spacing=4),
            padding=ft.Padding.symmetric(horizontal=10, vertical=6), border=ft.Border.all(1, RULE), border_radius=9,
        )

    def show_answers(self, row):
        self.read_dialog(
            f"Node answers · {row['title']}",
            "\n".join(f"{key}  →  {LABELS[value][0]}" for key, value in row["answers"].items()),
            mono=True,
        )

    def show_run_prompts(self, record):
        if not record["prompts"]:
            return
        first, *rest = record["prompts"]
        chosen = text(record["prompts"][first], 13, selectable=True, font_family="monospace")

        def switch(key):
            if key in record["prompts"]:
                chosen.value = record["prompts"][key]

        self.page.show_dialog(ft.AlertDialog(
            title=text(f"Rendered prompts · Run #{record['id']}", 19, INK, True),
            content=column(select("Question", first, [(k, k) for k in (first, *rest)], switch), chosen, width=550),
            scrollable=True, bgcolor=WHITE, inset_padding=ft.Padding.symmetric(horizontal=16, vertical=20),
            actions=[button("Close", self.page.pop_dialog, plain=True)],
        ))

    # Project settings

    def project_view(self):
        self.project_status = text("", 12, GOLD, True)
        self.project_save = button("Save project", self.save_project, icon=ft.Icons.CHECK_ROUNDED, primary=True)
        saved = sum(self.label_counts.values())
        total = len(self.docs) * len(self.indicators)
        indicator_rows = [
            ft.Container(
                ft.Row([
                    column(
                        text(item["name"], 15, INK, True),
                        text(item["description"], 13, MUTED, selectable=True), spacing=3, expand=True,
                    ),
                    icon_button(ft.Icons.EDIT_OUTLINED, f"Edit {item['name']}", self.edit_indicator, item),
                ], spacing=7),
                padding=11, border=ft.Border.all(1, RULE), border_radius=9,
            )
            for item in self.indicators
        ] or [empty(ft.Icons.FACT_CHECK_OUTLINED, "No indicators yet", "Add a name and description for the first decision.")]
        content = column(
            self.hero("04 / SETUP", "Project", "Manage the documents and indicators that make up this labeling project."),
            wrap(
                tag(f"{len(self.docs)} documents", INK, SUBTLE),
                tag(f"{len(self.indicators)} indicators", INDIGO, LAVENDER),
                tag(f"{saved} / {total} labels saved"),
            ),
            panel(
                heading("Project information", "Record the purpose and scope of the labeling work."),
                field("Project name", self.project_form["name"], lambda value: self.edit_project("name", value)),
                field("Description", self.project_form["description"],
                      lambda value: self.edit_project("description", value), lines=4),
                wrap(self.project_save, self.project_status),
            ),
            panel(
                heading(
                    "Documents",
                    f"Select up to {MAX_FILES} UTF-8 .txt or .md files ({MAX_FILE_BYTES // 1024} KiB each), "
                    "or paste text, CSV, or JSON.",
                ),
                wrap(
                    self.upload_button(),
                    button("Paste documents", self.import_documents, icon=ft.Icons.CONTENT_PASTE_ROUNDED),
                    button("Open documents", self.go, "documents", plain=True),
                ),
            ),
            panel(
                heading("Indicators", "Reviewers record one label per indicator on every document."),
                ft.Row([button("Add indicator", self.edit_indicator, icon=ft.Icons.ADD, primary=True)]),
                *indicator_rows,
            ),
            spacing=16,
        )
        self.update_project_status()
        return content

    def edit_indicator(self, indicator=None):
        if not self.editor:
            return
        name = field("Indicator name", indicator["name"] if indicator else "", autofocus=True)
        description = field(
            "Indicator description", indicator["description"] if indicator else "",
            hint="Describe what reviewers should look for.", lines=3,
        )

        def submit():
            values = name.value or "", description.value or ""
            if indicator is None:
                self.store.add_indicator(*values)
            else:
                self.store.save_indicator(indicator["id"], *values)

            def complete():
                self.refresh_documents()
                if self.view in {"rubric", "evaluation"}:
                    self.refresh_scope()
                self.render()
                self.notify("Indicator added." if indicator is None else "Indicator saved.")

            return complete

        self.modal(
            "Add indicator" if indicator is None else "Edit indicator", name, description,
            submit=submit, confirm="Add indicator" if indicator is None else "Save indicator",
        )

    def update_project_status(self):
        dirty = self.project_form != self.project
        self.project_status.value = "Unsaved changes" if dirty else ""
        self.project_save.disabled = not dirty

    def edit_project(self, key, value):
        self.project_form[key] = value or ""
        self.update_project_status()

    def save_project(self):
        try:
            self.store.save_project(**self.project_form)
        except LabError as exc:
            self.notify(str(exc), error=True)
            return
        self.project = self.store.project()
        self.project_form = dict(self.project)
        self.render()
        self.notify("Project saved.")


async def main(page: ft.Page, *, upload_dir=None):
    try:
        store = Workspace()
    except LabError as exc:
        page.add(text(f"Could not open Prompt Lab: {exc}", 16, RED))
        return
    LabUI(page, store, upload_dir=upload_dir)


def cli():
    parser = argparse.ArgumentParser(description="Run the local Prompt Lab workbench.")
    parser.add_argument("--web", action="store_true", help="Serve the app in a browser.")
    parser.add_argument("--host", default="127.0.0.1", help="Web bind address (default: 127.0.0.1).")
    parser.add_argument("--port", type=int, default=8550, help="Web listener port (default: 8550).")
    args = parser.parse_args()
    # Flet can fall back to web on headless Linux, so pass the local bind address
    # even for the desktop default. Do not let its bind env override this CLI.
    os.environ["FLET_SERVER_IP"] = args.host
    os.environ["FLET_SECRET_KEY"] = secrets.token_urlsafe(32)
    os.environ["FLET_MAX_UPLOAD_SIZE"] = str(MAX_FILE_BYTES)
    os.environ.pop("FLET_UPLOAD_DIR", None)
    with TemporaryDirectory(prefix="prompt-lab-uploads-") as upload_dir:
        async def open_page(page):
            await main(page, upload_dir=upload_dir)

        ft.run(
            open_page, view=ft.AppView.WEB_BROWSER if args.web else ft.AppView.FLET_APP,
            host=args.host, port=args.port, assets_dir=None, upload_dir=upload_dir,
        )


if __name__ == "__main__":
    cli()

"""
Ramp Equipment Parking Matrix
==============================
A standalone Tkinter application for airport ramp service equipment placement.

Features
--------
- Cellular grid canvas with valid stalls and hashed no-parking zones
- Draggable equipment tiles: GPU, Air Start Unit, Baggage Cart, Belt Loader
- Validation engine that flags illegal placements in red
- Toolbar: Clear Grid, Auto-Place, Export Parking Audit (JSON)
"""

import tkinter as tk
from tkinter import ttk, messagebox, filedialog
import json
import random
from dataclasses import dataclass, field, asdict
from typing import Optional

# ── Constants ────────────────────────────────────────────────────────────────

CELL_SIZE   = 56          # px per grid cell  (kept small so grid fits most screens)
COLS        = 12
ROWS        = 8
GRID_PAD    = 24          # canvas padding around the grid

# Equipment catalogue  {type_key: (label, colour, max_per_stall)}
EQUIPMENT_TYPES: dict[str, tuple[str, str, int]] = {
    "GPU":    ("GPU",          "#2563EB", 1),   # Ground Power Unit   – blue
    "ASU":    ("Air Start",    "#16A34A", 1),   # Air Start Unit      – green
    "BAG":    ("Baggage Cart", "#D97706", 2),   # Baggage Cart        – amber
    "BELT":   ("Belt Loader",  "#7C3AED", 1),   # Belt Loader         – purple
}

# Pre-defined no-parking cells  (col, row)  – 0-indexed
NO_PARK_CELLS: set[tuple[int, int]] = {
    (0, 0), (1, 0), (0, 1), (1, 1),          # top-left corner (taxiway clearance)
    (10, 0), (11, 0), (10, 1), (11, 1),       # top-right corner
    (0, 6), (1, 6), (0, 7), (1, 7),           # bottom-left corner
    (10, 6), (11, 6), (10, 7), (11, 7),       # bottom-right corner
    (5, 3), (6, 3),                            # centre obstruction
    (5, 4), (6, 4),
}

# Valid stall cells (remaining non-no-park cells are plain ramp; only
# cells explicitly listed below are designated stalls).
STALL_CELLS: set[tuple[int, int]] = {
    (c, r)
    for c in range(COLS)
    for r in range(ROWS)
    if (c, r) not in NO_PARK_CELLS
    and not (2 <= c <= 9 and 2 <= r <= 5)     # centre area is open ramp, not stalls
}

# Colours
CLR_STALL       = "#F0F4FF"
CLR_RAMP        = "#E5E7EB"
CLR_NO_PARK     = "#1F2937"
CLR_GRID_LINE   = "#9CA3AF"
CLR_VIOLATION   = "#DC2626"
CLR_HOVER_OK    = "#BBF7D0"
CLR_HOVER_BAD   = "#FCA5A5"
CLR_TILE_TEXT   = "#FFFFFF"
CLR_TILE_BORDER = "#1F2937"

# ── Data model ────────────────────────────────────────────────────────────────

@dataclass
class PlacedEquipment:
    eq_type:  str
    col:      int
    row:      int
    tile_id:  int = field(default=0, compare=False)   # canvas item id
    label_id: int = field(default=0, compare=False)

# ── Validation Engine ─────────────────────────────────────────────────────────

class ValidationEngine:
    """Checks placement rules and returns a list of violation messages."""

    def validate(
        self,
        placements: list[PlacedEquipment],
    ) -> list[tuple[PlacedEquipment, str]]:
        violations: list[tuple[PlacedEquipment, str]] = []

        # Rule 1 – no placement on no-parking zones
        for p in placements:
            if (p.col, p.row) in NO_PARK_CELLS:
                violations.append((p, "No-parking zone"))

        # Rule 2 – placements must be on designated stalls
        for p in placements:
            if (p.col, p.row) not in STALL_CELLS:
                violations.append((p, "Not a designated stall"))

        # Rule 3 – max items per stall per type
        stall_counts: dict[tuple[int, int, str], int] = {}
        for p in placements:
            key = (p.col, p.row, p.eq_type)
            stall_counts[key] = stall_counts.get(key, 0) + 1
        for p in placements:
            key = (p.col, p.row, p.eq_type)
            _, _, max_q = EQUIPMENT_TYPES[p.eq_type]
            if stall_counts[key] > max_q:
                violations.append((p, f"Exceeds max {p.eq_type} per stall ({max_q})"))

        # Rule 4 – no two large items (GPU / ASU / BELT) on the same stall
        large_per_stall: dict[tuple[int, int], int] = {}
        for p in placements:
            if p.eq_type in ("GPU", "ASU", "BELT"):
                k = (p.col, p.row)
                large_per_stall[k] = large_per_stall.get(k, 0) + 1
        for p in placements:
            if p.eq_type in ("GPU", "ASU", "BELT"):
                if large_per_stall.get((p.col, p.row), 0) > 1:
                    violations.append((p, "Multiple large units on one stall"))

        return violations

# ── Grid Canvas ───────────────────────────────────────────────────────────────

class RampGrid(tk.Canvas):
    """Interactive grid canvas.  Handles rendering and drag-and-drop."""

    def __init__(self, master, app: "ParkingMatrix", **kw):
        w = COLS * CELL_SIZE + GRID_PAD * 2
        h = ROWS * CELL_SIZE + GRID_PAD * 2
        super().__init__(master, width=w, height=h,
                         bg="#D1D5DB", highlightthickness=0, **kw)
        self.app = app
        self.placements: list[PlacedEquipment] = []
        self._drag: Optional[dict] = None          # active drag state
        self._hover_cell: Optional[tuple[int, int]] = None
        self._cell_rects: dict[tuple[int, int], int] = {}  # (c,r) → canvas rect id

        self._draw_base_grid()

        self.bind("<ButtonPress-1>",   self._on_press)
        self.bind("<B1-Motion>",       self._on_drag)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Motion>",          self._on_hover)
        self.bind("<Leave>",           self._on_leave)

    # ── Drawing helpers ───────────────────────────────────────────────────────

    def _cell_bbox(self, col: int, row: int) -> tuple[int, int, int, int]:
        x0 = GRID_PAD + col * CELL_SIZE
        y0 = GRID_PAD + row * CELL_SIZE
        return x0, y0, x0 + CELL_SIZE, y0 + CELL_SIZE

    def _draw_base_grid(self):
        """Draw background cells once; keep rect ids for colour updates."""
        for r in range(ROWS):
            for c in range(COLS):
                x0, y0, x1, y1 = self._cell_bbox(c, r)
                colour = CLR_NO_PARK if (c, r) in NO_PARK_CELLS else (
                    CLR_STALL if (c, r) in STALL_CELLS else CLR_RAMP
                )
                rid = self.create_rectangle(
                    x0, y0, x1, y1,
                    fill=colour, outline=CLR_GRID_LINE, width=1,
                    tags=("cell", f"cell_{c}_{r}"),
                )
                self._cell_rects[(c, r)] = rid

                # Hatch pattern for no-parking zones
                if (c, r) in NO_PARK_CELLS:
                    self._draw_hatch(x0, y0, x1, y1)

                # Stall label (small)
                if (c, r) in STALL_CELLS:
                    self.create_text(
                        x0 + 4, y0 + 4,
                        text=f"{c},{r}", anchor="nw",
                        font=("Segoe UI", 7), fill="#6B7280",
                        tags="stall_label",
                    )

    def _draw_hatch(self, x0, y0, x1, y1):
        step = 10
        for offset in range(-CELL_SIZE, CELL_SIZE * 2, step):
            lx0 = x0 + offset
            ly0 = y0
            lx1 = x0 + offset + CELL_SIZE
            ly1 = y0 + CELL_SIZE
            self.create_line(
                max(lx0, x0), max(y0, ly0 - (lx0 - x0) if lx0 < x0 else ly0),
                min(lx1, x1), min(y1, ly1 - (lx1 - x1) if lx1 > x1 else ly1),
                fill="#374151", width=1, tags="hatch",
            )

    def _tile_colour(self, eq_type: str, violated: bool) -> str:
        return CLR_VIOLATION if violated else EQUIPMENT_TYPES[eq_type][1]

    def _draw_tile(self, p: PlacedEquipment, violated: bool = False):
        x0, y0, x1, y1 = self._cell_bbox(p.col, p.row)
        pad = 5
        colour = self._tile_colour(p.eq_type, violated)
        tid = self.create_rectangle(
            x0 + pad, y0 + pad, x1 - pad, y1 - pad,
            fill=colour, outline=CLR_TILE_BORDER, width=2,
            tags=("tile", f"tile_{p.col}_{p.row}", p.eq_type),
        )
        label = EQUIPMENT_TYPES[p.eq_type][0]
        lid = self.create_text(
            (x0 + x1) // 2, (y0 + y1) // 2,
            text=label, font=("Segoe UI", 8, "bold"),
            fill=CLR_TILE_TEXT,
            tags=("tile_label", f"tlabel_{p.col}_{p.row}"),
        )
        p.tile_id  = tid
        p.label_id = lid

    def redraw_tiles(self, violations: list[tuple["PlacedEquipment", str]]):
        """Remove all tile canvas items and redraw with violation colouring."""
        self.delete("tile")
        self.delete("tile_label")
        violated_set = {id(v[0]) for v in violations}
        for p in self.placements:
            self._draw_tile(p, violated=id(p) in violated_set)

    def reset_cell_colours(self):
        for (c, r), rid in self._cell_rects.items():
            if (c, r) in NO_PARK_CELLS:
                colour = CLR_NO_PARK
            elif (c, r) in STALL_CELLS:
                colour = CLR_STALL
            else:
                colour = CLR_RAMP
            self.itemconfig(rid, fill=colour)

    # ── Coordinate helpers ────────────────────────────────────────────────────

    def _xy_to_cell(self, x: int, y: int) -> Optional[tuple[int, int]]:
        c = (x - GRID_PAD) // CELL_SIZE
        r = (y - GRID_PAD) // CELL_SIZE
        if 0 <= c < COLS and 0 <= r < ROWS:
            return int(c), int(r)
        return None

    def _placement_at(self, col: int, row: int) -> Optional[PlacedEquipment]:
        for p in self.placements:
            if p.col == col and p.row == row:
                return p
        return None

    # ── Drag and drop ─────────────────────────────────────────────────────────

    def _on_press(self, event):
        cell = self._xy_to_cell(event.x, event.y)
        if cell is None:
            return
        p = self._placement_at(*cell)
        if p is None:
            return
        # Begin drag: lift tile visually
        self._drag = {
            "placement": p,
            "orig_col":  p.col,
            "orig_row":  p.row,
            "offset_x":  event.x - (GRID_PAD + p.col * CELL_SIZE + CELL_SIZE // 2),
            "offset_y":  event.y - (GRID_PAD + p.row * CELL_SIZE + CELL_SIZE // 2),
        }
        self.tag_raise(p.tile_id)
        self.tag_raise(p.label_id)

    def _on_drag(self, event):
        if self._drag is None:
            return
        p   = self._drag["placement"]
        # Move the tile rectangle smoothly
        cx  = event.x - self._drag["offset_x"]
        cy  = event.y - self._drag["offset_y"]
        pad = 5
        half = CELL_SIZE // 2 - pad
        self.coords(p.tile_id,  cx - half, cy - half, cx + half, cy + half)
        self.coords(p.label_id, cx, cy)

        # Highlight target cell
        target = self._xy_to_cell(event.x, event.y)
        if target != self._hover_cell:
            self.reset_cell_colours()
            self._hover_cell = target
            if target:
                ok = target not in NO_PARK_CELLS and target in STALL_CELLS
                self.itemconfig(
                    self._cell_rects[target],
                    fill=CLR_HOVER_OK if ok else CLR_HOVER_BAD,
                )

    def _on_release(self, event):
        if self._drag is None:
            return
        p      = self._drag["placement"]
        target = self._xy_to_cell(event.x, event.y)

        if target:
            p.col = target[0]
            p.row = target[1]
        else:
            p.col = self._drag["orig_col"]
            p.row = self._drag["orig_row"]

        self._drag       = None
        self._hover_cell = None
        self.reset_cell_colours()
        self.app.run_validation()

    def _on_hover(self, event):
        # Cursor changes when hovering a tile
        cell = self._xy_to_cell(event.x, event.y)
        if cell and self._placement_at(*cell):
            self.config(cursor="fleur")
        else:
            self.config(cursor="")

    def _on_leave(self, event):
        self.reset_cell_colours()
        self._hover_cell = None

    # ── Public API ────────────────────────────────────────────────────────────

    def add_equipment(self, eq_type: str, col: int, row: int) -> bool:
        """Place a new equipment tile.  Returns False if cell is no-park."""
        p = PlacedEquipment(eq_type=eq_type, col=col, row=row)
        self.placements.append(p)
        self._draw_tile(p)
        return True

    def clear(self):
        self.delete("tile")
        self.delete("tile_label")
        self.placements.clear()
        self.reset_cell_colours()

# ── Equipment Palette ─────────────────────────────────────────────────────────

class EquipmentPalette(tk.Frame):
    """Left panel showing draggable equipment buttons to add to the grid."""

    def __init__(self, master, app: "ParkingMatrix", **kw):
        super().__init__(master, bg="#F9FAFB", **kw)
        self.app = app

        tk.Label(
            self, text="Equipment", font=("Segoe UI", 11, "bold"),
            bg="#F9FAFB", fg="#111827",
        ).pack(pady=(16, 8))

        for eq_type, (label, colour, _) in EQUIPMENT_TYPES.items():
            self._make_button(eq_type, label, colour)

        # Divider
        ttk.Separator(self, orient="horizontal").pack(fill="x", padx=12, pady=14)

        tk.Label(
            self, text="Drag tiles onto\ndesignated stalls.",
            font=("Segoe UI", 8), bg="#F9FAFB", fg="#6B7280",
            justify="center",
        ).pack()

    def _make_button(self, eq_type: str, label: str, colour: str):
        btn = tk.Button(
            self,
            text=f"＋  {label}",
            font=("Segoe UI", 9, "bold"),
            bg=colour, fg="white",
            activebackground=colour, activeforeground="white",
            relief="flat", bd=0,
            padx=10, pady=8, cursor="hand2",
            command=lambda t=eq_type: self.app.add_equipment_prompt(t),
        )
        btn.pack(fill="x", padx=12, pady=4)

# ── Status Bar ────────────────────────────────────────────────────────────────

class StatusBar(tk.Frame):
    def __init__(self, master, **kw):
        super().__init__(master, bg="#E5E7EB", **kw)
        self._var = tk.StringVar(value="Ready.")
        self._lbl = tk.Label(
            self, textvariable=self._var,
            font=("Segoe UI", 9), bg="#E5E7EB", fg="#374151",
            anchor="w", padx=10,
        )
        self._lbl.pack(side="left", fill="x", expand=True)

    def set(self, msg: str, error: bool = False):
        self._var.set(msg)
        self._lbl.config(fg="#DC2626" if error else "#374151")

# ── Violation Panel ───────────────────────────────────────────────────────────

class RightPane(tk.Frame):
    """Tabbed right panel: Violations tab + How to Use tab."""

    _HOW_TO = (
        "HOW TO USE\n"
        "──────────────────────\n\n"
        "1  ADD EQUIPMENT\n"
        "   Click a coloured button in\n"
        "   the left palette, enter a\n"
        "   column (0-11) and row (0-7)\n"
        "   in the dialog, then click\n"
        "   Place.\n\n"
        "2  DRAG & DROP\n"
        "   Click and drag any placed\n"
        "   tile to a new cell. Release\n"
        "   to drop it there.\n"
        "   Green highlight = valid.\n"
        "   Red highlight   = invalid.\n\n"
        "3  GRID ZONES\n"
        "   Light blue = designated stall\n"
        "   (equipment may be placed).\n"
        "   Grey = open ramp (no stall).\n"
        "   Dark hatched = no-park zone\n"
        "   (placement always illegal).\n\n"
        "4  VALIDATION\n"
        "   Violations are shown here\n"
        "   and tiles turn red.\n"
        "   Rules enforced:\n"
        "   - Must land on a stall.\n"
        "   - Cannot enter no-park zone.\n"
        "   - Max 1 GPU/ASU/Belt per stall.\n"
        "   - Max 2 Baggage Carts per stall.\n"
        "   - No two large units (GPU/\n"
        "     ASU/Belt) on the same stall.\n\n"
        "5  TOOLBAR BUTTONS\n"
        "   Clear Grid  - remove everything.\n"
        "   Auto-Place  - fill stalls with a\n"
        "     random sample of equipment.\n"
        "   Export Audit - save a JSON\n"
        "     report (PASS / FAIL status,\n"
        "     all placements + violations).\n\n"
        "6  TIPS\n"
        "   Hover a toolbar button to see\n"
        "   its tooltip.\n"
        "   Resize the window to see more\n"
        "   of the grid at once.\n"
        "   Scroll bars appear when the\n"
        "   grid is larger than the view.\n"
    )

    def __init__(self, master, **kw):
        super().__init__(master, bg="#F3F4F6", **kw)

        style = ttk.Style(self)
        style.configure("Side.TNotebook",        background="#F3F4F6")
        style.configure("Side.TNotebook.Tab",    font=("Segoe UI", 9, "bold"),
                        padding=[8, 4])

        nb = ttk.Notebook(self, style="Side.TNotebook")
        nb.pack(fill="both", expand=True, padx=4, pady=4)

        # ── Violations tab ──────────────────────────────────────────────────
        v_frame = tk.Frame(nb, bg="#FEF2F2")
        nb.add(v_frame, text="  Violations  ")

        self._v_text = tk.Text(
            v_frame, font=("Consolas", 8), bg="#FEF2F2", fg="#7F1D1D",
            relief="flat", state="disabled", wrap="word",
            width=26,
        )
        v_scroll = tk.Scrollbar(v_frame, command=self._v_text.yview)
        self._v_text.config(yscrollcommand=v_scroll.set)
        v_scroll.pack(side="right", fill="y")
        self._v_text.pack(fill="both", expand=True, padx=(6, 0), pady=6)

        # ── How to Use tab ──────────────────────────────────────────────────
        h_frame = tk.Frame(nb, bg="#F0F4FF")
        nb.add(h_frame, text="  How to Use  ")

        h_text = tk.Text(
            h_frame, font=("Segoe UI", 8), bg="#F0F4FF", fg="#1E3A5F",
            relief="flat", state="normal", wrap="word",
            width=26,
        )
        h_scroll = tk.Scrollbar(h_frame, command=h_text.yview)
        h_text.config(yscrollcommand=h_scroll.set)
        h_scroll.pack(side="right", fill="y")
        h_text.pack(fill="both", expand=True, padx=(6, 0), pady=6)
        h_text.insert("1.0", self._HOW_TO)
        h_text.config(state="disabled")

    def update(self, violations: list[tuple[PlacedEquipment, str]]):
        self._v_text.config(state="normal")
        self._v_text.delete("1.0", "end")
        if not violations:
            self._v_text.insert("end", "No violations detected.")
        else:
            for p, reason in violations:
                self._v_text.insert(
                    "end",
                    f"[{p.eq_type}] ({p.col},{p.row})\n  -> {reason}\n\n",
                )
        self._v_text.config(state="disabled")


# ── Main Application ──────────────────────────────────────────────────────────

class ParkingMatrix(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Ramp Equipment Parking Matrix")
        self.resizable(True, True)
        self.minsize(900, 540)
        self.configure(bg="#F3F4F6")

        self._validator = ValidationEngine()
        self._violations: list[tuple[PlacedEquipment, str]] = []

        self._build_ui()
        self._fit_to_screen()
        self.run_validation()

    # ── UI construction ───────────────────────────────────────────────────────

    def _build_ui(self):
        # ── Title bar ──
        title_bar = tk.Frame(self, bg="#1E3A5F")
        title_bar.pack(fill="x")
        tk.Label(
            title_bar,
            text="✈  Ramp Equipment Parking Matrix",
            font=("Segoe UI", 13, "bold"),
            bg="#1E3A5F", fg="white", pady=10, padx=16,
        ).pack(side="left")

        # ── Toolbar ──
        toolbar = tk.Frame(self, bg="#374151", pady=5)
        toolbar.pack(fill="x")
        for label, cmd, tip in [
            ("🗑  Clear Grid",      self._cmd_clear,     "Remove all equipment"),
            ("🤖  Auto-Place",      self._cmd_auto_place,"Randomly fill stalls"),
            ("📋  Export Audit",    self._cmd_export,    "Save JSON audit report"),
        ]:
            btn = tk.Button(
                toolbar, text=label,
                font=("Segoe UI", 9, "bold"),
                bg="#4B5563", fg="white",
                activebackground="#6B7280", activeforeground="white",
                relief="flat", padx=12, pady=5, cursor="hand2",
                command=cmd,
            )
            btn.pack(side="left", padx=(8, 0), pady=3)
            self._add_tooltip(btn, tip)

        # ── Legend ──
        legend_frame = tk.Frame(toolbar, bg="#374151")
        legend_frame.pack(side="right", padx=12)
        for colour, text in [
            (CLR_STALL,   "Stall"),
            (CLR_RAMP,    "Open Ramp"),
            (CLR_NO_PARK, "No-Park"),
            (CLR_VIOLATION, "Violation"),
        ]:
            dot = tk.Label(legend_frame, bg=colour, width=2, relief="solid", bd=1)
            dot.pack(side="left", padx=(4, 1))
            tk.Label(
                legend_frame, text=text,
                font=("Segoe UI", 8), bg="#374151", fg="#D1D5DB",
            ).pack(side="left", padx=(0, 6))

        # ── Body ──
        body = tk.Frame(self, bg="#F3F4F6")
        body.pack(fill="both", expand=True)

        # Left palette
        self._palette = EquipmentPalette(body, self)
        self._palette.pack(side="left", fill="y")

        # Grid canvas (scrollable)
        canvas_frame = tk.Frame(body, bg="#F3F4F6")
        canvas_frame.pack(side="left", fill="both", expand=True, padx=8, pady=8)

        h_scroll = tk.Scrollbar(canvas_frame, orient="horizontal")
        v_scroll = tk.Scrollbar(canvas_frame, orient="vertical")
        h_scroll.pack(side="bottom", fill="x")
        v_scroll.pack(side="right",  fill="y")

        self._grid = RampGrid(canvas_frame, self,
                              xscrollcommand=h_scroll.set,
                              yscrollcommand=v_scroll.set)
        self._grid.pack(side="left", fill="both", expand=True)
        h_scroll.config(command=self._grid.xview)
        v_scroll.config(command=self._grid.yview)
        self._grid.config(
            scrollregion=(0, 0,
                          COLS * CELL_SIZE + GRID_PAD * 2,
                          ROWS * CELL_SIZE + GRID_PAD * 2)
        )

        # Right pane (Violations + How to Use)
        self._violation_panel = RightPane(body, width=220)
        self._violation_panel.pack(side="right", fill="y")
        self._violation_panel.pack_propagate(False)

        # ── Status bar ──
        self._status = StatusBar(self)
        self._status.pack(fill="x", side="bottom")

    def _fit_to_screen(self):
        """Size and centre the window so it fits within 90 % of the screen."""
        self.update_idletasks()
        sw = self.winfo_screenwidth()
        sh = self.winfo_screenheight()
        max_w = int(sw * 0.90)
        max_h = int(sh * 0.90)
        # Natural size needed by the grid
        nat_w = COLS * CELL_SIZE + GRID_PAD * 2 + 160 + 230  # palette + right pane
        nat_h = ROWS * CELL_SIZE + GRID_PAD * 2 + 120         # title + toolbar + status
        win_w = min(nat_w, max_w)
        win_h = min(nat_h, max_h)
        x = (sw - win_w) // 2
        y = (sh - win_h) // 2
        self.geometry(f"{win_w}x{win_h}+{x}+{y}")

    @staticmethod
    def _add_tooltip(widget, text: str):
        tip = None

        def enter(e):
            nonlocal tip
            x = widget.winfo_rootx() + 20
            y = widget.winfo_rooty() + widget.winfo_height() + 4
            tip = tk.Toplevel(widget)
            tip.wm_overrideredirect(True)
            tip.wm_geometry(f"+{x}+{y}")
            tk.Label(
                tip, text=text, font=("Segoe UI", 8),
                bg="#1F2937", fg="white", padx=6, pady=3,
            ).pack()

        def leave(e):
            nonlocal tip
            if tip:
                tip.destroy()
                tip = None

        widget.bind("<Enter>", enter)
        widget.bind("<Leave>", leave)

    # ── Validation ────────────────────────────────────────────────────────────

    def run_validation(self):
        self._violations = self._validator.validate(self._grid.placements)
        self._grid.redraw_tiles(self._violations)
        self._violation_panel.update(self._violations)
        placed = len(self._grid.placements)
        v_count = len(self._violations)
        if v_count:
            self._status.set(
                f"{placed} equipment placed  |  ⚠ {v_count} violation(s) detected",
                error=True,
            )
        else:
            self._status.set(
                f"{placed} equipment placed  |  ✓ All placements valid"
            )

    # ── Commands ──────────────────────────────────────────────────────────────

    def add_equipment_prompt(self, eq_type: str):
        """Open a small dialog to pick a stall coordinate."""
        dlg = tk.Toplevel(self)
        dlg.title(f"Place {EQUIPMENT_TYPES[eq_type][0]}")
        dlg.resizable(False, False)
        dlg.grab_set()
        dlg.configure(bg="#F9FAFB")

        tk.Label(
            dlg, text=f"Place  {EQUIPMENT_TYPES[eq_type][0]}",
            font=("Segoe UI", 11, "bold"),
            bg="#F9FAFB", fg="#111827",
        ).grid(row=0, column=0, columnspan=4, padx=16, pady=(14, 6))

        tk.Label(dlg, text="Column (0–11):", bg="#F9FAFB",
                 font=("Segoe UI", 9)).grid(row=1, column=0, padx=(14, 4), pady=4, sticky="e")
        col_var = tk.StringVar(value="2")
        tk.Spinbox(dlg, from_=0, to=COLS - 1, textvariable=col_var,
                   width=4, font=("Segoe UI", 9)).grid(row=1, column=1, padx=4, pady=4)

        tk.Label(dlg, text="Row (0–7):", bg="#F9FAFB",
                 font=("Segoe UI", 9)).grid(row=1, column=2, padx=(12, 4), pady=4, sticky="e")
        row_var = tk.StringVar(value="2")
        tk.Spinbox(dlg, from_=0, to=ROWS - 1, textvariable=row_var,
                   width=4, font=("Segoe UI", 9)).grid(row=1, column=3, padx=(4, 14), pady=4)

        def confirm():
            try:
                c, r = int(col_var.get()), int(row_var.get())
            except ValueError:
                messagebox.showerror("Input Error", "Please enter valid integers.", parent=dlg)
                return
            self._grid.add_equipment(eq_type, c, r)
            self.run_validation()
            dlg.destroy()

        btn_frame = tk.Frame(dlg, bg="#F9FAFB")
        btn_frame.grid(row=2, column=0, columnspan=4, pady=(6, 14))
        tk.Button(
            btn_frame, text="Place", command=confirm,
            font=("Segoe UI", 9, "bold"),
            bg=EQUIPMENT_TYPES[eq_type][1], fg="white",
            activebackground=EQUIPMENT_TYPES[eq_type][1],
            relief="flat", padx=12, pady=5, cursor="hand2",
        ).pack(side="left", padx=4)
        tk.Button(
            btn_frame, text="Cancel", command=dlg.destroy,
            font=("Segoe UI", 9),
            bg="#E5E7EB", fg="#374151",
            relief="flat", padx=12, pady=5, cursor="hand2",
        ).pack(side="left", padx=4)

        dlg.update_idletasks()
        x = self.winfo_rootx() + (self.winfo_width()  - dlg.winfo_reqwidth())  // 2
        y = self.winfo_rooty() + (self.winfo_height() - dlg.winfo_reqheight()) // 2
        dlg.geometry(f"+{x}+{y}")

    def _cmd_clear(self):
        if not self._grid.placements:
            self._status.set("Grid is already empty.")
            return
        if messagebox.askyesno("Clear Grid",
                               "Remove all equipment from the ramp?",
                               parent=self):
            self._grid.clear()
            self.run_validation()

    def _cmd_auto_place(self):
        """Fill available stalls with a representative mix of equipment."""
        self._grid.clear()

        available = [cell for cell in STALL_CELLS]
        random.shuffle(available)

        # Place ~60 % of stalls, weighted by equipment type
        targets = available[: int(len(available) * 0.60)]
        type_pool = (
            ["GPU"] * 4 + ["ASU"] * 4 + ["BELT"] * 4 + ["BAG"] * 8
        )
        for cell, eq_type in zip(targets, random.choices(type_pool, k=len(targets))):
            self._grid.add_equipment(eq_type, *cell)

        self.run_validation()
        self._status.set(f"Auto-placed {len(targets)} equipment items.")

    def _cmd_export(self):
        if not self._grid.placements:
            messagebox.showinfo("Export", "No equipment placed yet.", parent=self)
            return

        path = filedialog.asksaveasfilename(
            parent=self,
            defaultextension=".json",
            filetypes=[("JSON files", "*.json"), ("All files", "*.*")],
            title="Save Parking Audit",
            initialfile="ramp_parking_audit.json",
        )
        if not path:
            return

        # Build report
        violations_map: dict[str, list[str]] = {}
        for p, reason in self._violations:
            key = f"{p.eq_type}@({p.col},{p.row})"
            violations_map.setdefault(key, []).append(reason)

        report = {
            "audit_title":   "Ramp Equipment Parking Audit",
            "grid_size":     {"cols": COLS, "rows": ROWS},
            "total_placed":  len(self._grid.placements),
            "total_violations": len(self._violations),
            "status":        "PASS" if not self._violations else "FAIL",
            "placements": [
                {
                    "equipment_type": p.eq_type,
                    "label":          EQUIPMENT_TYPES[p.eq_type][0],
                    "col":            p.col,
                    "row":            p.row,
                    "valid":          id(p) not in {id(v[0]) for v in self._violations},
                }
                for p in self._grid.placements
            ],
            "violations": [
                {"equipment": p.eq_type, "col": p.col, "row": p.row, "reason": reason}
                for p, reason in self._violations
            ],
            "no_park_zones": sorted(list(NO_PARK_CELLS)),
            "stall_cells":   sorted(list(STALL_CELLS)),
        }

        try:
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(report, fh, indent=2)
            self._status.set(f"Audit exported → {path}")
        except OSError as exc:
            messagebox.showerror("Export Failed", str(exc), parent=self)


# ── Entry point ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    app = ParkingMatrix()
    app.mainloop()

"""ReflowDeck desktop serial monitor and solder-paste library."""

import argparse
import csv
import math
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from queue import Empty, Queue
import sqlite3
import sys
from threading import Event, Thread
import time
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
import webbrowser

from oven_backends import RF100
from rf100 import RF100Error, temperature_from_reply
from paste_catalog import (
    PasteIdentityRequired, exact_paste_match, find_pastes, load_bundled_catalog,
    load_catalog, paste_key, read_paste_csv, save_import, search_key,
)
from thermal_model import estimate_joint, sample_curve, seconds_above


BG = "#101923"
PANEL = "#192634"
EDGE = "#35495B"
GRID = "#293D4F"
TEXT = "#F2F7FC"
MUTED = "#A8BED1"
ACCENT = "#64E7C3"
AMBER = "#FFBF79"
FONT = "TkDefaultFont"


def demo_temperature(elapsed):
    return round(23 + 4 * (1 - math.exp(-elapsed / 25)) + math.sin(elapsed / 5))


def load_log(path):
    with open(path, newline="", encoding="utf-8-sig") as source:
        rows = csv.DictReader(source)
        headers = rows.fieldnames or []
        elapsed_key = "elapsed_s" if "elapsed_s" in headers else "capture_elapsed_s"
        if elapsed_key not in headers or "temperature_c" not in headers:
            raise ValueError("The CSV needs elapsed_s or capture_elapsed_s, and temperature_c.")
        samples = []
        points = []
        start = None
        for row in rows:
            elapsed = float(row[elapsed_key])
            temperature = float(row["temperature_c"])
            if not math.isfinite(elapsed) or elapsed < 0 or not math.isfinite(temperature) or temperature < -273.15:
                raise ValueError(f"Invalid temperature sample at CSV line {rows.line_num}.")
            if start is None:
                start = elapsed
            elapsed -= start
            if points and elapsed < points[-1][0]:
                raise ValueError(f"Time runs backward at CSV line {rows.line_num}.")
            samples.append((row.get("timestamp") or "", f"{elapsed:.3f}", temperature))
            points.append((elapsed, temperature))
    if not samples:
        raise ValueError("The CSV contains no temperature samples.")
    return samples, points


class Chart(tk.Canvas):
    def __init__(self, parent, empty, **kwargs):
        super().__init__(parent, background=PANEL, highlightthickness=0, height=300, **kwargs)
        self.empty = empty
        self.points = []
        self.estimate = []
        self.reference = None
        self.measurement = False
        self.bind("<Configure>", self.redraw)

    def show(self, points, *, estimate=(), threshold=None, measurement=False):
        self.points = points
        self.estimate = estimate
        self.reference = threshold
        self.measurement = measurement
        self.redraw()

    def redraw(self, _event=None):
        self.delete("all")
        width, height = self.winfo_width(), self.winfo_height()
        if width < 180 or height < 120:
            return
        left, right, top, bottom = 54, width - 18, 30, height - 46
        values = [point[1] for trace in (self.points, self.estimate) for point in trace]
        if self.reference is not None:
            values.append(self.reference)
        low_value, high_value = min(values, default=0), max(values, default=80)
        span = high_value - low_value
        step = 5 if span <= 20 else 20 if span <= 80 else max(50, math.ceil(span / 5))
        low = step * math.floor((low_value - step / 2) / step)
        high = step * math.ceil((high_value + step / 2) / step)
        last_time = self.points[-1][0] if self.points else 0
        max_time = max(10, math.ceil(last_time / 5) * 5)

        def place(seconds, celsius):
            x = left + seconds / max_time * (right - left)
            y = bottom - (celsius - low) / (high - low) * (bottom - top)
            return x, y

        self.create_text(left, 12, text="°C", fill=MUTED, anchor="w", font=FONT)
        for value in range(low, high + 1, step):
            _, y = place(0, value)
            self.create_line(left, y, right, y, fill=GRID)
            self.create_text(left - 8, y, text=str(value), fill=MUTED, anchor="e", font=FONT)
        for division in range(6):
            seconds = max_time * division / 5
            x, _ = place(seconds, low)
            self.create_line(x, top, x, bottom, fill=GRID)
            self.create_text(x, bottom + 12, text=f"{seconds:g}", fill=MUTED, font=FONT)
        self.create_text((left + right) / 2, height - 10, text="Elapsed time (s)", fill=MUTED, font=FONT)

        if self.reference is not None:
            _, y = place(0, self.reference)
            self.create_line(left, y, right, y, fill=MUTED, dash=(3, 5))
            self.create_text(right - 6, y - 10, text=f"Reflow threshold {self.reference:g} °C", fill=MUTED, anchor="e", font=FONT)
        if not self.points:
            self.create_text((left + right) / 2, (top + bottom) / 2, text=self.empty,
                             fill=MUTED, width=right - left - 12, justify="center", font=FONT)
            return

        def draw_line(trace, color, dash=()):
            if not trace:
                return []
            stride = max(1, len(trace) // 1800)
            visible = list(trace[::stride])
            if visible[-1] != trace[-1]:
                visible.append(trace[-1])
            if len(visible) > 1:
                coordinates = [value for point in visible for value in place(*point)]
                self.create_line(*coordinates, fill=color, dash=dash, width=3, joinstyle="round")
            return visible

        points = draw_line(self.points, ACCENT)
        draw_line(self.estimate, AMBER, (7, 5))
        for x, y in (points[-1:] if self.measurement else points):
            x, y = place(x, y)
            self.create_oval(x - 3, y - 3, x + 3, y + 3, fill=ACCENT, outline=PANEL)


class PasteDetailsDialog(simpledialog.Dialog):
    def body(self, master):
        self.fields = {}
        for row, (key, label) in enumerate((
            ("maker", "Manufacturer"), ("part", "Exact part number"),
            ("alloy", "Alloy (optional)"), ("source", "Source URL (optional)"),
        )):
            ttk.Label(master, text=label).grid(row=row, column=0, sticky="w", padx=(6, 8), pady=4)
            field = ttk.Entry(master, width=32)
            field.grid(row=row, column=1, sticky="ew", padx=(0, 6), pady=4)
            self.fields[key] = field
        return self.fields["maker"]

    def validate(self):
        self.result = {key: field.get().strip() for key, field in self.fields.items()}
        if not self.result["maker"] or not self.result["part"]:
            messagebox.showerror("Paste details", "Enter the manufacturer and part number.", parent=self)
            return False
        return True


class Workbench:
    def __init__(self, root, backend=RF100, *, pastes=None):
        self.root = root
        self.backend = backend
        root.title("ReflowDeck")
        root.geometry("1120x735")
        root.minsize(890, 650)
        root.configure(background=BG)
        root.protocol("WM_DELETE_WINDOW", self.close)

        self.ports = []
        self.pastes = load_catalog() if pastes is None else pastes
        self.results = []
        self.selected_paste = None
        self.preview_paste = None
        self.samples = []
        self.points = []
        self.demo = False
        self.demo_start = None
        self.demo_timer = None
        self.trace_kind = "log"
        self.events = Queue()
        self.cancel = None
        self.stop_requested = Event()
        self.closing = False
        self.status = tk.StringVar(value="Disconnected")
        self.port_status = tk.StringVar()
        self.port_value = tk.StringVar()
        self.search = tk.StringVar()
        self.reading = tk.StringVar(value="— °C")
        self.reading_label = tk.StringVar(value="Oven sensor")
        self.show_estimate = tk.BooleanVar(value=False)
        self.lag = tk.StringVar(value="20")
        self.start_temperature = tk.StringVar()
        self.estimate_summary = tk.StringVar()
        self.library_message = tk.StringVar()

        self.configure_style()
        self.build()
        for variable in (self.show_estimate, self.lag, self.start_temperature):
            variable.trace_add("write", self.update_live_chart)
        self.refresh_ports()
        self.refresh_pastes()
        self.root.after(70, self.process_events)
        self.root.after(2500, self.look_for_ports)

    def configure_style(self):
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure("TFrame", background=BG)
        style.configure("Panel.TFrame", background=PANEL)
        style.configure("TLabel", background=BG, foreground=TEXT, font=(FONT, 10))
        style.configure("Panel.TLabel", background=PANEL, foreground=TEXT, font=(FONT, 10))
        style.configure("Quiet.TLabel", background=PANEL, foreground=MUTED, font=(FONT, 10))
        style.configure("Estimate.TLabel", background=PANEL, foreground=AMBER, font=(FONT, 10))
        style.configure("Panel.TCheckbutton", background=PANEL, foreground=TEXT, padding=2)
        style.map("Panel.TCheckbutton", background=[("active", PANEL)], foreground=[("active", TEXT)])
        style.configure("Muted.TLabel", background=BG, foreground=MUTED, font=(FONT, 10))
        style.configure("Title.TLabel", font=(FONT, 22, "bold"), background=BG, foreground=TEXT)
        style.configure("Section.TLabel", font=(FONT, 14, "bold"), background=PANEL, foreground=TEXT)
        style.configure("Reading.TLabel", font=(FONT, 35, "bold"), background=PANEL, foreground=ACCENT)
        style.configure("State.TLabel", background=BG, foreground=ACCENT, font=(FONT, 11, "bold"))
        style.configure("TButton", padding=(13, 8), background=EDGE, foreground=TEXT, borderwidth=0)
        style.map("TButton", background=[("active", GRID)], foreground=[("disabled", MUTED)])
        style.configure("Action.TButton", background=ACCENT, foreground=BG, font=(FONT, 10, "bold"))
        style.configure("Stop.TButton", background=AMBER, foreground=BG, font=(FONT, 10, "bold"))
        style.map("Action.TButton", background=[("disabled", EDGE), ("active", "#A1F2D8")],
                  foreground=[("disabled", MUTED), ("!disabled", BG)])
        style.configure("TEntry", padding=7, fieldbackground=BG, foreground=TEXT,
                        insertcolor=TEXT, bordercolor=EDGE, selectbackground=ACCENT, selectforeground=BG)
        style.configure("TCombobox", padding=6, fieldbackground=BG, foreground=TEXT,
                        background=EDGE, arrowcolor=TEXT, insertcolor=TEXT, bordercolor=EDGE)
        style.map("TCombobox", fieldbackground=[("readonly", BG)], foreground=[("readonly", TEXT)])
        self.root.option_add("*TCombobox*Listbox.background", BG)
        self.root.option_add("*TCombobox*Listbox.foreground", TEXT)
        self.root.option_add("*TCombobox*Listbox.selectBackground", ACCENT)
        self.root.option_add("*TCombobox*Listbox.selectForeground", BG)
        style.configure("TNotebook", borderwidth=0, background=PANEL)
        style.configure("TNotebook.Tab", background=EDGE, foreground=TEXT, padding=(12, 8))
        style.map("TNotebook.Tab", foreground=[("selected", ACCENT)], background=[("selected", PANEL)])

    def build(self):
        main = ttk.Frame(self.root, padding=(22, 16, 22, 14))
        main.pack(fill="both", expand=True)
        main.columnconfigure(0, weight=1, minsize=470)
        main.columnconfigure(1, minsize=355)
        main.rowconfigure(2, weight=1)

        title = ttk.Frame(main)
        title.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 15))
        title.columnconfigure(0, weight=1)
        ttk.Label(title, text="ReflowDeck", style="Title.TLabel").grid(row=0, column=0, sticky="w")
        if self.backend.stage_reference is not None:
            ttk.Button(title, text="Oven reference", command=self.show_oven_reference).grid(
                row=0, column=1, padx=(0, 14), sticky="e"
            )
        ttk.Label(title, textvariable=self.status, style="State.TLabel").grid(row=0, column=2, sticky="e")

        connection = ttk.Frame(main, style="Panel.TFrame", padding=(13, 11))
        connection.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(0, 12))
        connection.columnconfigure(1, weight=1)
        ttk.Label(connection, text=self.backend.name, style="Panel.TLabel").grid(row=0, column=0, padx=(0, 10))
        self.combo = ttk.Combobox(connection, textvariable=self.port_value, width=36)
        self.combo.grid(row=0, column=1, sticky="ew")
        self.rescan = ttk.Button(connection, text="Rescan", command=self.refresh_ports)
        self.rescan.grid(row=0, column=2, padx=(8, 0))
        self.connect = ttk.Button(connection, text="Connect", style="Action.TButton", command=self.toggle_connection)
        self.connect.grid(row=0, column=3, padx=(8, 0))
        self.demo_button = ttk.Button(connection, text="Demo", command=self.toggle_demo)
        self.demo_button.grid(row=0, column=4, padx=(8, 0))
        self.stop_button = ttk.Button(connection, text="Stop outputs", style="Stop.TButton",
                                      command=self.request_stop_outputs)
        if self.backend.open_stop_session:
            self.stop_button.grid(row=0, column=5, padx=(8, 0))
        ttk.Label(connection, textvariable=self.port_status, style="Quiet.TLabel").grid(
            row=1, column=1, columnspan=5, sticky="w", pady=(6, 0)
        )

        monitor = ttk.Frame(main, style="Panel.TFrame", padding=(14, 11))
        monitor.grid(row=2, column=0, sticky="nsew", padx=(0, 10))
        monitor.columnconfigure(0, weight=1)
        monitor.rowconfigure(2, weight=1)
        meter = ttk.Frame(monitor, style="Panel.TFrame")
        meter.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        meter.columnconfigure(0, weight=1)
        ttk.Label(meter, textvariable=self.reading_label, style="Quiet.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(meter, textvariable=self.reading, style="Reading.TLabel").grid(row=1, column=0, sticky="w")
        log_actions = ttk.Frame(meter, style="Panel.TFrame")
        log_actions.grid(row=1, column=1, sticky="e")
        self.import_log = ttk.Button(log_actions, text="Open log", command=self.open_log)
        self.import_log.pack(side="left", padx=(0, 7))
        self.export = ttk.Button(log_actions, text="Save log CSV", command=self.save_log, state="disabled")
        self.export.pack(side="left")

        estimate = ttk.Frame(monitor, style="Panel.TFrame")
        estimate.grid(row=1, column=0, sticky="ew", pady=(0, 8))
        ttk.Checkbutton(estimate, text="Joint estimate", variable=self.show_estimate, style="Panel.TCheckbutton").grid(
            row=0, column=0, sticky="w", padx=(0, 8)
        )
        ttk.Label(estimate, text="Lag (s)", style="Quiet.TLabel").grid(row=0, column=1, sticky="e")
        ttk.Entry(estimate, textvariable=self.lag, width=5).grid(row=0, column=2, padx=(5, 12))
        ttk.Label(estimate, text="Start °C (optional)", style="Quiet.TLabel").grid(row=0, column=3, sticky="e")
        ttk.Entry(estimate, textvariable=self.start_temperature, width=6).grid(row=0, column=4, padx=(5, 0))
        ttk.Label(estimate, textvariable=self.estimate_summary, style="Estimate.TLabel", wraplength=415).grid(
            row=1, column=0, columnspan=5, sticky="w", pady=(4, 0)
        )

        self.plots = ttk.Notebook(monitor)
        self.plots.grid(row=2, column=0, sticky="nsew")
        self.live_chart = Chart(self.plots, "Connect the RF100 or open Demo to see a trace.")
        self.profile_chart = Chart(self.plots, "Select a paste to see its datasheet curve.")
        self.plots.add(self.live_chart, text="Live temperature")
        self.plots.add(self.profile_chart, text="Paste reference")

        library = ttk.Frame(main, style="Panel.TFrame", width=355, padding=(14, 11))
        library.grid(row=2, column=1, sticky="nsew")
        library.grid_propagate(False)
        library.columnconfigure(0, weight=1)
        library.rowconfigure(3, weight=1, minsize=130)
        library_header = ttk.Frame(library, style="Panel.TFrame")
        library_header.grid(row=0, column=0, sticky="ew")
        ttk.Label(library_header, text="Paste library", style="Section.TLabel").pack(side="left")
        ttk.Button(library_header, text="Import CSV", command=self.import_pastes).pack(side="right")
        ttk.Label(library, text="Search by part number, maker or alloy", style="Quiet.TLabel").grid(
            row=1, column=0, sticky="w", pady=(7, 4)
        )
        self.search_box = ttk.Entry(library, textvariable=self.search)
        self.search_box.grid(row=2, column=0, sticky="ew", pady=(0, 9))
        self.search.trace_add("write", self.refresh_pastes)
        self.root.bind("<Control-f>", lambda _event: self.search_box.focus_set())

        results = ttk.Frame(library, style="Panel.TFrame")
        results.grid(row=3, column=0, sticky="nsew")
        results.columnconfigure(0, weight=1)
        results.rowconfigure(0, weight=1)
        self.paste_list = tk.Listbox(results, background=BG, foreground=TEXT, selectbackground=ACCENT,
                                     selectforeground=BG, highlightcolor=ACCENT, highlightbackground=EDGE,
                                     highlightthickness=1, borderwidth=0, activestyle="none", font=(FONT, 11),
                                     height=5, width=20, exportselection=False)
        self.paste_list.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(results, command=self.paste_list.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.paste_list.configure(yscrollcommand=scroll.set)
        self.paste_list.bind("<<ListboxSelect>>", self.show_current_paste)

        self.paste_title = ttk.Label(library, style="Section.TLabel")
        self.paste_title.grid(row=4, column=0, sticky="w", pady=(13, 5))
        self.paste_details = ttk.Label(library, style="Quiet.TLabel", justify="left", wraplength=284)
        self.paste_details.grid(row=5, column=0, sticky="ew", pady=(0, 10))
        library.bind("<Configure>", lambda event: self.paste_details.configure(wraplength=max(245, event.width - 30)))
        actions = ttk.Frame(library, style="Panel.TFrame")
        actions.grid(row=6, column=0, sticky="w")
        self.datasheet = ttk.Button(actions, text="Open datasheet", command=self.open_datasheet, state="disabled")
        self.datasheet.pack(side="left", padx=(0, 7))
        self.export_reference = ttk.Button(actions, text="Save curve CSV", command=self.save_reference, state="disabled")
        self.export_reference.pack(side="left", padx=(0, 7))
        self.preview_button = ttk.Button(actions, text="Preview lag", command=self.preview_curve, state="disabled")
        self.preview_button.pack(side="left")
        ttk.Label(library, textvariable=self.library_message, style="Quiet.TLabel").grid(row=7, column=0, sticky="w", pady=(6, 0))

        ttk.Label(main, text="The paste curve describes the PCB temperature. Verify it on your board with a thermocouple.",
                  style="Muted.TLabel").grid(row=3, column=0, columnspan=2, sticky="w", pady=(11, 0))

    def show_oven_reference(self):
        reference = self.backend.stage_reference
        if reference is None:
            return None
        dialog = self.root.children.get("oven_reference")
        if dialog is not None:
            dialog.deiconify()
            dialog.lift()
            return dialog

        dialog = tk.Toplevel(self.root, name="oven_reference", background=PANEL)
        dialog.title(f"{self.backend.name} reference")
        dialog.transient(self.root)
        dialog.bind("<Escape>", lambda _event: dialog.destroy())
        content = ttk.Frame(dialog, style="Panel.TFrame", padding=16)
        content.pack(fill="both", expand=True)
        ttk.Label(content, text="Oven stage temperatures (°C)", style="Section.TLabel").pack(anchor="w")

        table = ttk.Frame(content, style="Panel.TFrame")
        table.pack(fill="x", pady=(6, 12))
        for column in range(1, len(reference.columns)):
            table.columnconfigure(column, weight=1)
        for row, values in enumerate((reference.columns, *reference.rows)):
            style = "Quiet.TLabel" if row == 0 else "Panel.TLabel"
            for column, value in enumerate(values):
                ttk.Label(table, text=value, style=style).grid(
                    row=row, column=column, sticky="w" if column == 0 else "", padx=6, pady=4
                )

        for note in reference.notes:
            ttk.Label(content, text=note, style="Quiet.TLabel", justify="left", wraplength=565).pack(
                anchor="w", pady=(0, 5)
            )

        actions = ttk.Frame(content, style="Panel.TFrame")
        actions.pack(fill="x", pady=(8, 0))
        ttk.Button(actions, text="Open manual", command=lambda: webbrowser.open(reference.source)).pack(side="left")
        ttk.Button(actions, text="Close", command=dialog.destroy).pack(side="right")
        return dialog

    def refresh_ports(self):
        try:
            ports = self.backend.find_ports()
        except (RF100Error, OSError) as exc:
            self.port_status.set(str(exc))
            return
        previous = self.port_value.get()
        previous_devices = {port.label: port.device for port in self.ports}
        self.ports = ports
        self.combo.configure(values=[port.label for port in ports])
        if previous in {port.label for port in ports}:
            return
        device = previous_devices.get(previous, previous)
        if previous and previous not in previous_devices:
            return  # Keep a manually entered device path.
        previous_match = next((port for port in ports if port.device == device), None)
        match = previous_match or self.backend.preferred_port(ports)
        self.port_value.set(match.label if match else "")
        if match and match.known_adapter:
            self.port_status.set("Matching Prolific adapter found. Connect to verify the oven.")
        elif ports:
            self.port_status.set("Select the oven’s adapter, or enter its serial device path.")
        else:
            self.port_status.set("Attach the USB-to-serial adapter to connect.")

    def look_for_ports(self):
        if self.cancel is None and not self.demo and not self.closing:
            self.refresh_ports()
        self.root.after(2500, self.look_for_ports)

    def refresh_pastes(self, *_):
        self.results = find_pastes(self.pastes, self.search.get())
        self.paste_list.delete(0, "end")
        for paste in self.results:
            self.paste_list.insert("end", f"{paste['maker']}  {paste['part']}")
        query = search_key(self.search.get())
        if query:
            exact = [index for index, paste in enumerate(self.results) if exact_paste_match(paste, query)]
            if len(self.results) == 1:
                self.paste_list.selection_set(0)
            elif len(exact) == 1:
                self.paste_list.selection_set(exact[0])
        self.show_current_paste()

    def show_current_paste(self, _event=None):
        selection = self.paste_list.curselection()
        paste = self.results[selection[0]] if selection else None
        self.selected_paste = paste
        if paste is None:
            self.paste_title.configure(text="No matching paste" if not self.results else "Select a paste")
            self.paste_details.configure(text="Try the part number printed on its label." if not self.results else "")
            self.profile_chart.show([])
        else:
            self.paste_title.configure(text=paste["part"])
            details = "  ·  ".join(paste[field] for field in ("maker", "alloy", "origin") if paste.get(field))
            self.paste_details.configure(text=f"{details}\n{paste['summary']}")
            self.profile_chart.show(paste["curve"], threshold=paste.get("threshold_c"))
            if self.cancel is None and not self.demo:
                self.plots.select(self.profile_chart)
        self.datasheet.configure(state="normal" if paste and paste.get("source") else "disabled")
        self.export_reference.configure(state="normal" if paste and paste["curve"] else "disabled")
        self.refresh_preview_button()
        self.update_live_chart()

    def reset_trace(self):
        self.samples = []
        self.points = []
        self.reading.set("— °C")
        self.update_live_chart()
        self.export.configure(state="disabled")
        self.plots.select(self.live_chart)

    def record(self, stamp, elapsed, celsius):
        timestamp = stamp.isoformat(timespec="milliseconds")
        self.samples.append((timestamp, f"{elapsed:.3f}", celsius))
        self.points.append((elapsed, celsius))
        self.reading.set(f"{celsius:g} °C")
        self.update_live_chart()
        self.export.configure(state="normal")

    def joint_parameters(self):
        try:
            lag = float(self.lag.get().replace(",", "."))
            text = self.start_temperature.get().strip().replace(",", ".")
            start = float(text) if text else None
        except ValueError as exc:
            raise ValueError("Enter numeric values for lag and start temperature.") from exc
        return lag, start

    def update_live_chart(self, *_):
        estimates = []
        threshold = None
        summary = ""
        if self.show_estimate.get():
            try:
                estimates = estimate_joint(self.points, *self.joint_parameters())
                if estimates:
                    peak = max(temperature for _, temperature in estimates)
                    summary = f"Dashed amber: estimated joint peak ≈ {peak:.0f} °C"
                    paste = self.preview_paste if self.trace_kind == "preview" else self.selected_paste
                    if paste:
                        threshold = paste.get("threshold_c")
                    if threshold is not None:
                        duration = seconds_above(estimates, threshold)
                        summary += f"  ·  ≈ {duration:.0f} s above {threshold:g} °C"
                else:
                    summary = "The estimate appears when temperature data is available."
            except ValueError as exc:
                summary = str(exc)
        self.estimate_summary.set(summary)
        self.live_chart.show(self.points, estimate=estimates, measurement=True, threshold=threshold)

    def toggle_connection(self):
        if self.cancel is not None:
            self.cancel.set()
            self.status.set("Disconnecting…")
            self.connect.configure(state="disabled")
            self.stop_button.configure(state="disabled")
            return
        self.start_session()

    def start_session(self, *, stop_only=False):
        chosen = self.port_value.get().strip()
        if not chosen:
            self.port_status.set("Select or enter a serial port first.")
            self.combo.focus_set()
            return
        device = next((port.device for port in self.ports if port.label == chosen), chosen)
        if not stop_only:
            self.trace_kind = "log"
            self.reading_label.set("Oven sensor")
            self.reset_trace()
        self.stop_requested.clear()
        self.cancel = Event()
        self.refresh_preview_button()
        self.status.set("Stopping outputs…" if stop_only else "Connecting…")
        self.port_status.set(f"Opening {device}  ·  {self.backend.serial_settings}")
        self.connect.configure(text="Connect" if stop_only else "Disconnect", state="disabled" if stop_only else "normal")
        for widget in (self.combo, self.rescan, self.demo_button, self.import_log, self.stop_button):
            widget.configure(state="disabled")
        Thread(target=self.monitor, args=(device, self.cancel, stop_only), daemon=True).start()

    def request_stop_outputs(self):
        if self.cancel is None:
            self.start_session(stop_only=True)
            return
        self.stop_requested.set()
        self.stop_button.configure(state="disabled")
        self.port_status.set("Waiting for the oven to acknowledge Stop…")

    def monitor(self, device, cancel, stop_only):
        problem = None
        stopped = False
        open_session = self.backend.open_stop_session if stop_only else self.backend.open_session
        try:
            with open_session(device) as oven:
                if stop_only:
                    oven.stop_outputs()
                    stopped = True
                    return
                self.events.put(("connected", device))
                start = time.monotonic()
                while True:
                    if self.stop_requested.is_set():
                        self.stop_requested.clear()
                        oven.stop_outputs()
                        self.events.put(("outputs stopped",))
                    if cancel.is_set():
                        break
                    celsius = oven.temperature()
                    self.events.put(("sample", datetime.now().astimezone(), time.monotonic() - start, celsius))
                    self.stop_requested.wait(1)
        except (RF100Error, OSError) as exc:
            problem = str(exc)
        finally:
            self.events.put(("finished", problem, stopped))

    def process_events(self):
        while True:
            try:
                event, *values = self.events.get_nowait()
            except Empty:
                break
            if event == "connected" and not self.cancel.is_set():
                self.status.set("Connected")
                self.port_status.set(f"Oven linked on {values[0]}  ·  {self.backend.serial_settings}")
                if self.backend.open_stop_session:
                    self.stop_button.configure(state="normal")
            elif event == "outputs stopped" and not self.cancel.is_set():
                self.port_status.set("Oven acknowledged heater 0, fan 0 and run disable.")
                self.stop_button.configure(state="normal")
            elif event == "sample":
                self.record(*values)
            elif event == "finished":
                self.cancel = None
                if self.closing:
                    self.root.destroy()
                    return
                self.status.set("Disconnected")
                self.port_status.set("Oven acknowledged heater 0, fan 0 and run disable." if values[1] else "Serial port released.")
                self.stop_button.configure(state="normal")
                self.refresh_preview_button()
                for widget in (self.combo, self.rescan, self.demo_button, self.import_log, self.connect):
                    widget.configure(state="normal")
                self.connect.configure(text="Connect")
                if values[0]:
                    messagebox.showerror("RF100 connection", values[0], parent=self.root)
        self.root.after(70, self.process_events)

    def toggle_demo(self):
        self.demo = not self.demo
        self.refresh_preview_button()
        self.demo_button.configure(text="End demo" if self.demo else "Demo")
        self.connect.configure(state="disabled" if self.demo else "normal")
        self.import_log.configure(state="disabled" if self.demo else "normal")
        self.stop_button.configure(state="disabled" if self.demo else "normal")
        self.status.set("Demo  ·  simulated data" if self.demo else "Disconnected")
        if self.demo:
            self.trace_kind = "demo"
            self.reading_label.set("Simulated oven temp")
            self.reset_trace()
            self.demo_start = time.monotonic()
            self.demo_tick()
        elif self.demo_timer is not None:
            self.root.after_cancel(self.demo_timer)
            self.demo_timer = None

    def demo_tick(self):
        if self.demo:
            elapsed = time.monotonic() - self.demo_start
            self.record(datetime.now().astimezone(), elapsed, demo_temperature(elapsed))
            self.demo_timer = self.root.after(650, self.demo_tick)

    def open_datasheet(self):
        webbrowser.open(self.selected_paste["source"])

    def refresh_preview_button(self):
        available = self.selected_paste and self.selected_paste["curve"] and self.cancel is None and not self.demo
        self.preview_button.configure(state="normal" if available else "disabled")

    def preview_curve(self):
        self.preview_paste = self.selected_paste
        self.points = sample_curve(self.preview_paste["curve"])
        self.samples = [("", f"{seconds:.3f}", f"{celsius:.2f}") for seconds, celsius in self.points]
        self.trace_kind = "preview"
        self.status.set("Profile preview")
        self.port_status.set(f"Preview assumes the oven follows the {self.preview_paste['part']} curve exactly.")
        self.reading_label.set("Assumed oven peak")
        self.reading.set(f"{max(celsius for _, celsius in self.points):g} °C")
        self.show_estimate.set(True)
        self.plots.select(self.live_chart)
        self.export.configure(state="normal")

    def import_pastes(self):
        path = filedialog.askopenfilename(parent=self.root, filetypes=[("Curve tables", "*.csv *.tsv")])
        if not path:
            return
        try:
            try:
                pastes = read_paste_csv(path)
            except PasteIdentityRequired:
                details = PasteDetailsDialog(self.root, title="Add paste details").result
                if not details:
                    return
                pastes = read_paste_csv(path, details)
            save_import(pastes)
            self.pastes = load_catalog()
        except (OSError, ValueError, csv.Error, sqlite3.Error) as exc:
            messagebox.showerror("Could not import paste CSV", str(exc), parent=self.root)
            return
        self.search.set(pastes[0]["part"] if len(pastes) == 1 else "")
        count = len(pastes)
        self.library_message.set(f"Imported {count} {'paste' if count == 1 else 'pastes'} into your library.")

    def open_log(self):
        path = filedialog.askopenfilename(parent=self.root, filetypes=[("CSV files", "*.csv")])
        if not path:
            return
        try:
            samples, points = load_log(path)
        except (OSError, ValueError, TypeError) as exc:
            messagebox.showerror("Could not open log", str(exc), parent=self.root)
            return
        self.trace_kind = "log"
        self.samples, self.points = samples, points
        self.status.set("Recorded log")
        self.port_status.set(Path(path).name)
        self.reading_label.set("Recorded oven temp")
        self.reading.set(f"{points[-1][1]:g} °C")
        self.update_live_chart()
        self.plots.select(self.live_chart)
        self.export.configure(state="normal")

    def save_log(self):
        suffix = datetime.now().strftime("%Y%m%d-%H%M%S")
        file_name = f"reflowdeck-{self.trace_kind}-{suffix}.csv"
        header = ("timestamp", "elapsed_s", "temperature_c")
        rows = self.samples
        if self.show_estimate.get():
            try:
                lag, start = self.joint_parameters()
                estimates = estimate_joint(self.points, lag, start)
            except ValueError as exc:
                messagebox.showerror("Could not export the joint estimate", str(exc), parent=self.root)
                return
            header += ("joint_estimate_c", "joint_lag_s", "joint_start_c")
            initial = estimates[0][1] if estimates else ""
            rows = [(*row, f"{estimate:.2f}", lag, initial) for row, (_, estimate) in zip(rows, estimates)]
        self.save_csv(file_name, header, rows)

    def save_reference(self):
        paste = self.selected_paste
        self.save_csv(f"{paste['part']}-reference.csv", ("elapsed_s", "board_temperature_c"), paste["curve"])

    def save_csv(self, file_name, header, rows):
        path = filedialog.asksaveasfilename(parent=self.root, initialfile=file_name, defaultextension=".csv",
                                           filetypes=[("CSV files", "*.csv")])
        if path:
            try:
                with open(path, "w", newline="", encoding="utf-8") as destination:
                    writer = csv.writer(destination)
                    writer.writerow(header)
                    writer.writerows(rows)
            except OSError as exc:
                messagebox.showerror("Could not save CSV", str(exc), parent=self.root)

    def close(self):
        if self.cancel is None:
            self.root.destroy()
        else:
            self.closing = True
            self.cancel.set()
            self.connect.configure(state="disabled")
            self.status.set("Disconnecting…")


def self_test():
    import serial
    from serial.tools import list_ports

    profiles = load_bundled_catalog()
    keys = {paste_key(profile) for profile in profiles}
    if not keys or len(keys) != len(profiles):
        raise ValueError("The bundled paste catalog is empty or contains duplicate parts.")
    for profile in profiles:
        curve = profile["curve"]
        if len(curve) < 2 or any(a[0] >= b[0] for a, b in zip(curve, curve[1:])):
            raise ValueError(f"Invalid bundled curve for {profile['part']}.")
    if temperature_from_reply(bytes.fromhex("a1 38 02 00 26 a3 b4")) != 38:
        raise ValueError("The RF100 temperature decoder failed its self-test.")
    estimate = estimate_joint([(0, 100), (20, 100)], 20, initial_c=20)[-1][1]
    if not math.isclose(estimate, 100 - 80 / math.e):
        raise ValueError("The joint model failed its self-test.")
    with sqlite3.connect(":memory:") as database:
        if database.execute("SELECT 1").fetchone() != (1,):
            raise ValueError("The bundled SQLite runtime failed its self-test.")
    if not callable(serial.Serial) or not callable(list_ports.comports):
        raise ValueError("The serial runtime is unavailable.")
    tcl_version = tk.Tcl().eval("info patchlevel")
    if sys.stdout is not None:
        print(f"ReflowDeck self-test passed with Tcl {tcl_version} and {len(profiles)} paste profiles.")
    return profiles


def smoke_gui(profiles):
    root = tk.Tk()
    root.withdraw()
    try:
        app = Workbench(root, replace(RF100, find_ports=lambda: []), pastes=profiles)
        app.search.set(profiles[0]["part"])
        app.preview_curve()
        root.update_idletasks()
        if not app.live_chart.estimate or app.status.get() != "Profile preview":
            raise ValueError("The desktop could not render a paste preview.")
        reference = app.show_oven_reference()
        root.update_idletasks()
        if reference is None or reference.title() != "Fortex RF100 reference":
            raise ValueError("The desktop could not open the RF100 reference.")
    finally:
        root.destroy()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    checks = parser.add_mutually_exclusive_group()
    checks.add_argument("--self-test", action="store_true", help="check the bundled runtimes without opening the desktop")
    checks.add_argument("--smoke-gui", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.self_test or args.smoke_gui:
        profiles = self_test()
        if args.smoke_gui:
            smoke_gui(profiles)
        return 0

    root = tk.Tk()
    try:
        Workbench(root)
    except (OSError, ValueError, sqlite3.Error) as exc:
        root.withdraw()
        messagebox.showerror("Could not open the paste library", str(exc), parent=root)
        root.destroy()
        return 1
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Desktop temperature monitor and solder-paste reference library for the RF100."""

import csv
import json
import math
from datetime import datetime
from pathlib import Path
from queue import Empty, Queue
import re
from threading import Event, Thread
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import webbrowser

from rf100 import Oven, RF100Error, auto_port, list_ports


BG = "#101923"
PANEL = "#192634"
EDGE = "#35495B"
GRID = "#293D4F"
TEXT = "#F2F7FC"
MUTED = "#A8BED1"
ACCENT = "#64E7C3"
AMBER = "#FFBF79"
FONT = "TkDefaultFont"


def load_catalog(path=None):
    path = path or Path(__file__).with_name("paste_profiles.json")
    with path.open(encoding="utf-8") as source:
        return json.load(source)


def search_key(text):
    return re.sub(r"[^a-z0-9]", "", text.casefold())


def exact_paste_match(paste, query):
    names = [paste["part"], *paste.get("aliases", [])]
    names.append(f"{paste['maker']} {paste['part']}")
    return bool(query) and query in map(search_key, names)


def find_pastes(pastes, search):
    query = search_key(search)
    terms = [term for term in map(search_key, search.split()) if term]
    matched = []
    for paste in pastes:
        text = search_key(" ".join([paste["maker"], paste["part"], paste["alloy"], *paste.get("aliases", [])]))
        exact = exact_paste_match(paste, query)
        if query in text or all(term in text for term in terms):
            matched.append((not exact, paste["maker"], paste["part"], paste))
    return [entry[-1] for entry in sorted(matched, key=lambda entry: entry[:3])]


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
            temperature = int(row["temperature_c"])
            if not math.isfinite(elapsed) or elapsed < 0 or not 0 <= temperature <= 65535:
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
        self.reference = None
        self.measurement = False
        self.bind("<Configure>", self.redraw)

    def show(self, points, *, threshold=None, measurement=False):
        self.points = points
        self.reference = threshold
        self.measurement = measurement
        self.redraw()

    def redraw(self, _event=None):
        self.delete("all")
        width, height = self.winfo_width(), self.winfo_height()
        if width < 180 or height < 120:
            return
        left, right, top, bottom = 54, width - 18, 30, height - 46
        values = [point[1] for point in self.points]
        if self.reference is not None:
            values.append(self.reference)
        low_value, high_value = min(values, default=0), max(values, default=80)
        span = high_value - low_value
        step = 5 if span <= 20 else 20 if span <= 80 else 50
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
            self.create_line(left, y, right, y, fill=AMBER, dash=(5, 5))
            self.create_text(right - 6, y - 10, text=f"Reflow threshold {self.reference} °C", fill=AMBER, anchor="e", font=FONT)
        if not self.points:
            self.create_text((left + right) / 2, (top + bottom) / 2, text=self.empty,
                             fill=MUTED, width=right - left - 12, justify="center", font=FONT)
            return

        # A long run can outgrow the screen. Keep the final point visible.
        stride = max(1, len(self.points) // 1800)
        points = self.points[::stride]
        if points[-1] != self.points[-1]:
            points = [*points, self.points[-1]]
        coordinates = [value for point in points for value in place(*point)]
        if len(points) > 1:
            self.create_line(*coordinates, fill=ACCENT, width=3, joinstyle="round")
        for x, y in (points[-1:] if self.measurement else points):
            x, y = place(x, y)
            self.create_oval(x - 3, y - 3, x + 3, y + 3, fill=ACCENT, outline=PANEL)


class Workbench:
    def __init__(self, root):
        self.root = root
        root.title("RF100 Workbench")
        root.geometry("1120x735")
        root.minsize(890, 650)
        root.configure(background=BG)
        root.protocol("WM_DELETE_WINDOW", self.close)

        self.ports = []
        self.pastes = load_catalog()
        self.results = []
        self.selected_paste = None
        self.samples = []
        self.points = []
        self.demo = False
        self.demo_start = None
        self.demo_timer = None
        self.trace_is_demo = False
        self.events = Queue()
        self.cancel = None
        self.closing = False
        self.status = tk.StringVar(value="Disconnected")
        self.port_status = tk.StringVar()
        self.port_value = tk.StringVar()
        self.search = tk.StringVar()
        self.reading = tk.StringVar(value="— °C")

        self.configure_style()
        self.build()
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
        style.configure("Muted.TLabel", background=BG, foreground=MUTED, font=(FONT, 10))
        style.configure("Title.TLabel", font=(FONT, 22, "bold"), background=BG, foreground=TEXT)
        style.configure("Section.TLabel", font=(FONT, 14, "bold"), background=PANEL, foreground=TEXT)
        style.configure("Reading.TLabel", font=(FONT, 35, "bold"), background=PANEL, foreground=ACCENT)
        style.configure("State.TLabel", background=BG, foreground=ACCENT, font=(FONT, 11, "bold"))
        style.configure("TButton", padding=(13, 8), background=EDGE, foreground=TEXT, borderwidth=0)
        style.map("TButton", background=[("active", GRID)], foreground=[("disabled", MUTED)])
        style.configure("Action.TButton", background=ACCENT, foreground=BG, font=(FONT, 10, "bold"))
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
        ttk.Label(title, text="RF100 Workbench", style="Title.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(title, textvariable=self.status, style="State.TLabel").grid(row=0, column=1, sticky="e")

        connection = ttk.Frame(main, style="Panel.TFrame", padding=(13, 11))
        connection.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(0, 12))
        connection.columnconfigure(1, weight=1)
        ttk.Label(connection, text="Serial port", style="Panel.TLabel").grid(row=0, column=0, padx=(0, 10))
        self.combo = ttk.Combobox(connection, textvariable=self.port_value, width=36)
        self.combo.grid(row=0, column=1, sticky="ew")
        self.rescan = ttk.Button(connection, text="Rescan", command=self.refresh_ports)
        self.rescan.grid(row=0, column=2, padx=(8, 0))
        self.connect = ttk.Button(connection, text="Connect", style="Action.TButton", command=self.toggle_connection)
        self.connect.grid(row=0, column=3, padx=(8, 0))
        self.demo_button = ttk.Button(connection, text="Demo", command=self.toggle_demo)
        self.demo_button.grid(row=0, column=4, padx=(8, 0))
        ttk.Label(connection, textvariable=self.port_status, style="Quiet.TLabel").grid(
            row=1, column=1, columnspan=4, sticky="w", pady=(6, 0)
        )

        monitor = ttk.Frame(main, style="Panel.TFrame", padding=(14, 11))
        monitor.grid(row=2, column=0, sticky="nsew", padx=(0, 10))
        monitor.columnconfigure(0, weight=1)
        monitor.rowconfigure(1, weight=1)
        meter = ttk.Frame(monitor, style="Panel.TFrame")
        meter.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        meter.columnconfigure(0, weight=1)
        ttk.Label(meter, text="Oven sensor", style="Quiet.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(meter, textvariable=self.reading, style="Reading.TLabel").grid(row=1, column=0, sticky="w")
        log_actions = ttk.Frame(meter, style="Panel.TFrame")
        log_actions.grid(row=1, column=1, sticky="e")
        self.import_log = ttk.Button(log_actions, text="Open log", command=self.open_log)
        self.import_log.pack(side="left", padx=(0, 7))
        self.export = ttk.Button(log_actions, text="Save log CSV", command=self.save_log, state="disabled")
        self.export.pack(side="left")

        self.plots = ttk.Notebook(monitor)
        self.plots.grid(row=1, column=0, sticky="nsew")
        self.live_chart = Chart(self.plots, "Connect the RF100 or open Demo to see a trace.")
        self.profile_chart = Chart(self.plots, "Select a paste to see its datasheet curve.")
        self.plots.add(self.live_chart, text="Live temperature")
        self.plots.add(self.profile_chart, text="Paste reference")

        library = ttk.Frame(main, style="Panel.TFrame", width=355, padding=(14, 11))
        library.grid(row=2, column=1, sticky="nsew")
        library.grid_propagate(False)
        library.columnconfigure(0, weight=1)
        library.rowconfigure(3, weight=1, minsize=130)
        ttk.Label(library, text="Paste library", style="Section.TLabel").grid(row=0, column=0, sticky="w")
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
        self.export_reference.pack(side="left")

        ttk.Label(main, text="The paste curve describes the PCB temperature. Verify it on your board with a thermocouple.",
                  style="Muted.TLabel").grid(row=3, column=0, columnspan=2, sticky="w", pady=(11, 0))

    def refresh_ports(self):
        try:
            ports = list_ports()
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
        match = previous_match or auto_port(ports)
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
            self.paste_details.configure(text=f"{paste['maker']}  ·  {paste['alloy']}\n{paste['summary']}")
            self.profile_chart.show(paste["curve"], threshold=paste.get("threshold_c"))
            if self.cancel is None and not self.demo:
                self.plots.select(self.profile_chart)
        self.datasheet.configure(state="normal" if paste else "disabled")
        self.export_reference.configure(state="normal" if paste and paste["curve"] else "disabled")

    def reset_trace(self):
        self.samples = []
        self.points = []
        self.reading.set("— °C")
        self.live_chart.show([])
        self.export.configure(state="disabled")
        self.plots.select(self.live_chart)

    def record(self, stamp, elapsed, celsius):
        timestamp = stamp.isoformat(timespec="milliseconds")
        self.samples.append((timestamp, f"{elapsed:.3f}", celsius))
        self.points.append((elapsed, celsius))
        self.reading.set(f"{celsius} °C")
        self.live_chart.show(self.points, measurement=True)
        self.export.configure(state="normal")

    def toggle_connection(self):
        if self.cancel is not None:
            self.cancel.set()
            self.status.set("Disconnecting…")
            self.connect.configure(state="disabled")
            return
        chosen = self.port_value.get().strip()
        if not chosen:
            self.port_status.set("Select or enter a serial port first.")
            self.combo.focus_set()
            return
        device = next((port.device for port in self.ports if port.label == chosen), chosen)
        self.trace_is_demo = False
        self.reset_trace()
        self.cancel = Event()
        self.status.set("Connecting…")
        self.port_status.set(f"Opening {device} at 9600 baud.")
        self.connect.configure(text="Disconnect", state="normal")
        for widget in (self.combo, self.rescan, self.demo_button, self.import_log):
            widget.configure(state="disabled")
        Thread(target=self.monitor, args=(device, self.cancel), daemon=True).start()

    def monitor(self, device, cancel):
        problem = None
        try:
            with Oven(device) as oven:
                self.events.put(("connected", device))
                start = time.monotonic()
                while not cancel.is_set():
                    celsius = oven.temperature()
                    self.events.put(("sample", datetime.now().astimezone(), time.monotonic() - start, celsius))
                    cancel.wait(1)
        except (RF100Error, OSError) as exc:
            problem = str(exc)
        finally:
            self.events.put(("finished", problem))

    def process_events(self):
        while True:
            try:
                event, *values = self.events.get_nowait()
            except Empty:
                break
            if event == "connected" and not self.cancel.is_set():
                self.status.set("Connected")
                self.port_status.set(f"Oven linked on {values[0]}  ·  9600 8N1")
            elif event == "sample":
                self.record(*values)
            elif event == "finished":
                self.cancel = None
                if self.closing:
                    self.root.destroy()
                    return
                self.status.set("Disconnected")
                self.port_status.set("Serial port released.")
                for widget in (self.combo, self.rescan, self.demo_button, self.import_log, self.connect):
                    widget.configure(state="normal")
                self.connect.configure(text="Connect")
                if values[0]:
                    messagebox.showerror("RF100 connection", values[0], parent=self.root)
        self.root.after(70, self.process_events)

    def toggle_demo(self):
        self.demo = not self.demo
        self.demo_button.configure(text="End demo" if self.demo else "Demo")
        self.connect.configure(state="disabled" if self.demo else "normal")
        self.import_log.configure(state="disabled" if self.demo else "normal")
        self.status.set("Demo  ·  simulated data" if self.demo else "Disconnected")
        if self.demo:
            self.trace_is_demo = True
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

    def open_log(self):
        path = filedialog.askopenfilename(parent=self.root, filetypes=[("CSV files", "*.csv")])
        if not path:
            return
        try:
            samples, points = load_log(path)
        except (OSError, ValueError, TypeError) as exc:
            messagebox.showerror("Could not open log", str(exc), parent=self.root)
            return
        self.trace_is_demo = False
        self.samples, self.points = samples, points
        self.status.set("Recorded log")
        self.port_status.set(Path(path).name)
        self.reading.set(f"{points[-1][1]} °C")
        self.live_chart.show(points, measurement=True)
        self.plots.select(self.live_chart)
        self.export.configure(state="normal")

    def save_log(self):
        suffix = datetime.now().strftime("%Y%m%d-%H%M%S")
        kind = "demo" if self.trace_is_demo else "log"
        file_name = f"rf100-{kind}-{suffix}.csv"
        self.save_csv(file_name, ("timestamp", "elapsed_s", "temperature_c"), self.samples)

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


def main():
    root = tk.Tk()
    try:
        Workbench(root)
    except (OSError, ValueError) as exc:
        root.withdraw()
        messagebox.showerror("Could not open the paste library", str(exc), parent=root)
        root.destroy()
        return 1
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Model-specific session factories for the ReflowDeck desktop app."""

from dataclasses import dataclass
from functools import partial
from typing import Callable, Optional

import rf100


@dataclass(frozen=True)
class StageReference:
    source: str
    columns: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    notes: tuple[str, ...]


@dataclass(frozen=True)
class OvenBackend:
    name: str
    serial_settings: str
    find_ports: Callable
    preferred_port: Callable
    open_session: Callable
    open_stop_session: Optional[Callable] = None
    stage_reference: Optional[StageReference] = None


RF100 = OvenBackend(
    "Fortex RF100", "9600 8N1", rf100.list_ports, rf100.auto_port, rf100.Oven,
    open_stop_session=partial(rf100.Oven, recover_link=True),
    stage_reference=StageReference(
        source="https://docs.rs-online.com/a377/A700000009046816.pdf#page=16",
        columns=("Alloy", "READY", "HEAT", "WELD", "HOLD", "COOL"),
        rows=(
            ("Sn63/Pb37 or Sn60/Pb40", "130–150", "170–180", "230–240", "180", "150"),
            ("Sn42/Bi58", "100–120", "120–130", "180–200", "150", "150"),
            ("Sn96.5/Ag3.5", "130–150", "180–190", "240–250", "240", "150"),
            ("Front-panel limits", "70–130", "120–300", "120–300", "70–230", "70–200"),
        ),
        notes=(
            "READY is preheat and WELD is reflow. COOL ends when the oven reaches the cooling target.",
            "The alloy table gives temperatures without dwell times. Some examples exceed the READY or HOLD "
            "limits stated for the front panel on page 10.",
            "Use the datasheet for your exact paste and measure the PCB temperature when validating a run.",
        ),
    ),
)

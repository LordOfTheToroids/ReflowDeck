"""Model-specific session factories for the ReflowDeck desktop app."""

from dataclasses import dataclass
from typing import Callable

import rf100


@dataclass(frozen=True)
class OvenBackend:
    name: str
    serial_settings: str
    find_ports: Callable
    preferred_port: Callable
    open_session: Callable
    can_stop_outputs: bool = False


RF100 = OvenBackend("Fortex RF100", "9600 8N1", rf100.list_ports, rf100.auto_port, rf100.Oven, can_stop_outputs=True)

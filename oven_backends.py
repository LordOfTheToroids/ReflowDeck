"""Model-specific session factories for the ReflowDeck desktop app."""

from dataclasses import dataclass
from functools import partial
from typing import Callable, Optional

import rf100


@dataclass(frozen=True)
class OvenBackend:
    name: str
    serial_settings: str
    find_ports: Callable
    preferred_port: Callable
    open_session: Callable
    open_stop_session: Optional[Callable] = None


RF100 = OvenBackend(
    "Fortex RF100", "9600 8N1", rf100.list_ports, rf100.auto_port, rf100.Oven,
    open_stop_session=partial(rf100.Oven, recover_link=True),
)

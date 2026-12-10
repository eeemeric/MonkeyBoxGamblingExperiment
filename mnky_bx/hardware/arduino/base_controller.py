"""
Abstract controller interface shared by the real and mock hardware controllers.
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Callable, Dict, Optional


@dataclass
class ControllerStats:
    """Running counts kept by a controller."""
    total_commands: int = 0
    successful_commands: int = 0
    failed_commands: int = 0
    motor_movements: int = 0
    button_presses: Dict[str, int] = field(default_factory=dict)


class BaseController(ABC):
    """Interface every hardware controller implements."""

    def __init__(self, config: Optional[Dict] = None):
        self.config = config or {}
        self.is_connected = False
        self.is_running = False
        self.button_callback: Optional[Callable] = None
        self.stats = ControllerStats()

    def get_stats(self) -> ControllerStats:
        return self.stats

    def reset_stats(self):
        self.stats = ControllerStats()

    @abstractmethod
    def connect(self) -> bool: ...

    @abstractmethod
    def disconnect(self) -> bool: ...

    @abstractmethod
    def health_check(self) -> Dict: ...

    @abstractmethod
    def start_button_listener(self, callback: Callable) -> bool: ...

    @abstractmethod
    def stop_button_listener(self) -> bool: ...

    @abstractmethod
    def set_led(self, led: str, state: bool) -> bool: ...

    @abstractmethod
    def home_motor(self, timeout_ms: int = 5000) -> bool: ...

    @abstractmethod
    def move_motor(self, position_mm: float, duration_ms: int = 500, wait: bool = True) -> bool: ...

    @abstractmethod
    def get_motor_position(self) -> Optional[float]: ...

    @abstractmethod
    def is_motor_moving(self) -> bool: ...

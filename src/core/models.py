from __future__ import annotations

import ipaddress
import random
from dataclasses import dataclass, field
from typing import Literal
from urllib.parse import urlsplit


ActionKind = Literal[
    "click",
    "double_click",
    "drag",
    "keyboard",
    "form_input",
    "resize",
    "offline",
]

ACTION_TYPES: tuple[ActionKind, ...] = (
    "click",
    "double_click",
    "drag",
    "keyboard",
    "form_input",
    "resize",
    "offline",
)


@dataclass
class RunConfig:
    target_mode: Literal["web", "electron"] = "web"
    target: str = "http://localhost:5173"
    action_count: int = 50
    delay_ms: int = 20
    seed: int = 0
    weights: dict[str, int] = field(default_factory=lambda: {kind: 1 for kind in ACTION_TYPES})
    exclude_selectors: list[str] = field(default_factory=list)
    continue_on_error: bool = False
    viewport: tuple[int, int] = (1280, 800)

    def validate(self) -> None:
        if self.target_mode not in ("web", "electron"):
            raise ValueError("target_mode must be 'web' or 'electron'")
        if not isinstance(self.target, str) or not _is_safe_target(self.target_mode, self.target):
            raise ValueError("target must be a safe URL for the selected target mode")
        if type(self.action_count) is not int or not 50 <= self.action_count <= 5000:
            raise ValueError("action_count must be an integer from 50 to 5000")
        if type(self.delay_ms) is not int or not 5 <= self.delay_ms <= 200:
            raise ValueError("delay_ms must be an integer from 5 to 200")
        if type(self.seed) is not int:
            raise ValueError("seed must be an integer")
        if (
            not isinstance(self.viewport, tuple)
            or len(self.viewport) != 2
            or any(type(dimension) is not int or dimension <= 0 for dimension in self.viewport)
        ):
            raise ValueError("viewport must be a pair of positive integers")
        if not isinstance(self.exclude_selectors, list) or any(
            not isinstance(selector, str) for selector in self.exclude_selectors
        ):
            raise ValueError("exclude_selectors must be a list of strings")
        if type(self.continue_on_error) is not bool:
            raise ValueError("continue_on_error must be a boolean")
        _validate_weights(self.weights)


@dataclass
class ActionRecord:
    index: int
    kind: str
    params: dict[str, object]
    timestamp: str
    result: str
    error: str | None


@dataclass
class RunEvent:
    event_type: str
    timestamp: str
    payload: dict[str, object]


@dataclass
class RunReport:
    schema_version: int
    run_id: str
    started_at: str
    finished_at: str | None
    config: RunConfig
    status: str
    reason: str | None = None
    actions: list[ActionRecord] = field(default_factory=list)
    errors: list[dict[str, object]] = field(default_factory=list)
    metrics: dict[str, object] = field(default_factory=dict)
    screenshot_path: str | None = None


class ActionGenerator:
    def __init__(self, seed: int, weights: dict[str, int]):
        if type(seed) is not int:
            raise ValueError("seed must be an integer")
        _validate_weights(weights)
        self._random = random.Random(seed)
        self._actions = tuple(kind for kind in ACTION_TYPES if weights.get(kind, 0) > 0)
        self._weights = tuple(weights[kind] for kind in self._actions)
        cumulative = []
        total = 0
        for weight in self._weights:
            total += weight
            cumulative.append(total)
        self._cumulative_weights = tuple(cumulative)

    def next_action(self, index: int) -> tuple[str, dict[str, object]]:
        selected_weight = self._random.randrange(self._cumulative_weights[-1])
        kind_index = next(
            action_index
            for action_index, boundary in enumerate(self._cumulative_weights)
            if selected_weight < boundary
        )
        kind = self._actions[kind_index]
        return kind, self._parameters_for(kind)

    def _parameters_for(self, kind: ActionKind) -> dict[str, object]:
        rng = self._random
        if kind in ("click", "double_click"):
            return {"x": rng.randrange(1280), "y": rng.randrange(800)}
        if kind == "drag":
            return {
                "start_x": rng.randrange(1280),
                "start_y": rng.randrange(800),
                "end_x": rng.randrange(1280),
                "end_y": rng.randrange(800),
            }
        if kind == "keyboard":
            keys = ("ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "Enter", "Escape", "Space")
            return {"key": rng.choice(keys)}
        if kind == "form_input":
            length = rng.randint(1, 24)
            alphabet = "abcdefghijklmnopqrstuvwxyz0123456789"
            return {"value": "".join(rng.choices(alphabet, k=length))}
        if kind == "resize":
            return {"width": rng.randint(640, 1920), "height": rng.randint(480, 1200)}
        return {"offline": bool(rng.getrandbits(1))}


def _validate_weights(weights: dict[str, int]) -> None:
    if not isinstance(weights, dict) or not weights:
        raise ValueError("weights must be a non-empty mapping")
    if any(kind not in ACTION_TYPES for kind in weights):
        raise ValueError("weights contain an unknown action type")
    if any(type(weight) is not int or weight < 0 for weight in weights.values()):
        raise ValueError("action weights must be non-negative integers")
    if not any(weight > 0 for weight in weights.values()):
        raise ValueError("at least one action weight must be positive")


def _is_safe_target(mode: str, target: str) -> bool:
    if (
        not target
        or target != target.strip()
        or any(char.isspace() or ord(char) < 32 or char == "\\" for char in target)
    ):
        return False
    try:
        parsed = urlsplit(target)
        hostname = parsed.hostname
        parsed.port
    except ValueError:
        return False
    if not hostname or parsed.username is not None or parsed.password is not None:
        return False
    if mode == "web":
        return parsed.scheme in ("http", "https")
    if mode != "electron" or parsed.scheme != "http":
        return False
    normalized_hostname = hostname.lower().rstrip(".")
    if normalized_hostname == "localhost" or normalized_hostname.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(normalized_hostname).is_loopback
    except ValueError:
        return False

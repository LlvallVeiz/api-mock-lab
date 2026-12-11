"""Latency and fault injection with seeded, deterministic randomness.

Each route owns a ``random.Random`` seeded from its config, so a test that
sets ``seed`` sees the exact same sequence of delays / errors / drops on
every run. Evaluation order per request (see server.py):

1. draw the latency and sleep for it,
2. draw for a dropped connection (socket closed, no response),
3. draw for an error response (default HTTP 500),
4. otherwise serve the normal (possibly scenario) response.

Draws happen in that fixed order, which is what makes seeded sequences
reproducible: changing the order would change every downstream draw.
"""
from __future__ import annotations

import random
import threading
from dataclasses import dataclass
from typing import Any


@dataclass
class LatencyConfig:
    """``fixed_ms`` for a constant delay, or ``min_ms``/``max_ms`` for a
    seeded uniform random delay in that range."""

    fixed_ms: float | None = None
    min_ms: float | None = None
    max_ms: float | None = None
    seed: int | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "LatencyConfig":
        data = data or {}
        cfg = cls(
            fixed_ms=_opt_float(data.get("fixed_ms")),
            min_ms=_opt_float(data.get("min_ms")),
            max_ms=_opt_float(data.get("max_ms")),
            seed=data.get("seed"),
        )
        cfg.validate()
        return cfg

    def validate(self) -> None:
        for name in ("fixed_ms", "min_ms", "max_ms"):
            value = getattr(self, name)
            if value is not None and value < 0:
                raise ValueError(f"latency {name} must be >= 0, got {value}")
        if (self.min_ms is None) != (self.max_ms is None):
            raise ValueError("latency needs both min_ms and max_ms for a range")
        if self.min_ms is not None and self.max_ms is not None and self.max_ms < self.min_ms:
            raise ValueError("latency max_ms must be >= min_ms")

    @property
    def is_range(self) -> bool:
        return self.min_ms is not None

    def delay_ms(self, rng: random.Random) -> float:
        if self.is_range:
            return rng.uniform(float(self.min_ms), float(self.max_ms))
        return float(self.fixed_ms or 0.0)


@dataclass
class FaultConfig:
    """Probabilistic faults. Rates are in [0, 1]; 1.0 = always."""

    error_rate: float = 0.0
    drop_rate: float = 0.0
    error_status: int = 500
    seed: int | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "FaultConfig":
        data = data or {}
        cfg = cls(
            error_rate=float(data.get("error_rate", 0.0)),
            drop_rate=float(data.get("drop_rate", 0.0)),
            error_status=int(data.get("error_status", 500)),
            seed=data.get("seed"),
        )
        cfg.validate()
        return cfg

    def validate(self) -> None:
        for name in ("error_rate", "drop_rate"):
            value = getattr(self, name)
            if not 0.0 <= value <= 1.0:
                raise ValueError(f"fault {name} must be in [0, 1], got {value}")
        if not 100 <= self.error_status <= 599:
            raise ValueError(f"fault error_status must be an HTTP status, got {self.error_status}")


def _opt_float(value: Any) -> float | None:
    return None if value is None else float(value)


class FaultEngine:
    """Per-route RNG + counters. Thread-safe: the server is threaded, and
    concurrent draws must not interleave into non-deterministic order
    within a single request's draw sequence."""

    def __init__(self, latency: LatencyConfig, fault: FaultConfig) -> None:
        self.latency = latency
        self.fault = fault
        seed = fault.seed if fault.seed is not None else latency.seed
        self._rng = random.Random(seed)
        self._lock = threading.Lock()

    def next_delay_ms(self) -> float:
        with self._lock:
            return self.latency.delay_ms(self._rng)

    def should_drop(self) -> bool:
        if self.fault.drop_rate <= 0:
            return False
        with self._lock:
            return self._rng.random() < self.fault.drop_rate

    def should_error(self) -> bool:
        if self.fault.error_rate <= 0:
            return False
        with self._lock:
            return self._rng.random() < self.fault.error_rate

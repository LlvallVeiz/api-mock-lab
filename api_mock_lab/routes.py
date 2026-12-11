"""Route and response definitions for api-mock-lab.

Routes are plain data (loaded from JSON or built in code) so the same
definition drives the HTTP server, the matcher and the verifier.

JSON route shape (see examples/routes.json)::

    {
      "id": "get-user",                  // optional, defaults to "METHOD /path"
      "method": "GET",
      "path": "/users/{id}",             // {name} captures one path segment
      "query": {"verbose": "true"},      // optional subset matcher
      "headers": {"x-tenant": "acme"},   // optional subset matcher (case-insensitive)
      "body": {"subset": {"kind": "a"}}, // optional; see matching.match_body
      "response": {"status": 200, "headers": {...}, "body": {...}},
      "latency": {"fixed_ms": 10},
      "fault": {"error_rate": 0.0, "drop_rate": 0.0, "seed": 42},
      "scenario": {"mode": "repeat_last", "responses": [ {...}, {...} ]}
    }

A route has either ``response`` (single) or ``scenario`` (sequence).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .faults import FaultConfig, LatencyConfig


@dataclass
class ResponseSpec:
    """One concrete response a route can return (before templating)."""

    status: int = 200
    headers: dict[str, str] = field(default_factory=dict)
    body: Any = None          # JSON-serialisable value, templated recursively
    text: str | None = None   # raw text body (takes precedence over body)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "ResponseSpec":
        data = data or {}
        return cls(
            status=int(data.get("status", 200)),
            headers={str(k): str(v) for k, v in (data.get("headers") or {}).items()},
            body=data.get("body"),
            text=data.get("text"),
        )

    def to_dict(self) -> dict[str, Any]:
        return {"status": self.status, "headers": dict(self.headers),
                "body": self.body, "text": self.text}


@dataclass
class Scenario:
    """A sequence of responses for successive calls to one route.

    ``mode="repeat_last"`` (default): after the sequence is exhausted the
    last response repeats forever. ``mode="cycle"``: wraps to the first.
    """

    responses: list[ResponseSpec]
    mode: str = "repeat_last"

    def __post_init__(self) -> None:
        if not self.responses:
            raise ValueError("scenario needs at least one response")
        if self.mode not in ("repeat_last", "cycle"):
            raise ValueError(f"unknown scenario mode: {self.mode!r}")

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Scenario":
        return cls(
            responses=[ResponseSpec.from_dict(r) for r in data.get("responses", [])],
            mode=str(data.get("mode", "repeat_last")),
        )

    def pick(self, call_index: int) -> ResponseSpec:
        """Response for the 0-based ``call_index``-th matched call."""
        if self.mode == "cycle":
            return self.responses[call_index % len(self.responses)]
        return self.responses[min(call_index, len(self.responses) - 1)]


@dataclass
class Route:
    """A single mock route: matchers + response/scenario + faults."""

    method: str
    path: str
    id: str = ""
    query: dict[str, str] = field(default_factory=dict)
    headers: dict[str, str] = field(default_factory=dict)
    body_matcher: Any = None
    response: ResponseSpec = field(default_factory=ResponseSpec)
    scenario: Scenario | None = None
    latency: LatencyConfig = field(default_factory=LatencyConfig)
    fault: FaultConfig = field(default_factory=FaultConfig)

    def __post_init__(self) -> None:
        self.method = self.method.upper()
        if not self.path.startswith("/"):
            self.path = "/" + self.path
        if not self.id:
            self.id = f"{self.method} {self.path}"
        # Header names are matched case-insensitively; normalise once here.
        self.headers = {k.lower(): str(v) for k, v in self.headers.items()}
        self.query = {str(k): str(v) for k, v in self.query.items()}

    # -- path pattern helpers -------------------------------------------------
    @property
    def segments(self) -> list[str]:
        return [s for s in self.path.split("/") if s != ""]

    @property
    def static_segment_count(self) -> int:
        return sum(1 for s in self.segments if not _is_param(s))

    @property
    def param_segment_count(self) -> int:
        return sum(1 for s in self.segments if _is_param(s))

    @property
    def specificity(self) -> tuple[int, int, int]:
        """Precedence score: more static segments wins, then fewer params,
        then more total segments. Higher tuple = more specific."""
        return (self.static_segment_count, -self.param_segment_count, len(self.segments))

    def next_response(self, call_index: int) -> ResponseSpec:
        if self.scenario is not None:
            return self.scenario.pick(call_index)
        return self.response

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Route":
        if "method" not in data or "path" not in data:
            raise ValueError(f"route needs 'method' and 'path': {data!r}")
        scenario = Scenario.from_dict(data["scenario"]) if data.get("scenario") else None
        return cls(
            method=str(data["method"]),
            path=str(data["path"]),
            id=str(data.get("id", "")),
            query=data.get("query") or {},
            headers=data.get("headers") or {},
            body_matcher=data.get("body"),
            response=ResponseSpec.from_dict(data.get("response")),
            scenario=scenario,
            latency=LatencyConfig.from_dict(data.get("latency")),
            fault=FaultConfig.from_dict(data.get("fault")),
        )


def _is_param(segment: str) -> bool:
    return segment.startswith("{") and segment.endswith("}") and len(segment) > 2


def param_name(segment: str) -> str:
    return segment[1:-1]


@dataclass
class RouteSet:
    """An ordered collection of routes (order matters for tie-breaking)."""

    routes: list[Route] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | list[Any]) -> "RouteSet":
        raw = data["routes"] if isinstance(data, dict) else data
        return cls(routes=[Route.from_dict(r) for r in raw])

    @classmethod
    def from_json_file(cls, path: str | Path) -> "RouteSet":
        with open(path, encoding="utf-8") as fh:
            return cls.from_dict(json.load(fh))

    def by_id(self, route_id: str) -> Route | None:
        for route in self.routes:
            if route.id == route_id:
                return route
        return None

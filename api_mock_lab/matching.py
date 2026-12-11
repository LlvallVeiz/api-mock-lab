"""Request matching: path patterns, query/header/body matchers, precedence.

Precedence rules (documented contract):

1. Method must match exactly (case-insensitive input, stored upper-case).
2. Path pattern must match segment-by-segment; ``{name}`` captures exactly
   one non-empty segment.
3. Query, header and body matchers (when present) must all pass.
4. Among all routes that pass, the most *specific* path wins: more static
   (non-parameter) segments first, then fewer parameter segments, then
   more total segments (see ``Route.specificity``).
5. Ties are broken by definition order: the first-defined route wins.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs

from .routes import Route, RouteSet, param_name


@dataclass
class Request:
    """A normalised inbound request, independent of the HTTP layer."""

    method: str
    path: str
    query: dict[str, str] = field(default_factory=dict)      # first value per key
    headers: dict[str, str] = field(default_factory=dict)    # keys lower-cased
    raw_body: str = ""
    json_body: Any = None                                    # parsed, or None

    @classmethod
    def build(cls, method: str, raw_path: str, headers: dict[str, str],
              raw_body: bytes | str = b"") -> "Request":
        if "?" in raw_path:
            path, _, qs = raw_path.partition("?")
        else:
            path, qs = raw_path, ""
        parsed_qs = parse_qs(qs, keep_blank_values=True)
        query = {k: v[0] for k, v in parsed_qs.items()}
        if isinstance(raw_body, bytes):
            text = raw_body.decode("utf-8", errors="replace")
        else:
            text = raw_body
        json_body: Any = None
        if text.strip():
            try:
                json_body = json.loads(text)
            except (ValueError, TypeError):
                json_body = None
        return cls(
            method=method.upper(),
            path=path or "/",
            query=query,
            headers={k.lower(): v for k, v in headers.items()},
            raw_body=text,
            json_body=json_body,
        )


@dataclass
class MatchResult:
    route: Route
    path_params: dict[str, str]


def match_path(route: Route, path: str) -> dict[str, str] | None:
    """Return captured params if ``path`` matches the route pattern."""
    actual = [s for s in path.split("/") if s != ""]
    pattern = route.segments
    if len(actual) != len(pattern):
        return None
    params: dict[str, str] = {}
    for pat, seg in zip(pattern, actual):
        if pat.startswith("{") and pat.endswith("}"):
            if seg == "":
                return None
            params[param_name(pat)] = seg
        elif pat != seg:
            return None
    return params


def match_query(route: Route, request: Request) -> bool:
    """Subset match: every expected key present with the exact value."""
    return all(request.query.get(k) == v for k, v in route.query.items())


def match_headers(route: Route, request: Request) -> bool:
    """Subset match on lower-cased header names, exact values."""
    return all(request.headers.get(k) == v for k, v in route.headers.items())


def subset_match(expected: Any, actual: Any) -> bool:
    """Recursive subset match for JSON values.

    - dict: every expected key exists in actual and matches recursively
      (actual may carry extra keys).
    - list: actual is a list at least as long, and each expected element
      matches the actual element at the same index.
    - scalar: exact equality (with bool/int kept distinct, since
      ``True == 1`` in Python but not in JSON semantics).
    """
    if isinstance(expected, dict):
        if not isinstance(actual, dict):
            return False
        return all(k in actual and subset_match(v, actual[k]) for k, v in expected.items())
    if isinstance(expected, list):
        if not isinstance(actual, list) or len(actual) < len(expected):
            return False
        return all(subset_match(e, a) for e, a in zip(expected, actual))
    if isinstance(expected, bool) or isinstance(actual, bool):
        return type(expected) is type(actual) and expected == actual
    return expected == actual


def match_body(route: Route, request: Request) -> bool:
    """Body matcher forms:

    - ``None``                -> always matches.
    - ``{"subset": {...}}``   -> recursive subset match on the JSON body.
    - ``{"exact": "..."}``    -> raw body string must equal exactly.
    - ``{"json": {...}}``     -> parsed JSON body must equal exactly.
    - any other dict          -> treated as a subset matcher directly.
    """
    matcher = route.body_matcher
    if matcher is None:
        return True
    if isinstance(matcher, dict):
        if "exact" in matcher:
            return request.raw_body == str(matcher["exact"])
        if "json" in matcher:
            return request.json_body == matcher["json"]
        expected = matcher.get("subset", matcher)
        return subset_match(expected, request.json_body)
    return request.raw_body == str(matcher)


def route_matches(route: Route, request: Request) -> dict[str, str] | None:
    """All matchers for one route; returns path params or ``None``."""
    if route.method != request.method:
        return None
    params = match_path(route, request.path)
    if params is None:
        return None
    if not match_query(route, request):
        return None
    if not match_headers(route, request):
        return None
    if not match_body(route, request):
        return None
    return params


def find_match(route_set: RouteSet, request: Request) -> MatchResult | None:
    """Best route for ``request`` per the precedence rules above."""
    best: MatchResult | None = None
    best_score: tuple[int, int, int] | None = None
    for route in route_set.routes:  # definition order = tie-break order
        params = route_matches(route, request)
        if params is None:
            continue
        score = route.specificity
        # Strictly-greater keeps the earlier route on ties.
        if best_score is None or score > best_score:
            best = MatchResult(route=route, path_params=params)
            best_score = score
    return best

"""Verification API: assert how the mock was called (contract testing).

Usable two ways:

1. Programmatically in tests::

       verifier = Verifier(server.journal)
       verifier.assert_called("create-user", times=1,
                              body_subset={"name": "Ada"})
       verifier.assert_not_called("delete-user")

2. From an expectations JSON file (the ``verify`` CLI command)::

       [{"route": "get-user", "times": 2},
        {"route": "create-user", "at_least": 1, "body_subset": {"name": "Ada"}}]

Failures raise ``AssertionError`` with a message naming the route, the
expectation and the actual count, so a failing contract test explains
itself without a debugger.
"""
from __future__ import annotations

from typing import Any

from .journal import Journal, JournalEntry
from .matching import subset_match


class Verifier:
    def __init__(self, journal: Journal | list[JournalEntry]) -> None:
        self._entries = journal.entries if isinstance(journal, Journal) else list(journal)

    # -- counting -------------------------------------------------------------
    def _filtered(self, route_id: str | None = None, method: str | None = None,
                  path: str | None = None, body_subset: Any = None,
                  status: int | None = None) -> list[JournalEntry]:
        out = []
        for entry in self._entries:
            if route_id is not None and entry.matched_route != route_id:
                continue
            if method is not None and entry.method != method.upper():
                continue
            if path is not None and entry.path != path:
                continue
            if status is not None and entry.status != status:
                continue
            if body_subset is not None and not subset_match(body_subset, entry.json_body):
                continue
            out.append(entry)
        return out

    def count(self, route_id: str | None = None, **filters: Any) -> int:
        return len(self._filtered(route_id, **filters))

    # -- assertions ------------------------------------------------------------
    def assert_called(self, route_id: str, times: int | None = None,
                      at_least: int | None = None, at_most: int | None = None,
                      body_subset: Any = None, method: str | None = None,
                      path: str | None = None, status: int | None = None) -> list[JournalEntry]:
        """Assert call counts for a route; returns the matching entries."""
        if times is None and at_least is None and at_most is None:
            at_least = 1
        matched = self._filtered(route_id, method=method, path=path,
                                 body_subset=body_subset, status=status)
        actual = len(matched)
        label = _label(route_id, body_subset, method, path, status)
        if times is not None and actual != times:
            raise AssertionError(
                f"expected route {label} to be called {times} time(s), "
                f"but it was called {actual} time(s)")
        if at_least is not None and actual < at_least:
            raise AssertionError(
                f"expected route {label} to be called at least {at_least} time(s), "
                f"but it was called {actual} time(s)")
        if at_most is not None and actual > at_most:
            raise AssertionError(
                f"expected route {label} to be called at most {at_most} time(s), "
                f"but it was called {actual} time(s)")
        return matched

    def assert_not_called(self, route_id: str, **filters: Any) -> None:
        self.assert_called(route_id, times=0, **filters)

    def assert_total(self, times: int) -> None:
        actual = len(self._entries)
        if actual != times:
            raise AssertionError(
                f"expected {times} total request(s), but journal has {actual}")


def _label(route_id: str, body_subset: Any, method: str | None,
           path: str | None, status: int | None) -> str:
    parts = [repr(route_id)]
    if method:
        parts.append(f"method={method.upper()}")
    if path:
        parts.append(f"path={path!r}")
    if status is not None:
        parts.append(f"status={status}")
    if body_subset is not None:
        parts.append(f"body_subset={body_subset!r}")
    return " ".join(parts)


def verify_expectations(entries: list[JournalEntry],
                        expectations: list[dict[str, Any]]) -> list[str]:
    """Check expectation dicts; returns failure messages (empty = pass)."""
    verifier = Verifier(entries)
    failures: list[str] = []
    for exp in expectations:
        route_id = exp.get("route") or exp.get("route_id")
        if not route_id:
            failures.append(f"expectation missing 'route': {exp!r}")
            continue
        try:
            verifier.assert_called(
                str(route_id),
                times=exp.get("times"),
                at_least=exp.get("at_least"),
                at_most=exp.get("at_most"),
                body_subset=exp.get("body_subset"),
                method=exp.get("method"),
                path=exp.get("path"),
                status=exp.get("status"),
            )
        except AssertionError as exc:
            failures.append(str(exc))
    return failures

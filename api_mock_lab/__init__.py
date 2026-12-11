"""api-mock-lab: a mock API server + contract-testing lab (stdlib only)."""
from .faults import FaultConfig, FaultEngine, LatencyConfig
from .journal import Journal, JournalEntry
from .matching import Request, find_match, subset_match
from .routes import ResponseSpec, Route, RouteSet, Scenario
from .server import MockServer
from .templating import TemplateContext, render_value
from .verify import Verifier, verify_expectations

__all__ = [
    "FaultConfig", "FaultEngine", "LatencyConfig",
    "Journal", "JournalEntry",
    "MockServer",
    "Request", "ResponseSpec", "Route", "RouteSet", "Scenario",
    "TemplateContext", "Verifier",
    "find_match", "render_value", "subset_match", "verify_expectations",
]

__version__ = "1.0.0"

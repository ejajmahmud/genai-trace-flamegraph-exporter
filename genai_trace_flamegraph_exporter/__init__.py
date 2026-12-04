"""GenAI Trace Flamegraph Exporter: dark-mode SVG flamegraphs and critical-path analysis."""
from .core import (
    CriticalPathSegment,
    FlamegraphResult,
    GenAITraceFlamegraphExporter,
    TraceSpan,
)

__version__ = "0.1.0"
__all__ = [
    "CriticalPathSegment",
    "FlamegraphResult",
    "GenAITraceFlamegraphExporter",
    "TraceSpan",
]

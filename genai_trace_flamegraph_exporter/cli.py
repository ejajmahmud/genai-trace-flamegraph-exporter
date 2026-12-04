"""CLI for GenAI Trace Flamegraph Exporter."""
import argparse
import json
from dataclasses import asdict
from typing import List, Optional
from .core import GenAITraceFlamegraphExporter


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Export GenAI agent trace spans to a dark-mode SVG flamegraph")
    parser.add_argument("--input-json", help="Path to JSON array of span objects")
    parser.add_argument("--out-svg", help="Optional output path to write SVG file")
    parser.add_argument("--title", default="GenAI Agent Trace Flamegraph", help="SVG header title")
    args = parser.parse_args(argv)

    if args.input_json:
        with open(args.input_json, "r", encoding="utf-8") as fh:
            spans = json.load(fh)
    else:
        spans = [
            {"span_id": "root", "name": "agent.run", "category": "agent", "start_ms": 0, "end_ms": 900},
            {"span_id": "llm1", "parent_id": "root", "name": "planner.llm", "category": "llm", "start_ms": 15, "end_ms": 315, "tokens": 350},
            {"span_id": "tool1", "parent_id": "root", "name": "sql.query", "category": "tool", "start_ms": 325, "end_ms": 625},
            {"span_id": "rag1", "parent_id": "root", "name": "vector.search", "category": "retrieval", "start_ms": 330, "end_ms": 480},
            {"span_id": "llm2", "parent_id": "root", "name": "answer.llm", "category": "llm", "start_ms": 635, "end_ms": 890, "tokens": 220},
        ]

    exporter = GenAITraceFlamegraphExporter()
    res = exporter.build_flamegraph(spans, title=args.title)

    if args.out_svg:
        with open(args.out_svg, "w", encoding="utf-8") as fh:
            fh.write(res.svg)

    summary = {
        "total_duration_ms": res.total_duration_ms,
        "span_count": res.span_count,
        "max_depth": res.max_depth,
        "orphan_count": res.orphan_count,
        "category_breakdown_ms": res.category_breakdown_ms,
        "critical_path": [asdict(seg) for seg in res.critical_path],
        "svg_bytes": len(res.svg.encode("utf-8")),
    }
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

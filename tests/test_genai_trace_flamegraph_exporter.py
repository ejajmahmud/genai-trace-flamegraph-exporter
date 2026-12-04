import contextlib
import io
import json
import os
import tempfile
import unittest
from genai_trace_flamegraph_exporter import GenAITraceFlamegraphExporter, TraceSpan
from genai_trace_flamegraph_exporter.cli import main


class TestGenAITraceFlamegraphExporter(unittest.TestCase):
    def test_parallel_children_self_time_never_negative(self):
        spans = [
            TraceSpan("root", "agent", "agent", 0.0, 100.0),
            TraceSpan("t1", "tool_a", "tool", 10.0, 80.0, parent_id="root"),
            TraceSpan("t2", "tool_b", "tool", 20.0, 90.0, parent_id="root"),
        ]
        res = GenAITraceFlamegraphExporter().build_flamegraph(spans)
        # Union of [10, 80] and [20, 90] is [10, 90] -> 80ms; root self-time = 20ms
        self.assertAlmostEqual(res.self_time_by_span["root"], 20.0, places=3)
        self.assertAlmostEqual(res.category_breakdown_ms["tool"], 140.0, places=3)
        self.assertEqual([s.span_id for s in res.critical_path], ["root", "t2"])

    def test_xml_escaping_and_svg_structure(self):
        spans = [
            TraceSpan("r", "run <script>&\"test\"", "llm", 0.0, 50.0, status="error"),
        ]
        res = GenAITraceFlamegraphExporter().build_flamegraph(spans, title="Trace <A&B>")
        self.assertIn("<svg", res.svg)
        self.assertIn("</svg>", res.svg)
        self.assertNotIn("<script>", res.svg)
        self.assertIn("&lt;script&gt;", res.svg)
        self.assertIn("#ef4444", res.svg)

    def test_empty_spans_graceful_svg(self):
        res = GenAITraceFlamegraphExporter().build_flamegraph([])
        self.assertEqual(res.span_count, 0)
        self.assertEqual(res.total_duration_ms, 0.0)
        self.assertIn("<svg", res.svg)

    def test_orphan_and_duplicate_validation(self):
        exporter = GenAITraceFlamegraphExporter()
        res = exporter.build_flamegraph([
            {"span_id": "s1", "parent_id": "missing", "name": "orphan", "start_ms": 5, "end_ms": 25},
        ])
        self.assertEqual(res.orphan_count, 1)
        with self.assertRaises(ValueError):
            exporter.build_flamegraph([
                TraceSpan("dup", "a", start_ms=0, end_ms=10),
                TraceSpan("dup", "b", start_ms=10, end_ms=20),
            ])

    def test_cli_generates_svg_file(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            svg_path = os.path.join(tmpdir, "trace.svg")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = main(["--out-svg", svg_path])
            self.assertEqual(rc, 0)
            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["span_count"], 5)
            self.assertTrue(os.path.exists(svg_path))
            with open(svg_path, "r", encoding="utf-8") as fh:
                self.assertIn("<svg", fh.read())

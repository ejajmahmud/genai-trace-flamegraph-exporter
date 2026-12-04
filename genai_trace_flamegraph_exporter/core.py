"""Core SVG flamegraph builder and critical-path latency analyzer for GenAI agent traces."""
from dataclasses import dataclass, field
from html import escape as xml_escape
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple, Union


_CATEGORY_COLORS: Dict[str, str] = {
    "llm": "#0284c7",
    "tool": "#7c3aed",
    "retrieval": "#059669",
    "agent": "#d97706",
    "guardrail": "#e11d48",
    "other": "#475569",
}


@dataclass
class TraceSpan:
    span_id: str
    name: str
    category: str = "other"
    start_ms: float = 0.0
    end_ms: float = 0.0
    parent_id: Optional[str] = None
    tokens: int = 0
    cost_usd: float = 0.0
    status: str = "ok"
    attributes: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.end_ms < self.start_ms:
            raise ValueError(f"Span {self.span_id!r} end_ms ({self.end_ms}) < start_ms ({self.start_ms})")

    @property
    def duration_ms(self) -> float:
        return max(0.0, self.end_ms - self.start_ms)


@dataclass
class CriticalPathSegment:
    span_id: str
    name: str
    category: str
    duration_ms: float
    self_time_ms: float
    pct_of_trace: float


@dataclass
class FlamegraphResult:
    svg: str
    total_duration_ms: float
    span_count: int
    max_depth: int
    critical_path: List[CriticalPathSegment]
    category_breakdown_ms: Dict[str, float]
    self_time_by_span: Dict[str, float]
    orphan_count: int


def _coerce_span(item: Union[TraceSpan, Dict[str, Any]]) -> TraceSpan:
    if isinstance(item, TraceSpan):
        return item
    return TraceSpan(
        span_id=str(item["span_id"]),
        name=str(item.get("name") or item["span_id"]),
        category=str(item.get("category") or "other"),
        start_ms=float(item["start_ms"]),
        end_ms=float(item["end_ms"]),
        parent_id=str(item["parent_id"]) if item.get("parent_id") else None,
        tokens=int(item.get("tokens", 0)),
        cost_usd=float(item.get("cost_usd", 0.0)),
        status=str(item.get("status", "ok")),
        attributes=dict(item.get("attributes") or {}),
    )


def _merged_interval_duration(intervals: List[Tuple[float, float]]) -> float:
    if not intervals:
        return 0.0
    ordered = sorted(intervals)
    cur_s, cur_e = ordered[0]
    total = 0.0
    for s, e in ordered[1:]:
        if s <= cur_e:
            if e > cur_e:
                cur_e = e
        else:
            total += max(0.0, cur_e - cur_s)
            cur_s, cur_e = s, e
    total += max(0.0, cur_e - cur_s)
    return total


class GenAITraceFlamegraphExporter:
    """Converts nested GenAI spans into a self-contained dark-mode SVG flamegraph."""

    def __init__(self, width: int = 960, row_height: int = 28) -> None:
        if width < 320 or row_height < 18:
            raise ValueError("Invalid SVG dimensions")
        self.width = width
        self.row_height = row_height

    def build_flamegraph(
        self,
        spans: Sequence[Union[TraceSpan, Dict[str, Any]]],
        title: str = "GenAI Agent Trace Flamegraph",
    ) -> FlamegraphResult:
        coerced = [_coerce_span(s) for s in spans]
        if not coerced:
            empty_svg = (
                f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {self.width} 120" width="100%">'
                f'<rect width="{self.width}" height="120" rx="10" fill="#0f172a"/>'
                f'<text x="24" y="65" fill="#94a3b8" font-size="14" font-family="sans-serif">'
                f'{xml_escape(title)}: no spans</text></svg>'
            )
            return FlamegraphResult(
                svg=empty_svg,
                total_duration_ms=0.0,
                span_count=0,
                max_depth=0,
                critical_path=[],
                category_breakdown_ms={},
                self_time_by_span={},
                orphan_count=0,
            )

        by_id: Dict[str, TraceSpan] = {}
        for s in coerced:
            if s.span_id in by_id:
                raise ValueError(f"Duplicate span_id: {s.span_id!r}")
            by_id[s.span_id] = s

        children: Dict[str, List[TraceSpan]] = {sid: [] for sid in by_id}
        roots: List[TraceSpan] = []
        orphan_count = 0

        for s in coerced:
            if s.parent_id is None:
                roots.append(s)
            elif s.parent_id not in by_id or s.parent_id == s.span_id:
                orphan_count += 1
                roots.append(s)
            else:
                children[s.parent_id].append(s)

        for child_list in children.values():
            child_list.sort(key=lambda sp: (sp.start_ms, -sp.duration_ms))
        roots.sort(key=lambda sp: (sp.start_ms, -sp.duration_ms))

        # Assign depths safely (preventing cycles if malformed)
        depths: Dict[str, int] = {}
        ordered_nodes: List[TraceSpan] = []
        visited: Set[str] = set()

        def _visit(node: TraceSpan, depth: int) -> None:
            if node.span_id in visited:
                return
            visited.add(node.span_id)
            depths[node.span_id] = depth
            ordered_nodes.append(node)
            for ch in children[node.span_id]:
                _visit(ch, depth + 1)

        for r in roots:
            _visit(r, 0)
        for s in coerced:
            if s.span_id not in visited:
                orphan_count += 1
                _visit(s, 0)

        max_depth = max(depths.values()) if depths else 0
        min_start = min(s.start_ms for s in coerced)
        max_end = max(s.end_ms for s in coerced)
        total_duration = max(0.0, max_end - min_start)

        # Compute exact self-time per span (subtract merged child intervals clamped to parent)
        self_time_by_span: Dict[str, float] = {}
        category_breakdown: Dict[str, float] = {}
        for s in coerced:
            child_ivs: List[Tuple[float, float]] = []
            for ch in children[s.span_id]:
                cs = max(s.start_ms, ch.start_ms)
                ce = min(s.end_ms, ch.end_ms)
                if ce > cs:
                    child_ivs.append((cs, ce))
            child_union = _merged_interval_duration(child_ivs)
            self_t = round(max(0.0, s.duration_ms - child_union), 4)
            self_time_by_span[s.span_id] = self_t
            cat = s.category.lower()
            category_breakdown[cat] = round(category_breakdown.get(cat, 0.0) + self_t, 4)

        # Critical path: walk from root with latest subtree end_ms down to leaf driving end_ms
        subtree_max_end: Dict[str, float] = {}

        def _compute_subtree_end(sid: str, seen_path: Set[str]) -> float:
            if sid in subtree_max_end:
                return subtree_max_end[sid]
            sp = by_id[sid]
            best = sp.end_ms
            next_seen = seen_path | {sid}
            for ch in children[sid]:
                if ch.span_id not in next_seen:
                    best = max(best, _compute_subtree_end(ch.span_id, next_seen))
            subtree_max_end[sid] = best
            return best

        for r in roots:
            _compute_subtree_end(r.span_id, set())

        critical_ids: Set[str] = set()
        critical_path: List[CriticalPathSegment] = []
        if roots:
            cur_node: Optional[TraceSpan] = max(roots, key=lambda r: (subtree_max_end.get(r.span_id, r.end_ms), r.duration_ms))
            walk_seen: Set[str] = set()
            while cur_node is not None and cur_node.span_id not in walk_seen:
                walk_seen.add(cur_node.span_id)
                critical_ids.add(cur_node.span_id)
                pct = round((cur_node.duration_ms / total_duration) * 100.0, 2) if total_duration > 0 else 0.0
                critical_path.append(
                    CriticalPathSegment(
                        span_id=cur_node.span_id,
                        name=cur_node.name,
                        category=cur_node.category,
                        duration_ms=round(cur_node.duration_ms, 4),
                        self_time_ms=self_time_by_span[cur_node.span_id],
                        pct_of_trace=pct,
                    )
                )
                kids = [c for c in children[cur_node.span_id] if c.span_id not in walk_seen]
                if not kids:
                    break
                cur_node = max(kids, key=lambda c: (subtree_max_end.get(c.span_id, c.end_ms), c.duration_ms))

        svg = self._render_svg(
            title=title,
            nodes=ordered_nodes,
            depths=depths,
            max_depth=max_depth,
            min_start=min_start,
            total_duration=total_duration,
            critical_ids=critical_ids,
            self_time_by_span=self_time_by_span,
        )

        return FlamegraphResult(
            svg=svg,
            total_duration_ms=round(total_duration, 4),
            span_count=len(coerced),
            max_depth=max_depth,
            critical_path=critical_path,
            category_breakdown_ms=category_breakdown,
            self_time_by_span=self_time_by_span,
            orphan_count=orphan_count,
        )

    def _render_svg(
        self,
        title: str,
        nodes: List[TraceSpan],
        depths: Dict[str, int],
        max_depth: int,
        min_start: float,
        total_duration: float,
        critical_ids: Set[str],
        self_time_by_span: Dict[str, float],
    ) -> str:
        pad_x = 24
        header_h = 68
        footer_h = 44
        plot_w = self.width - 2 * pad_x
        rows_h = (max_depth + 1) * (self.row_height + 4)
        total_h = header_h + rows_h + footer_h
        scale = plot_w / total_duration if total_duration > 0 else 1.0

        bars: List[str] = []
        for sp in nodes:
            depth = depths[sp.span_id]
            x = pad_x + (sp.start_ms - min_start) * scale
            w = max(3.0, sp.duration_ms * scale)
            y = header_h + depth * (self.row_height + 4)
            color = _CATEGORY_COLORS.get(sp.category.lower(), _CATEGORY_COLORS["other"])
            is_err = sp.status.lower() in ("error", "failed")
            is_crit = sp.span_id in critical_ids
            stroke = "#ef4444" if is_err else ("#facc15" if is_crit else "#0f172a")
            stroke_w = "2" if (is_err or is_crit) else "1"
            label_text = f"{sp.name} ({sp.duration_ms:.1f}ms)"
            max_chars = max(0, int((w - 10) / 6.5))
            clipped = label_text if len(label_text) <= max_chars else (label_text[: max(0, max_chars - 1)] + "…" if max_chars >= 2 else "")
            tooltip = (
                f"{sp.name} [{sp.category}] | total={sp.duration_ms:.2f}ms | "
                f"self={self_time_by_span[sp.span_id]:.2f}ms | tokens={sp.tokens} | status={sp.status}"
            )
            text_el = (
                f'<text x="{x + 6:.1f}" y="{y + self.row_height / 2 + 4:.1f}" '
                f'fill="#f8fafc" font-size="11" font-family="monospace">{xml_escape(clipped)}</text>'
                if clipped
                else ""
            )
            bars.append(
                f'<g><title>{xml_escape(tooltip)}</title>'
                f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{self.row_height}" rx="4" '
                f'fill="{color}" fill-opacity="0.9" stroke="{stroke}" stroke-width="{stroke_w}"/>'
                f'{text_el}</g>'
            )

        legend_items = []
        lx = pad_x
        ly = total_h - 18
        for cat, col in _CATEGORY_COLORS.items():
            legend_items.append(
                f'<rect x="{lx}" y="{ly - 10}" width="10" height="10" rx="2" fill="{col}"/>'
                f'<text x="{lx + 14}" y="{ly - 1}" fill="#94a3b8" font-size="11" font-family="sans-serif">{xml_escape(cat)}</text>'
            )
            lx += 82

        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {self.width} {total_h}" width="100%" height="{total_h}">'
            f'<rect width="{self.width}" height="{total_h}" rx="12" fill="#0f172a" stroke="#1e293b"/>'
            f'<text x="{pad_x}" y="30" fill="#f8fafc" font-size="16" font-weight="700" font-family="sans-serif">{xml_escape(title)}</text>'
            f'<text x="{pad_x}" y="48" fill="#94a3b8" font-size="12" font-family="sans-serif">'
            f'Total: {total_duration:.2f} ms | Spans: {len(nodes)} | Critical path outlined in gold</text>'
            f'{"".join(bars)}'
            f'{"".join(legend_items)}'
            f'</svg>'
        )

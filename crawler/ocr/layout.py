"""Layout analysis: words → role-tagged line blocks + column detection.

Implements requirement 2 (header / footer / body / multi-column / page number) and
the structural half of requirement 7. Whether a header/footer *repeats* across
pages is decided by the orchestrator, which sees all pages; this analyser tags
zone-based candidates and detects columns on a single page.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .interfaces import LayoutAnalyzer, LayoutResult, PageContext
from .models import BoundingBox, BlockRole, OcrWord, TextBlock

_PAGE_NUMBER_RE = re.compile(r"^\s*(?:page\s*)?\d+\s*(?:(?:of|/)\s*\d+)?\s*$", re.IGNORECASE)


@dataclass
class DefaultLayoutAnalyzer(LayoutAnalyzer):
    """Heuristic, dependency-free layout analyser.

    Parameters are constructor fields so callers can tune banding/column gutters.
    """

    header_fraction: float = 0.12     # top band considered header territory
    footer_fraction: float = 0.12     # bottom band considered footer territory
    line_overlap: float = 0.6         # vertical tolerance for same-line grouping
    gutter_fraction: float = 0.035    # min internal empty strip width ⇒ column gutter
    full_width_fraction: float = 0.66  # blocks ≥ this of page width span columns
    max_columns: int = 4

    def analyze(self, context: PageContext) -> LayoutResult:
        lines = self._group_lines(context.words)
        blocks: list[TextBlock] = []
        for line in lines:
            for segment in self._split_by_gap(line, context.width):
                blocks.append(self._block_from_line(segment, context.page_number))

        # Roles first (purely position-based) so column detection can ignore
        # header/footer lines — a wide footer must not bridge the column gutter.
        self._assign_roles(blocks, context)
        columns = self._detect_columns(blocks, context.width)
        self._assign_columns(blocks, columns)

        return LayoutResult(blocks=blocks, columns=columns)

    # -- line grouping ------------------------------------------------------- #

    def _group_lines(self, words: list[OcrWord]) -> list[list[OcrWord]]:
        if not words:
            return []
        ordered = sorted(words, key=lambda w: (w.bbox.y0, w.bbox.x0))
        lines: list[list[OcrWord]] = []
        current = [ordered[0]]
        cy = ordered[0].bbox.cy
        height = max(ordered[0].bbox.height, 1.0)
        for w in ordered[1:]:
            if abs(w.bbox.cy - cy) <= self.line_overlap * max(height, w.bbox.height, 1.0):
                current.append(w)
                cy = sum(x.bbox.cy for x in current) / len(current)
                height = max(height, w.bbox.height)
            else:
                lines.append(current)
                current = [w]
                cy = w.bbox.cy
                height = max(w.bbox.height, 1.0)
        lines.append(current)
        return lines

    def _block_from_line(self, line: list[OcrWord], page_number: int) -> TextBlock:
        ws = sorted(line, key=lambda w: w.bbox.x0)
        bbox = ws[0].bbox
        for w in ws[1:]:
            bbox = bbox.union(w.bbox)
        text = " ".join(w.text for w in ws)
        conf = sum(w.confidence for w in ws) / len(ws)
        engine = ws[0].engine
        return TextBlock(
            text=text,
            confidence=conf,
            bbox=bbox,
            page_number=page_number,
            ocr_engine=engine,
            role=BlockRole.BODY,
            words=ws,
        )

    def _split_by_gap(self, words: list[OcrWord], width: float) -> list[list[OcrWord]]:
        """Split a same-baseline word run at wide horizontal gaps.

        A gap wider than a column gutter (or a generous multiple of text height)
        marks a column boundary or a key/value split, so the words on either side
        become independent blocks. This lets column detection separate columns even
        when their lines share baselines, and keeps "Label …… value" pairs apart.
        """
        if not words:
            return []
        ordered = sorted(words, key=lambda w: w.bbox.x0)
        heights = sorted(w.bbox.height for w in ordered)
        median_h = heights[len(heights) // 2] or 1.0
        threshold = max(self.gutter_fraction * (width or 1.0), 3.0 * median_h)
        segments: list[list[OcrWord]] = [[ordered[0]]]
        for prev, cur in zip(ordered, ordered[1:]):
            if (cur.bbox.x0 - prev.bbox.x1) > threshold:
                segments.append([cur])
            else:
                segments[-1].append(cur)
        return segments

    # -- columns ------------------------------------------------------------- #

    def _detect_columns(self, blocks: list[TextBlock], width: float) -> list[BoundingBox]:
        full = [BoundingBox(0.0, 0.0, width, self._max_y(blocks))]
        if len(blocks) < 4 or width <= 0:
            return full

        # Only true body lines define columns. Full-width blocks (section
        # headings spanning the page) and header/footer lines must NOT vote in
        # the gutter histogram — otherwise one such line fills the gutter bins and
        # the layout collapses to one column, scrambling the reading order of a
        # true multi-column page (audit H1).
        narrow = [
            b for b in blocks
            if b.role == BlockRole.BODY and b.bbox.width < self.full_width_fraction * width
        ]
        if len(narrow) < 4:
            return full

        nbins = 80
        binw = width / nbins
        counts = [0] * nbins
        for b in narrow:
            i0 = max(0, int(b.bbox.x0 // binw))
            i1 = min(nbins - 1, int(b.bbox.x1 // binw))
            for i in range(i0, i1 + 1):
                counts[i] += 1
        peak = max(counts) or 1
        is_gutter = [c <= 0.12 * peak for c in counts]

        min_gutter_bins = max(1, int((self.gutter_fraction * width) // binw))
        # Column segments = maximal runs of non-gutter bins, split by wide internal gutters.
        segments: list[tuple[int, int]] = []
        i = 0
        # skip leading margin
        while i < nbins and is_gutter[i]:
            i += 1
        seg_start = i
        run = 0
        while i < nbins:
            if is_gutter[i]:
                run += 1
            else:
                if run >= min_gutter_bins and seg_start < i - run:
                    segments.append((seg_start, i - run))
                    seg_start = i
                run = 0
            i += 1
        if seg_start < nbins:
            # trim trailing gutter
            end = nbins
            while end > seg_start and is_gutter[end - 1]:
                end -= 1
            if end > seg_start:
                segments.append((seg_start, end))

        if len(segments) <= 1 or len(segments) > self.max_columns:
            return full

        columns: list[BoundingBox] = []
        for s, e in segments:
            x0 = s * binw
            x1 = e * binw
            members = [b for b in blocks if x0 - 1 <= b.bbox.cx <= x1 + 1]
            if members:
                box = members[0].bbox
                for m in members[1:]:
                    box = box.union(m.bbox)
                columns.append(BoundingBox(x0, box.y0, x1, box.y1))
        return columns or full

    def _assign_columns(self, blocks: list[TextBlock], columns: list[BoundingBox]) -> None:
        if len(columns) <= 1:
            for b in blocks:
                b.column = 0
            return
        ordered = sorted(range(len(columns)), key=lambda i: columns[i].x0)
        rank = {col_idx: pos for pos, col_idx in enumerate(ordered)}
        for b in blocks:
            best, best_dist = 0, float("inf")
            for i, col in enumerate(columns):
                if col.x0 - 1 <= b.bbox.cx <= col.x1 + 1:
                    best = i
                    break
                dist = min(abs(b.bbox.cx - col.x0), abs(b.bbox.cx - col.x1))
                if dist < best_dist:
                    best, best_dist = i, dist
            b.column = rank[best]

    # -- roles --------------------------------------------------------------- #

    def _assign_roles(self, blocks: list[TextBlock], context: PageContext) -> None:
        h = context.height or 1.0
        header_y = self.header_fraction * h
        footer_y = (1.0 - self.footer_fraction) * h
        for b in blocks:
            if b.bbox.y1 <= header_y:
                b.role = BlockRole.HEADER
            elif b.bbox.y0 >= footer_y:
                b.role = BlockRole.FOOTER
            else:
                b.role = BlockRole.BODY
            if b.role in (BlockRole.HEADER, BlockRole.FOOTER) and _PAGE_NUMBER_RE.match(b.text):
                b.role = BlockRole.PAGE_NUMBER

    @staticmethod
    def _max_y(blocks: list[TextBlock]) -> float:
        return max((b.bbox.y1 for b in blocks), default=0.0)

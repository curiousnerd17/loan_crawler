"""Table extraction (requirement 6).

``VectorGridTableExtractor`` reconstructs tables from the page's *vector* ruling
lines (PyMuPDF ``get_drawings``) — the common case for digitally-produced loan
schedules (Schedule of Charges, repayment schedules, KFS fee tables). It groups
connected ruling lines into grids, derives row/column separators, and assigns words
to cells. Tables are returned **structured** (rows/cells), never flattened to text.

Limitations (documented): borderless tables with no ruling lines are not detected
here — that needs alignment-clustering or a vision model, which can be added as
another :class:`TableExtractor` implementation without touching the orchestrator.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .interfaces import PageContext, TableExtractor
from .models import BoundingBox, OcrWord, Table, TableCell

try:
    import cv2
    import numpy as np
except Exception:  # pragma: no cover
    cv2 = None  # type: ignore[assignment]
    np = None  # type: ignore[assignment]

_TOL = 3.0  # points: tolerance for "same coordinate" line clustering


def cluster_coords(values: list[float]) -> list[float]:
    """Merge near-equal separator coordinates into representative positions."""
    if not values:
        return []
    ordered = sorted(values)
    clusters = [[ordered[0]]]
    for v in ordered[1:]:
        if v - clusters[-1][-1] <= _TOL:
            clusters[-1].append(v)
        else:
            clusters.append([v])
    return [sum(c) / len(c) for c in clusters]


def build_table_from_separators(
    xs: list[float],
    ys: list[float],
    words: list[OcrWord],
    page_number: int,
    detector: str,
    min_cells: int = 2,
):
    """Build a :class:`Table` from row/column separators (in PDF points).

    Shared by the vector (digital) and OpenCV (scanned) extractors so both
    produce identical, structured output (requirement 6).
    """
    n_rows, n_cols = len(ys) - 1, len(xs) - 1
    if n_rows < 1 or n_cols < 1 or n_rows * n_cols < min_cells:
        return None

    cells: list[TableCell] = []
    confs: list[float] = []
    for r in range(n_rows):
        for c in range(n_cols):
            cx0, cx1 = xs[c], xs[c + 1]
            cy0, cy1 = ys[r], ys[r + 1]
            inside = [
                w for w in words
                if cx0 - _TOL <= w.bbox.cx <= cx1 + _TOL and cy0 - _TOL <= w.bbox.cy <= cy1 + _TOL
            ]
            inside.sort(key=lambda w: (round(w.bbox.y0, 1), w.bbox.x0))
            text = " ".join(w.text for w in inside)
            if inside:
                confs.extend(w.confidence for w in inside)
            cells.append(TableCell(text=text, row=r, col=c, bbox=BoundingBox(cx0, cy0, cx1, cy1)))

    return Table(
        bbox=BoundingBox(xs[0], ys[0], xs[-1], ys[-1]),
        page_number=page_number,
        n_rows=n_rows,
        n_cols=n_cols,
        cells=cells,
        confidence=(sum(confs) / len(confs)) if confs else 1.0,
        detector=detector,
    )


@dataclass
class _Line:
    kind: str          # "h" or "v"
    coord: float       # y for horizontal, x for vertical
    lo: float
    hi: float
    bbox: tuple[float, float, float, float] = field(default=(0, 0, 0, 0))


def _bboxes_overlap(a, b, pad: float = _TOL) -> bool:
    return not (a[2] + pad < b[0] or b[2] + pad < a[0] or a[3] + pad < b[1] or b[3] + pad < a[1])


class _UnionFind:
    def __init__(self, n: int):
        self.p = list(range(n))

    def find(self, x: int) -> int:
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a: int, b: int) -> None:
        self.p[self.find(a)] = self.find(b)


@dataclass
class VectorGridTableExtractor(TableExtractor):
    min_cells: int = 2            # ≥2 cells before we call it a table
    max_tables_per_page: int = 12

    def extract(self, context: PageContext) -> list[Table]:
        lines = self._collect_lines(context.drawings)
        if len([l for l in lines if l.kind == "h"]) < 2 or len([l for l in lines if l.kind == "v"]) < 2:
            return []

        tables: list[Table] = []
        for component in self._cluster(lines):
            table = self._build_table(component, context)
            if table is not None:
                tables.append(table)
            if len(tables) >= self.max_tables_per_page:
                break
        return tables

    # -- line collection ----------------------------------------------------- #

    def _collect_lines(self, drawings: list[dict]) -> list[_Line]:
        lines: list[_Line] = []
        for path in drawings or []:
            for item in path.get("items", []):
                if not item:
                    continue
                op = item[0]
                if op == "l" and len(item) >= 3:
                    self._add_segment(lines, item[1], item[2])
                elif op == "re" and len(item) >= 2:
                    r = item[1]
                    x0, y0, x1, y1 = r.x0, r.y0, r.x1, r.y1
                    self._add_segment(lines, _P(x0, y0), _P(x1, y0))
                    self._add_segment(lines, _P(x0, y1), _P(x1, y1))
                    self._add_segment(lines, _P(x0, y0), _P(x0, y1))
                    self._add_segment(lines, _P(x1, y0), _P(x1, y1))
        return lines

    @staticmethod
    def _add_segment(out: list[_Line], p1, p2) -> None:
        x1, y1, x2, y2 = p1.x, p1.y, p2.x, p2.y
        if abs(y1 - y2) <= _TOL and abs(x1 - x2) > _TOL:          # horizontal
            y = (y1 + y2) / 2
            lo, hi = sorted((x1, x2))
            out.append(_Line("h", y, lo, hi, (lo, y - _TOL, hi, y + _TOL)))
        elif abs(x1 - x2) <= _TOL and abs(y1 - y2) > _TOL:        # vertical
            x = (x1 + x2) / 2
            lo, hi = sorted((y1, y2))
            out.append(_Line("v", x, lo, hi, (x - _TOL, lo, x + _TOL, hi)))

    # -- clustering ---------------------------------------------------------- #

    def _cluster(self, lines: list[_Line]) -> list[list[_Line]]:
        uf = _UnionFind(len(lines))
        for i in range(len(lines)):
            for j in range(i + 1, len(lines)):
                if _bboxes_overlap(lines[i].bbox, lines[j].bbox):
                    uf.union(i, j)
        groups: dict[int, list[_Line]] = {}
        for idx, line in enumerate(lines):
            groups.setdefault(uf.find(idx), []).append(line)
        return list(groups.values())

    # -- grid build ---------------------------------------------------------- #

    def _build_table(self, lines: list[_Line], context: PageContext):
        ys = cluster_coords([l.coord for l in lines if l.kind == "h"])
        xs = cluster_coords([l.coord for l in lines if l.kind == "v"])
        return build_table_from_separators(
            xs, ys, context.words, context.page_number, "vector_grid", self.min_cells
        )


@dataclass
class OpenCvLineTableExtractor(TableExtractor):
    """Detect ruled tables on a **rendered raster** (scanned pages) via OpenCV (M1).

    Scanned PDFs have no vector ruling lines, so the vector extractor finds nothing.
    Here we isolate long horizontal/vertical strokes with morphology, derive row/
    column separators (converted from pixels to points), and assign the page's OCR
    words to cells using the shared grid builder — producing the same structured
    :class:`Table` shape. Borderless scanned tables remain out of scope (documented).
    """

    min_line_frac: float = 0.30   # a ruling line must span ≥ this of the page dim
    min_cells: int = 2

    def extract(self, context: PageContext) -> list[Table]:
        if cv2 is None or np is None or context.raster is None:
            return []
        img = context.raster
        height, width = img.shape[:2]
        scale = context.raster_scale or 1.0

        binary = cv2.threshold(img, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)[1]
        h_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (max(10, width // 30), 1))
        v_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(10, height // 30)))
        horizontal = cv2.morphologyEx(binary, cv2.MORPH_OPEN, h_kernel)
        vertical = cv2.morphologyEx(binary, cv2.MORPH_OPEN, v_kernel)

        ys = cluster_coords([y / scale for y in self._positions(horizontal, True, width, height)])
        xs = cluster_coords([x / scale for x in self._positions(vertical, False, width, height)])
        if len(xs) < 2 or len(ys) < 2:
            return []
        table = build_table_from_separators(
            xs, ys, context.words, context.page_number, "opencv_lines", self.min_cells
        )
        return [table] if table is not None else []

    def _positions(self, mask, horizontal: bool, width: int, height: int) -> list[float]:
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        out: list[float] = []
        for cnt in contours:
            x, y, w, h = cv2.boundingRect(cnt)
            if horizontal and w >= self.min_line_frac * width:
                out.append(y + h / 2.0)
            elif (not horizontal) and h >= self.min_line_frac * height:
                out.append(x + w / 2.0)
        return out


@dataclass
class CompositeTableExtractor(TableExtractor):
    """Try a sequence of extractors, returning the first non-empty result.

    The default order is vector-grid (digital) then OpenCV-lines (scanned); each is
    a no-op when its prerequisites (drawings / raster) are absent, so the right one
    fires per page kind without double work.
    """

    extractors: list

    def extract(self, context: PageContext) -> list[Table]:
        for extractor in self.extractors:
            try:
                tables = extractor.extract(context)
            except Exception:
                tables = []
            if tables:
                return tables
        return []


def default_table_extractor() -> "CompositeTableExtractor":
    return CompositeTableExtractor([VectorGridTableExtractor(), OpenCvLineTableExtractor()])


class _P:
    """Tiny point shim so rectangle edges share the segment code path."""

    __slots__ = ("x", "y")

    def __init__(self, x: float, y: float):
        self.x = x
        self.y = y

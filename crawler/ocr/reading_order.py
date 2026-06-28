"""Reading-order reconstruction (requirement 4).

Produces a deterministic human reading order — never raw OCR order. The rules:

* The page is split into three vertical *bands* (header / body / footer) by
  position, so a header that spans columns is read before the columns.
* Within the body band, blocks are ordered **column by column** (left → right) and
  **top → bottom** inside each column — the correct order for multi-column loan
  documents.
* Narrow blocks pinned to the outer margins are tagged ``SIDE_NOTE`` and read with
  their column, after the main text at the same height.
* Tables participate via placeholder blocks (role ``TABLE``) that the orchestrator
  injects at the table's position, so a table is read where it physically sits.
"""

from __future__ import annotations

from dataclasses import dataclass

from .models import BlockRole, TextBlock


@dataclass
class ReadingOrderResolver:
    side_note_max_width: float = 0.18   # fraction of page width
    side_margin: float = 0.15           # outer margin fraction for side notes
    full_width_fraction: float = 0.66   # body block ≥ this of width ⇒ spans columns

    def resolve(
        self,
        blocks: list[TextBlock],
        *,
        page_width: float,
        page_height: float,
        columns: "list | tuple" = (),
    ) -> list[TextBlock]:
        """Order blocks into human reading order.

        For multi-column pages, full-width body blocks (section headings, tables)
        act as horizontal *spanners* that divide the page into stacked bands; each
        band is read column-by-column, and the spanner is read between the band
        above it and the band below — never interleaving the columns (audit H1).
        """
        if not blocks:
            return []
        self._tag_side_notes(blocks, page_width)

        w = page_width or 1.0
        multi_col = len(columns) > 1
        span_w = self.full_width_fraction * w
        _SPAN_COL = 1 << 20  # sort spanners after columned content within a band

        def is_body(b: TextBlock) -> bool:
            return b.role in (BlockRole.BODY, BlockRole.CAPTION, BlockRole.TABLE, BlockRole.SIDE_NOTE)

        def is_spanner(b: TextBlock) -> bool:
            return multi_col and is_body(b) and b.bbox.width >= span_w

        spanner_ys = sorted(b.bbox.y0 for b in blocks if is_spanner(b))

        def region(b: TextBlock) -> int:
            # Role-based only: the layout analyzer already tags header/footer by
            # zone. Re-deriving from position here would mis-bin genuine BODY
            # content near the top/bottom and drop its column ordering (it did,
            # for two-column pages whose first rows sit high on the page).
            if b.role == BlockRole.HEADER:
                return 0
            if b.role in (BlockRole.FOOTER, BlockRole.PAGE_NUMBER):
                return 2
            return 1

        def body_band(b: TextBlock) -> int:
            # How many spanners sit strictly above this block.
            return sum(1 for sy in spanner_ys if sy < b.bbox.y0 - 0.1)

        def key(b: TextBlock):
            reg = region(b)
            if reg != 1:
                return (reg, 0, 0, round(b.bbox.y0, 1), b.bbox.x0)
            col = _SPAN_COL if is_spanner(b) else b.column
            return (reg, body_band(b), col, round(b.bbox.y0, 1), b.bbox.x0)

        ordered = sorted(blocks, key=key)
        for idx, b in enumerate(ordered):
            b.reading_order = idx
        return ordered

    def _tag_side_notes(self, blocks: list[TextBlock], page_width: float) -> None:
        w = page_width or 1.0
        for b in blocks:
            if b.role != BlockRole.BODY:
                continue
            narrow = b.bbox.width <= self.side_note_max_width * w
            in_margin = (b.bbox.cx <= self.side_margin * w) or (b.bbox.cx >= (1 - self.side_margin) * w)
            if narrow and in_margin:
                b.role = BlockRole.SIDE_NOTE

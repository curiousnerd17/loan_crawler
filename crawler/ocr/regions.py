"""Region detectors: embedded images, stamps, signatures (requirements 8, 9, 10).

* ``PyMuPdfImageDetector`` reads embedded-image descriptors from the page (no
  pixels needed) and records metadata. The orchestrator decides whether to OCR an
  image region.
* ``OpenCvStampDetector`` finds round (Hough circles) and rectangular (quad
  contours) stamps on the rendered grayscale raster.
* ``HeuristicSignatureDetector`` finds sparse free-hand ink blobs (signatures) so
  they can be returned as bounding boxes and **excluded** from OCR text.

OpenCV is imported lazily; if it (or the raster) is unavailable the vision
detectors return ``[]`` rather than failing — the document is still produced.
"""

from __future__ import annotations

from dataclasses import dataclass

from .interfaces import ImageDetector, PageContext, SignatureDetector, StampDetector
from .models import BoundingBox, ImageRegion, Signature, Stamp, StampKind

try:
    import cv2
    import numpy as np
except Exception:  # pragma: no cover
    cv2 = None  # type: ignore[assignment]
    np = None  # type: ignore[assignment]


@dataclass
class PyMuPdfImageDetector(ImageDetector):
    """Embedded-image regions + metadata (requirement 10)."""

    def detect(self, context: PageContext) -> list[ImageRegion]:
        regions: list[ImageRegion] = []
        for info in context.image_infos or []:
            bbox = info.get("bbox")
            if not bbox:
                continue
            regions.append(
                ImageRegion(
                    bbox=BoundingBox(bbox[0], bbox[1], bbox[2], bbox[3]),
                    page_number=context.page_number,
                    width=int(info.get("width", 0) or 0),
                    height=int(info.get("height", 0) or 0),
                    colorspace=info.get("cs-name") or info.get("colorspace"),
                )
            )
        return regions


@dataclass
class OpenCvStampDetector(StampDetector):
    """Round + rectangular stamp detection on the grayscale raster (requirement 8)."""

    min_radius_frac: float = 0.02
    max_radius_frac: float = 0.18
    min_rect_area_frac: float = 0.004
    max_rect_area_frac: float = 0.20

    def detect(self, context: PageContext) -> list[Stamp]:
        if cv2 is None or context.raster is None:
            return []
        img = context.raster
        h, w = img.shape[:2]
        stamps: list[Stamp] = []
        stamps.extend(self._round(img, w, h, context))
        stamps.extend(self._rect(img, w, h, context))
        return stamps

    def _round(self, img, w, h, context) -> list[Stamp]:
        blurred = cv2.medianBlur(img, 5)
        min_r = int(self.min_radius_frac * min(w, h))
        max_r = int(self.max_radius_frac * min(w, h))
        circles = cv2.HoughCircles(
            blurred, cv2.HOUGH_GRADIENT, dp=1.2, minDist=max(20, min_r * 2),
            param1=120, param2=45, minRadius=max(8, min_r), maxRadius=max(max_r, min_r + 1),
        )
        out: list[Stamp] = []
        if circles is None:
            return out
        for cx, cy, r in np.round(circles[0]).astype(int):
            box = context.px_to_points(cx - r, cy - r, cx + r, cy + r)
            out.append(Stamp(bbox=box, page_number=context.page_number, kind=StampKind.ROUND, confidence=0.6))
        return out

    def _rect(self, img, w, h, context) -> list[Stamp]:
        page_area = w * h
        _, binary = cv2.threshold(img, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
        contours, _ = cv2.findContours(binary, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        out: list[Stamp] = []
        for cnt in contours:
            peri = cv2.arcLength(cnt, True)
            approx = cv2.approxPolyDP(cnt, 0.02 * peri, True)
            if len(approx) != 4 or not cv2.isContourConvex(approx):
                continue
            x, y, rw, rh = cv2.boundingRect(approx)
            area = rw * rh
            if not (self.min_rect_area_frac * page_area <= area <= self.max_rect_area_frac * page_area):
                continue
            aspect = rw / max(1, rh)
            if not (0.3 <= aspect <= 3.5):
                continue
            box = context.px_to_points(x, y, x + rw, y + rh)
            out.append(Stamp(bbox=box, page_number=context.page_number, kind=StampKind.RECTANGULAR, confidence=0.5))
        return out


@dataclass
class HeuristicSignatureDetector(SignatureDetector):
    """Free-hand signature detection (requirement 9).

    Signatures are sparse, wide, irregular ink strokes. We close strokes into blobs
    and keep blobs that are wide, low-coverage (not solid printed text) and located
    in the lower part of the page. Detected regions are returned as boxes only and
    must NOT be OCR'd as document text.
    """

    min_width_frac: float = 0.08
    max_width_frac: float = 0.6
    min_height_frac: float = 0.015
    max_height_frac: float = 0.16
    min_density: float = 0.02
    max_density: float = 0.35
    lower_page_only: float = 0.45     # only consider blobs whose center y > this frac
    continuity_frac: float = 0.30     # widest single stroke must span ≥ this of width

    def detect(self, context: PageContext) -> list[Signature]:
        if cv2 is None or context.raster is None:
            return []
        img = context.raster
        h, w = img.shape[:2]
        _, binary = cv2.threshold(img, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
        # Merge nearby strokes into blobs.
        kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (15, 7))
        closed = cv2.morphologyEx(binary, cv2.MORPH_CLOSE, kernel)
        contours, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

        out: list[Signature] = []
        for cnt in contours:
            x, y, bw, bh = cv2.boundingRect(cnt)
            if not (self.min_width_frac * w <= bw <= self.max_width_frac * w):
                continue
            if not (self.min_height_frac * h <= bh <= self.max_height_frac * h):
                continue
            if (y + bh / 2) < self.lower_page_only * h:
                continue
            roi = binary[y:y + bh, x:x + bw]
            density = float((roi > 0).sum()) / max(1, bw * bh)
            if not (self.min_density <= density <= self.max_density):
                continue
            # Stroke-continuity test: a signature is one continuous stroke that
            # spans much of the region width, whereas printed text is many small
            # disconnected character components. This rejects text false-positives.
            num, _labels, stats, _c = cv2.connectedComponentsWithStats((roi > 0).astype("uint8"), connectivity=8)
            widest = max((int(stats[i, cv2.CC_STAT_WIDTH]) for i in range(1, num)), default=0)
            if widest < self.continuity_frac * bw:
                continue
            box = context.px_to_points(x, y, x + bw, y + bh)
            confidence = max(0.3, min(0.9, 1.0 - abs(density - 0.15) * 2))
            out.append(Signature(bbox=box, page_number=context.page_number, confidence=confidence))
        return out

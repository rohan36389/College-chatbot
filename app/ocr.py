"""Text recognition for scanned PDFs. Runs offline on the CPU; ruled tables keep their column headings."""
import re
import threading

import cv2
import numpy as np
import pypdfium2 as pdfium

_engine, _lock = None, threading.Lock()


def _read(img):
    """[(x0, y0, x1, y1, text, score, upright)] for one page image."""
    global _engine
    with _lock:
        if _engine is None:
            from rapidocr import RapidOCR
            # Half the usual threads, so chats stay responsive while documents are read.
            _engine = RapidOCR(params={"Global.log_level": "warning", "EngineConfig.onnxruntime.intra_op_num_threads": 4})
        r = _engine(img)
    out = []
    for box, text, score in zip(r.boxes if r.boxes is not None else (), r.txts or (), r.scores or ()):
        (x0, y0), (x1, y1) = np.min(box, axis=0), np.max(box, axis=0)
        if score >= 0.6 and text.strip():
            out.append((float(x0), float(y0), float(x1), float(y1), text.strip(), float(score), (x1 - x0) >= (y1 - y0) or len(text) < 4))
    return out


def _cluster(values, gap):
    groups = []
    for v in sorted(values):
        if groups and v - groups[-1][-1] <= gap:
            groups[-1].append(v)
        else:
            groups.append([v])
    return [sum(g) / len(g) for g in groups]


def _lines(items):
    """Join boxes that sit on the same visual line, left to right."""
    rows = []
    for it in sorted(items, key=lambda i: (i[1] + i[3]) / 2):
        mid = (it[1] + it[3]) / 2
        if rows and abs(mid - rows[-1][0]) < (it[3] - it[1]) * 0.5:
            rows[-1][1].append(it)
        else:
            rows.append((mid, [it]))
    return [(mid, " ".join(i[4] for i in sorted(r))) for mid, r in rows]


def _tables(img):
    """Find ruled tables; each is a list of cell rectangles."""
    h, w = img.shape[:2]
    ink = cv2.adaptiveThreshold(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 25, 12)
    # Thicken first: a slightly tilted scan breaks long lines into short steps.
    across = cv2.morphologyEx(cv2.dilate(ink, np.ones((3, 1), np.uint8)), cv2.MORPH_OPEN, np.ones((1, 30), np.uint8))
    down = cv2.morphologyEx(cv2.dilate(ink, np.ones((1, 3), np.uint8)), cv2.MORPH_OPEN, np.ones((30, 1), np.uint8))
    grid = cv2.dilate(cv2.max(cv2.dilate(across, np.ones((1, 15), np.uint8)), cv2.dilate(down, np.ones((15, 1), np.uint8))),
                      np.ones((5, 5), np.uint8))
    n, _, boxes, _ = cv2.connectedComponentsWithStats(grid)
    outer = [b for b in boxes[1:n] if b[2] > w * 0.25 and b[3] > 60]
    tables = []
    for x, y, tw, th, _ in outer:
        cells = _cells(grid, x, y, tw, th)
        if len(cells) < 4:
            continue
        first = min(c[0] for c in cells)
        if first - x > 60:
            # The row lines reach further left than any cell: the left border is too faint to see. Close it to get that column.
            closed = grid.copy()
            cv2.line(closed, (x, y), (x, y + th - 1), 255, 3)
            column = [c for c in _cells(closed, x, y, tw, th) if c[2] <= first + 10 and c[2] - c[0] > 0.8 * (first - x)]
            if len(column) >= 3:
                cells += column
        tables.append(cells)
    return tables


def _cells(grid, x, y, tw, th):
    """The empty rectangles between the lines of one table."""
    h, w = grid.shape
    n, _, spaces, _ = cv2.connectedComponentsWithStats(255 - grid, connectivity=4)
    return [(a, b, a + cw, b + ch) for a, b, cw, ch, area in spaces[1:n]
            if a > x and b > y and a + cw < x + tw and b + ch < y + th and cw > 15 and ch > 12 and cw * ch < 0.25 * w * h and area > 0.6 * cw * ch]


def _table_rows(cells, items):
    """One line per table row: "row label | heading: value | heading: value"."""
    text = {}
    for c in cells:
        inside = [i for i in items if c[0] <= (i[0] + i[2]) / 2 <= c[2] and c[1] <= (i[1] + i[3]) / 2 <= c[3]]
        text[c] = " ".join(t for _, t in _lines(inside))
    edges = _cluster([c[1] for c in cells] + [c[3] for c in cells], 14)
    bands = []
    for top, bottom in zip(edges, edges[1:]):
        mid = (top + bottom) / 2
        row = sorted(c for c in cells if c[1] <= mid <= c[3])  # a merged cell belongs to every row it spans
        if bottom - top > 12 and row and row not in bands:
            bands.append(row)
    if not bands:
        return []
    widest = max(len(b) for b in bands)
    head = next(i for i, b in enumerate(bands) if len(b) >= max(2, widest - 1) and sum(bool(text[c]) for c in b) >= len(b) - 1) \
        if any(len(b) >= max(2, widest - 1) and sum(bool(text[c]) for c in b) >= len(b) - 1 for b in bands) else None
    if head is not None and head + 1 < len(bands):
        # A table without headings: its first row holds the same kind of values (such as dates) as the next one.
        shape = lambda c: re.sub(r"\d", "9", text[c])
        below = {shape(c) for c in bands[head + 1][1:]}
        if any("9" in shape(c) and shape(c) in below for c in bands[head][1:]):
            head = None
    out = []
    for i, row in enumerate(bands):
        if head is None or i <= head or widest < 3:
            line = " | ".join(text[c] for c in row if text[c])
        else:
            parts = []
            for c in row:
                mid = (c[0] + c[2]) / 2
                name = next((text[h] for h in bands[head] if h[0] <= mid <= h[2] and h != c), "")
                if text[c]:
                    parts.append(f"{name}: {text[c]}" if name and parts and name != text[c] else text[c])
            line = " | ".join(parts)
        if line and line not in out:
            out.append(line)
    return out


def page_text(img, items=None):
    items = _read(img) if items is None else items
    if len(items) >= 4 and sum(not i[6] for i in items) > len(items) / 2:  # scanned sideways
        turned = [(t, _read(t)) for t in (cv2.rotate(img, cv2.ROTATE_90_CLOCKWISE), cv2.rotate(img, cv2.ROTATE_90_COUNTERCLOCKWISE))]
        img, items = max(turned, key=lambda t: sum(i[5] * len(i[4]) for i in t[1]))
    blocks, rest = [], items
    for cells in _tables(img):
        # Only text that sits in a cell is taken; everything else stays as ordinary lines, so nothing is lost.
        inside = [i for i in rest if any(c[0] <= (i[0] + i[2]) / 2 <= c[2] and c[1] <= (i[1] + i[3]) / 2 <= c[3] for c in cells)]
        if inside and (rows := _table_rows(cells, inside)):
            rest = [i for i in rest if i not in inside]
            blocks.append((min(c[1] for c in cells), "\n".join(rows)))
    return "\n".join(t for _, t in sorted(blocks + _lines(rest)))


def read_pdf(data, max_pages):
    doc = pdfium.PdfDocument(data)
    try:
        out = []
        for i in range(min(len(doc), max_pages)):
            page = doc[i]
            scale = min(200 / 72, 2200 / max(page.get_size()))
            img = page.render(scale=scale).to_numpy()
            if img.ndim == 2 or img.shape[2] == 1:
                img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
            out.append(page_text(np.ascontiguousarray(img[:, :, :3])))
        return "\n".join(out)
    finally:
        doc.close()

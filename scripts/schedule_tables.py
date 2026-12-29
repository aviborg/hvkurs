"""Restore schedule continuations before Docling promotes row zero to a Markdown header."""
import re
from collections import defaultdict
from contextlib import closing
from statistics import median


COURSE = re.compile(r"^(?:kurs(?:namn|benämning)?|utbildning|benämning)\b", re.I)
PERIOD = re.compile(r"^(?:v\.?|vecka\w*|datum|kursdatum|kursstart|start(?:datum)?|från)\b", re.I)
DATE_VALUE = re.compile(r"^(?:v\.?\s*)?\d{1,4}\b|^ESO\b", re.I)


def schedule_columns(labels):
    """Identify a printed schedule by its headings, independently of column order."""
    titles = [i for i, label in enumerate(labels) if COURSE.match(label)]
    dates = [i for i, label in enumerate(labels) if PERIOD.match(label)]
    if titles and dates:
        return titles[0], dates
    return None


def column_map(header, rows):
    """Allow one omitted empty column only when cell positions locate the gap."""
    width = len(header)
    if len(rows[0]) not in (width, width - 1):
        return None
    # Text can be centered within cells. Compare typical left edges across
    # several rows and require a unique, order-preserving alignment.
    anchors = [cell.bbox.l if cell.bbox else None for cell in header]
    matches = {}
    for i, column in enumerate(zip(*rows)):
        positions = [cell.bbox.l for cell in column if cell.bbox and cell.text.strip()]
        if not positions:
            continue
        x = median(positions)
        nearest = sorted((abs(x - a), j) for j, a in enumerate(anchors) if a is not None)
        if nearest and nearest[0][0] <= 20 and (len(nearest) == 1 or nearest[1][0] - nearest[0][0] > 5):
            matches[i] = nearest[0][1]
    if len(matches) < 3:
        return None
    if len(rows[0]) == width:
        return list(range(width)) if all(i == j for i, j in matches.items()) else None
    choices = []
    for gap in range(width):
        mapping = [j for j in range(width) if j != gap]
        if all(mapping[i] == j for i, j in matches.items()):
            choices.append(mapping)
    return choices[0] if len(choices) == 1 else None


def ruled_rows(pdf, page_no, box, rows, width):
    """Use printed cell borders when the PDF draws one line segment per cell."""
    from pypdfium2.raw import FPDF_PAGEOBJ_PATH

    with closing(pdf[page_no - 1]) as page:
        if page.get_rotation():
            return None
        bounds = box.to_bottom_left_origin(page.get_height())
        lines = defaultdict(list)
        for path in page.get_objects(filter=[FPDF_PAGEOBJ_PATH]):
            left, bottom, right, top = path.get_bounds()
            if (bounds.b - 3 <= bottom <= bounds.t + 3 and top - bottom <= 2
                    and right - left > 8 and left >= box.l - 3 and right <= box.r + 3):
                lines[round(bottom, 1)].append((left, right))
        borders = sorted((y for y in lines if len(lines[y]) == width), reverse=True)
        if (len(borders) != len(rows) + 1 or abs(borders[0] - bounds.t) > 3
                or abs(borders[-1] - bounds.b) > 3):
            return None
        cells = sorted(lines[borders[0]])
        if (abs(cells[0][0] - box.l) > 3 or abs(cells[-1][1] - box.r) > 3
                or any(abs(a[1] - b[0]) > 2 for a, b in zip(cells, cells[1:]))):
            return None
        for y in borders[1:]:
            if any(abs(l - x) > 2 or abs(r - z) > 2
                   for (l, r), (x, z) in zip(cells, sorted(lines[y]))):
                return None

        # A different reading order is fine. Never add or lose characters.
        with closing(page.get_textpage()) as text:
            result = []
            for old, top, bottom in zip(rows, borders, borders[1:]):
                row = [" ".join(text.get_text_bounded(l, bottom + 1, r, top - 1).split())
                       for l, r in cells]
                if sorted("".join(row).replace(" ", "")) != sorted("".join("".join(old).split())):
                    return None
                result.append(row)
            return result


def append_continuation(rows, body, columns):
    """Join only a recognizable course row or a clearly split note followed by one."""

    title, dates = columns
    first = body[0]
    # A page may start midway through a sentence or a parenthesized note.
    # Never fold a new dated row into the previous course.
    fragment = (not any(first[i] for i in dates)
                and any(first)
                and all(s.startswith("(") or (i == title and s[0].islower())
                        for i, s in enumerate(first) if s))
    skip = int(fragment)
    if skip == len(body):
        return False
    course = body[skip]
    if not course[title] or not any(DATE_VALUE.match(course[i]) for i in dates):
        return False
    if fragment:
        last = rows[-1]
        if not last[title] or not any(DATE_VALUE.match(last[i]) for i in dates):
            return False
        for i, value in enumerate(first):
            if value:
                last[i] = (last[i] + " " + value).strip()
    rows.extend(body[skip:])
    return True


def table_data(rows):
    """Docling stores sparse cells. Set both offsets explicitly, including blanks."""
    from docling_core.types.doc import TableCell, TableData

    return TableData(num_rows=len(rows), num_cols=len(rows[0]), table_cells=[
        TableCell(text=value, column_header=i == 0, start_row_offset_idx=i, end_row_offset_idx=i + 1,
                  start_col_offset_idx=j, end_col_offset_idx=j + 1)
        for i, row in enumerate(rows) for j, value in enumerate(row)
    ])


def join_schedules(document, pdf):
    """Join aligned schedules at adjacent page edges before exporting Markdown."""
    active = None
    for item, _ in document.iterate_items():
        if item.label == "section_header":
            active = None
        if item.label != "table" or len(item.prov) != 1 or not item.data.num_rows:
            continue
        source = item.prov[0]
        page = source.page_no
        height = document.pages[page].size.height
        box = source.bbox.to_top_left_origin(height)
        if box.b <= height * 0.20:
            continue  # A page heading can itself be a small table.
        if any(c.row_span != 1 or c.col_span != 1 or hasattr(c, "ref") for c in item.data.table_cells):
            active = None
            continue
        grid = item.data.grid
        values = [[cell.text.strip() for cell in row] for row in grid]
        columns = schedule_columns(values[0])
        if columns:
            header = grid[0]
            rows = ruled_rows(pdf, page, box, values, len(header)) or values
            if rows != values:
                item.data = table_data(rows)
            active = item
        elif (active is not None and page == previous_page + 1 and box.t <= height * 0.35
              and abs(box.l - previous_box.l) < 12 and abs(box.r - previous_box.r) < 12
              and not item.captions):
            body = ruled_rows(pdf, page, box, values, len(header))
            if body is None and (mapping := column_map(header, grid)):
                body = []
                for row in values:
                    aligned = [""] * len(header)
                    for j, value in zip(mapping, row):
                        aligned[j] = value
                    body.append(aligned)
            if not body or not append_continuation(rows, body, active_columns):
                active = None
                continue
            active.data = table_data(rows)
            item.data = type(item.data)()
            columns = active_columns
        else:
            active = None
        if box.b < height * 0.80:
            active = None
        if active is not None:
            previous_page, previous_box, active_columns = page, box, columns

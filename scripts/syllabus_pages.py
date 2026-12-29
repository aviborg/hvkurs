"""Read labelled syllabus forms directly from the PDF's text layer.

The box around the prose is often mistaken for a table. In particular, a
one-cell table on the next page can lose the right end of every line.
"""
import re
from contextlib import closing


CHAPTER = re.compile(r"(?:[\w -]+(?:utbildningar|kurser)|grundläggande militärutbildning)", re.I)
CODE = re.compile(r"Kurskod\s*:", re.I)
SECTION = re.compile(
    r"(?:Innehåll|(?:Kursens\s*)?innehåll och (?:undervisningsformer|upplägg)"
    r"|Kursinnehåll(?: och undervisningsformer)?|Urval|Förkunskapskrav"
    r"|(?:Kursansvarig|Genomförande)\s*skola(?:/centra/förband)?"
    r"|Certifikat och behörighet|Kunskapskontroll och (?:examination|examinationsbestämmelser)"
    r"|Examination|Kurslitteratur(?: och övriga läromedel)?(?: \(obligatoriska\))?|Övrigt"
    r"|Studentinflytande och kursutvärdering|Syfte och lärandemål|Undervisningsformer"
    r"|Betyg|Kunskap och förståelse|Färdighet och förmåga|Noter|Exempel på genomförande"
    r"|Referenslitteratur vid examination"
    r"|Kursens\s*(?:syfte(?: och lärandemål)?|slutmål(?: och lärande delmål)?|delmål"
    r"|olika delmål är att få ökad förmåga att))"
    r"\s*[:.–-]?", re.I,
)


def form_titles(lines):
    """A title precedes either a metadata table or a set of labelled fields."""
    for i, line in enumerate(lines):
        if not i or not CODE.match(line):
            continue
        fields = " ".join(lines[i:i+10]).casefold()
        if "kurslängd:" in fields and ("kursbenämning:" in fields or "fastställd:" in fields):
            title = i - 1
        else:
            # Some forms state the full name and group before the code.
            name = next((j for j in range(max(1, i-6), i)
                         if lines[j].casefold().startswith("kursens benämning:")), None)
            if name is None:
                continue
            title = name - 1
        if ":" not in lines[title] and not lines[title].isdigit():
            yield title


def metadata_table(text, lines):
    """Read the three pairs of metadata fields, including wrapped values."""
    labels = ("Kurskod:", "Kursgrupp:", "Kursansvarig:")
    if not lines[0].casefold().endswith("kursbenämning:"):
        return None
    last = next((i for i, line in enumerate(lines[:12]) if line.startswith(labels[-1])), None)
    if not last or len(lines) <= last + 2:
        return None
    end = last + 2

    def position(label):
        with closing(text.search(label)) as search:
            hit = search.get_next()
            return text.get_charbox(hit[0]) if hit else None

    column = position("Kursbenämning:")
    boxes = [position(label) for label in (*labels, lines[end])]
    if not column or not all(boxes) or not 3 < column[0] < text.page.get_width():
        return None
    # Leave a little space above and to the left of the first letter.
    x = column[0] - 3
    edges = [box[3] + 1 for box in boxes]
    rows = []
    for top, bottom in zip(edges, edges[1:]):
        if bottom >= top:
            return None
        cells = []
        for left, right in ((0, x), (x, text.page.get_width())):
            cell = text.get_text_bounded(left, bottom, right, top).strip()
            label, sep, value = cell.partition(":")
            if not sep or "|" in cell:
                return None
            cells.append((label + sep, " ".join(value.split())))
        rows.extend(zip(*cells))

    # Accept a different reading order only if every printed character survived.
    source = "".join(lines[:end])
    extracted = "".join(cell for row in rows for cell in row)
    if sorted("".join(source.split())) != sorted("".join(extracted.split())):
        return None
    table = ["| " + " | ".join(row) + " |" for row in rows]
    table.insert(1, "| --- | --- |")
    return "\n".join(table), end


def separate_labels(lines):
    """PDF text runs sometimes join a heading to the previous or next sentence."""
    for line in lines:
        head, _, tail = line.rpartition(". ")
        if head and SECTION.fullmatch(tail):
            yield head + "."
            line = tail
        label, sep, body = line.partition(":")
        if sep and body.strip() and SECTION.fullmatch(label):
            yield label + ":"
            yield body.strip()
        else:
            yield line


def format_page(text, lines, continuation):
    """Return None for unrecognized layouts so Docling still handles them."""
    lines = list(separate_labels(lines))
    titles = set(form_titles(lines))
    if not titles:
        # A schedule can also have an "Övrigt" column.
        if not continuation or not any(SECTION.fullmatch(line) and not line.casefold().startswith("övrigt")
                                       for line in lines):
            return None
    elif min(titles) > 5:
        return None

    blocks = []
    paragraph = []
    skip = 0
    for i, line in enumerate(lines):
        if i < skip:
            continue
        if i + 1 in titles and CHAPTER.fullmatch(line):
            block = "# " + line
        elif i in titles:
            block = "## " + line
        elif CODE.match(line) and (table := metadata_table(text, lines[i:])):
            block, length = table
            skip = i + length
        elif SECTION.fullmatch(line):
            block = "### " + line.rstrip(":.")
        else:
            paragraph.append(re.sub(r"^[•\uf0b7\uf0e0]\s*", "- ", line))
            continue
        if paragraph:
            blocks.append("\n".join(paragraph))
            paragraph.clear()
        blocks.append(block)
    if paragraph:
        blocks.append("\n".join(paragraph))
    return "\n\n".join(blocks)


def syllabus_pages(pdf):
    """Map one-based page numbers to Markdown, keeping continuation pages in order."""
    result = {}
    for number, page in enumerate(pdf, 1):
        with closing(page), closing(page.get_textpage()) as text:
            raw = text.get_text_bounded().replace("\x02", "\n")
            lines = [line.strip() for line in raw.splitlines() if line.strip()]
            if lines and lines[0] == str(number):
                lines.pop(0)
            if lines and lines[-1] == str(number):
                lines.pop()
            formatted = format_page(text, lines, number - 1 in result)
            if formatted:
                result[number] = formatted
    return result

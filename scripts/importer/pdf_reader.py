import re
from itertools import groupby

from scripts.importer.schedule_tables import join_schedules, schedule_columns
from scripts.importer.syllabus_pages import CHAPTER, syllabus_pages


# Bump this when PDF layout or table extraction settings change. The value is
# included in the private extraction cache namespace.
TABLE_EXTRACTION_VERSION = "docling-tableformer-accurate-v3"


def pdf_markdown(path):
    import pypdfium2 as pdfium
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions, TableFormerMode
    from docling.document_converter import DocumentConverter, PdfFormatOption

    options = PdfPipelineOptions(
        do_table_structure=True,
        # Course catalogs have a text layer. OCR is unnecessary here and is an
        # optional Docling backend that is not installed on every workstation.
        do_ocr=False,
        generate_page_images=False,
        generate_picture_images=False,
    )
    options.table_structure_options.mode = TableFormerMode.ACCURATE

    converter = DocumentConverter(
        allowed_formats=[InputFormat.PDF],
        format_options={
            InputFormat.PDF: PdfFormatOption(pipeline_options=options)
        },
    )
    parts = []
    with pdfium.PdfDocument(path) as pdf:
        forms = syllabus_pages(pdf)
        # Keep adjacent schedule pages in the same Docling conversion so their
        # tables can be joined. Docling page ranges are one-based and inclusive.
        for is_form, numbers in groupby(range(1, len(pdf) + 1), key=forms.__contains__):
            if is_form:
                parts.extend(forms[number] for number in numbers)
            else:
                pages = list(numbers)
                document = converter.convert(str(path), page_range=(pages[0], pages[-1])).document
                join_schedules(document, pdf)
                parts.append(document.export_to_markdown(compact_tables=True))
    return "\n\n".join(part for part in parts if part)


def line_chunks(markdown, limit, *, repeat_headers=False):
    block = ""
    header = ""
    lines = markdown.splitlines(keepends=True)
    for i, line in enumerate(lines):
        if repeat_headers:
            if not line.startswith("|"):
                header = ""
            elif (i + 2 < len(lines) and re.fullmatch(r"\|(?:[ :\-]+\|)+\s*", lines[i+1])
                  and schedule_columns([s.strip() for s in line.split("|")[1:-1]])):
                # Keep the header with at least one course when starting a table.
                header = line + lines[i+1]
                if block and len(block) + len(header) + len(lines[i+2]) > limit:
                    yield block
                    block = ""
        if block and len(block) + len(line) > limit:
            yield block
            block = header if len(header) + len(line) <= limit else ""
        while len(line) > limit:
            yield line[:limit]
            line = line[limit:]
        block += line
    if block:
        yield block


def syllabus_starts(text):
    """Keep the title and any new chapter with a plain or tabular course code."""
    previous = 0
    for header in re.finditer(r"(?im)^[ \t]*(?:(?:#+|\|)[ \t]*)?Kurskod[ \t]*:", text):
        prefix = text[max(previous, header.start()-700):header.start()]
        heading = re.search(
            r"(?im)^(?:# [^\n]+\n+)?## [^\n]+\n+(?:Kursens benämning:[^#]*)?\Z", prefix)
        if not heading:
            heading = re.search(r"(?m)^\d{1,4}[ \t]*\n+(?:(?!\d+[ \t]*$)[^\n]+\n+){1,7}\Z", prefix)
        if not heading:
            heading = re.search(r"(?m)^\S[^\n]*\n+\Z", prefix)
        start = header.start() - len(heading[0]) if heading else header.start()
        yield start, header.start()
        previous = header.end()


def chunks(markdown, limit, *, repeat_chapters=False):
    """Pack whole syllabuses. Keep the line splitter for unstructured text."""
    starts = [start for start, _ in syllabus_starts(markdown)]
    if not starts:
        yield from line_chunks(markdown, limit, repeat_headers=True)
        return
    # A timetable following the final course can itself exceed the chunk limit.
    # Keep it separate so it cannot force a line break inside that course.
    for schedule in re.finditer(r"(?im)^(?:#+[ \t]+)?Kursdatum(?:[ \t]+\d{4})?[ \t]*$", markdown):
        if schedule.start() > starts[-1]:
            starts.append(schedule.start())
            break
    block = ""
    chapter = ""
    for start, end in zip([0, *starts], [*starts, len(markdown)]):
        section = markdown[start:end]
        if block and len(block) + len(section) > limit:
            yield block
            block = ""
        if repeat_chapters and section.startswith("# "):
            title = section.split("\n", 1)[0]
            chapter = title + "\n\n" if CHAPTER.fullmatch(title[2:]) else ""
        if not block and section.startswith("## ") and len(chapter) + len(section) <= limit:
            block = chapter
        if len(section) > limit:
            yield from line_chunks(section, limit, repeat_headers=True)
        else:
            block += section
    if block:
        yield block

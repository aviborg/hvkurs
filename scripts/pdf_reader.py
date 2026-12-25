import re


def pdf_markdown(path):
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import NativePdfPipelineOptions
    from docling.document_converter import DocumentConverter, NativePdfFormatOption

    converter = DocumentConverter(
        allowed_formats=[InputFormat.PDF],
        format_options={
            InputFormat.PDF: NativePdfFormatOption(
                pipeline_options=NativePdfPipelineOptions(
                    generate_page_images=False, generate_picture_images=False
                )
            )
        },
    )
    return converter.convert(str(path)).document.export_to_markdown()


def line_chunks(markdown, limit):
    block = ""
    for line in markdown.splitlines(keepends=True):
        if block and len(block) + len(line) > limit:
            yield block
            block = ""
        while len(line) > limit:
            yield line[:limit]
            line = line[limit:]
        block += line
    if block:
        yield block


def syllabus_starts(text):
    """Include the page number and title preceding each labelled course code."""
    previous = 0
    for header in re.finditer(r"(?im)^[ \t]*(?:#+[ \t]+)?Kurskod[ \t]*:", text):
        prefix = text[max(previous, header.start()-700):header.start()]
        heading = re.search(r"(?m)^\d{1,4}[ \t]*\n+(?:(?!\d+[ \t]*$)[^\n]+\n+){1,7}\Z", prefix)
        if not heading:
            heading = re.search(r"(?m)^\S[^\n]*\n+\Z", prefix)
        start = header.start() - len(heading[0]) if heading else header.start()
        yield start, header.start()
        previous = header.end()


def chunks(markdown, limit):
    """Pack whole syllabuses. Keep the line splitter for unstructured text."""
    starts = [start for start, _ in syllabus_starts(markdown)]
    if not starts:
        yield from line_chunks(markdown, limit)
        return
    block = ""
    for start, end in zip([0, *starts], [*starts, len(markdown)]):
        section = markdown[start:end]
        if block and len(block) + len(section) > limit:
            yield block
            block = ""
        if len(section) > limit:
            yield from line_chunks(section, limit)
        else:
            block += section
    if block:
        yield block

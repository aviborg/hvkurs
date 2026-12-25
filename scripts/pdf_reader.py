import hashlib
import json
import os
import re
from pathlib import Path

from dotenv import load_dotenv
from pydantic import BaseModel, TypeAdapter

from .catalog import fingerprint, write_json

CACHE = Path(__file__).resolve().parents[1] / ".cache" / "catalog"
CACHE_VERSION = 2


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


def extract(path, model_type, prompt, limit, refresh=False):
    from openai import OpenAI

    load_dotenv()
    model = os.environ.get("OPENAI_EXTRACT_MODEL", "gpt-6-luna")

    class Batch(BaseModel):
        records: list[model_type]

    adapter = TypeAdapter(list[model_type])
    source_hash = hashlib.sha256(path.read_bytes()).hexdigest()
    cache_key = fingerprint(
        [CACHE_VERSION, source_hash, path.name, model, prompt, Batch.model_json_schema(), limit]
    )
    cache = CACHE / f"{cache_key}.json"
    if cache.exists() and not refresh:
        return adapter.validate_json(cache.read_bytes())

    markdown_cache = CACHE / f"{source_hash}.markdown.json"
    if markdown_cache.exists() and not refresh:
        markdown = json.loads(markdown_cache.read_bytes())
    else:
        markdown = pdf_markdown(path)
        if not markdown.strip():
            raise ValueError(f"No text extracted from {path}")
        write_json(markdown_cache, markdown)

    client = OpenAI()
    records = []
    for chunk in chunks(markdown, limit):
        result = client.responses.parse(
            model=model,
            input=[
                {"role": "system", "content": prompt},
                {"role": "user", "content": f"Källfil: {path.name}\n\n{chunk}"},
            ],
            text_format=Batch,
        )
        if result.output_parsed is None:
            raise ValueError(f"Incomplete structured extraction from {path}")
        records.extend(result.output_parsed.records)
    write_json(cache, [record.model_dump() for record in records])
    return records


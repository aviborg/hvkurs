"""Versioned publication contracts. Private review fields have no representation here."""
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

from ..catalog import parse_date, write_json

Text = Annotated[str, Field(min_length=1)]
Basis = Literal["vecka", "granskad", "tryckt"]


class Public(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Variant(Public):
    id: Text
    kurskod: Text | None = None
    alternativa_kurskoder: list[Text] = Field(default_factory=list)
    malgrupp: Text | None = None


class Reference(Public):
    variant_id: Text | None = None
    kursbenamning: Text | None = None
    villkor: str | None = None

    @model_validator(mode="after")
    def named(self):
        if not (self.variant_id or self.kursbenamning):
            raise ValueError("Missing course reference")
        return self


class Requirement(Public):
    typ: Literal["AND", "OR"]
    alternativ: list[Reference] = Field(min_length=1)


class Prerequisites(Public):
    kurser: list[Requirement] = Field(default_factory=list)
    ovriga_krav: list[str] = Field(default_factory=list)


class Workload(Public):
    dagar: float | None = Field(default=None, gt=0)
    timmar: float | None = Field(default=None, gt=0)


class Syllabus(Public):
    typ: Literal["kursplan", "beskrivning"] = "kursplan"
    omfattning: Workload = Field(default_factory=Workload)
    syfte: str | None = None
    innehall: str | None = None
    slutmal: str | None = None
    delmal: list[str] = Field(default_factory=list)
    kursansvarig: str | None = None
    genomforande_skola: str | None = None
    examination: str | None = None
    urval: str | None = None
    ovrigt: str | None = None
    faststallande_datum: str | None = None
    kurslitteratur: list[str] = Field(default_factory=list)
    forkunskaper: Prerequisites = Field(default_factory=Prerequisites)
    ger_behorighet_till: list[Reference] = Field(default_factory=list)


class Course(Public):
    id: Text
    kursbenamning: Text
    kursgrupp: str = "Övrigt"
    varianter: list[Variant] = Field(min_length=1)
    komponenter: list[Text] = Field(default_factory=list)
    befattningstaggar: list[str] = Field(default_factory=list)
    kursplan: Syllabus | None = None


class Part(Public):
    benamning: str | None = None
    form: Literal["plats", "distans", "okänd"] = "okänd"
    dagar: int | None = Field(default=None, gt=0)
    startdatum: str | None = None
    slutdatum: str | None = None
    startdatum_kalla: Basis | None = None
    slutdatum_kalla: Basis | None = None
    period: str | None = Field(default=None, pattern=r"^\d{4}(-0[1-9]|-1[012])?$")

    @model_validator(mode="after")
    def valid_dates(self):
        a, b = parse_date(self.startdatum), parse_date(self.slutdatum)
        if a and b and a > b:
            raise ValueError("Reversed dates")
        if (self.startdatum_kalla and not a) or (self.slutdatum_kalla and not b):
            raise ValueError("Date basis without date")
        if self.period and (a or b):
            raise ValueError("Approximate period only applies to undated parts")
        return self


class Session(Public):
    id: Text
    variant_ids: list[Text]
    region: Text
    delar: list[Part] = Field(min_length=1)
    kursbenamning: Text | None = None
    malgrupp: Text | None = None
    ort: str | None = None
    ansvarig_enhet: str | None = None
    installd: bool = False
    sista_ansokningsdag: str | None = None
    ansokan: Literal["passed", "external_website", "tbd_eso"] | None = None
    registreringskoder: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def check_session(self):
        parse_date(self.sista_ansokningsdag)
        if not self.variant_ids and not self.kursbenamning:
            raise ValueError("Unlinked session needs a display name")
        if len(set(self.variant_ids)) != len(self.variant_ids):
            raise ValueError("Duplicate session variant")
        if not self.registreringskoder.keys() <= set(self.variant_ids):
            raise ValueError("Unknown registration variant")
        return self


COURSES = TypeAdapter(list[Course])
SESSIONS = TypeAdapter(list[Session])


def validate(courses, sessions):
    variants, codes, ids, graph = {}, set(), set(), {}
    for c in courses:
        if c.id in ids:
            raise ValueError("Duplicate course ID")
        ids.add(c.id)
        graph[c.id] = c.komponenter
        if len(set(c.komponenter)) != len(c.komponenter):
            raise ValueError("Duplicate component")
        for v in c.varianter:
            if v.id in variants:
                raise ValueError("Duplicate variant ID")
            variants[v.id] = v
            for code in [*v.alternativa_kurskoder, *([v.kurskod] if v.kurskod else [])]:
                if code.casefold() in codes:
                    raise ValueError(f"Ambiguous code {code}")
                codes.add(code.casefold())
    done = set()

    def visit(key, path):
        if key in done:
            return
        if key in path or key not in graph:
            raise ValueError("Unknown or cyclic component")
        for child in graph[key]:
            visit(child, path | {key})
        done.add(key)

    for c in courses:
        visit(c.id, set())
        if c.kursplan:
            parse_date(c.kursplan.faststallande_datum)
            refs = [ref for group in c.kursplan.forkunskaper.kurser for ref in group.alternativ]
            for ref in refs + c.kursplan.ger_behorighet_till:
                if ref.variant_id and ref.variant_id not in variants:
                    raise ValueError("Unknown prerequisite or progression target")
    seen = set()
    for s in sessions:
        if s.id in seen or not set(s.variant_ids) <= variants.keys():
            raise ValueError(f"Duplicate session or unknown variant in {s.id}")
        seen.add(s.id)
        for key, code in s.registreringskoder.items():
            v = variants[key]
            if code not in [v.kurskod, *v.alternativa_kurskoder]:
                raise ValueError("Registration code belongs to another variant")
    if re.search(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", str([courses, sessions])):
        raise ValueError("Check public text for email addresses before export")


def schemas(folder):
    for name, adapter in (("courses", COURSES), ("sessions", SESSIONS)):
        schema = adapter.json_schema()
        schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
        schema["title"] = f"Hemvärnets kurskatalog v2 – {name}"
        write_json(folder / (name + ".schema.json"), schema)

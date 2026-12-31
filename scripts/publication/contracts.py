"""Versioned publication contracts. Private review fields have no representation here."""
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationInfo, field_validator, model_validator

from scripts.catalog.common import parse_date, write_json

Text = Annotated[str, Field(min_length=1)]
type NullableString = str | None
type NullableNonEmptyString = Text | None
type NullablePositiveNumber = Annotated[float, Field(gt=0)] | None
type StringList = list[str]

DATE_FIELDS = ("startdatum", "slutdatum")


class Public(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Variant(Public):
    id: Text
    kurskod: NullableNonEmptyString = Field(default=None, title="Kurskod")
    alternativa_kurskoder: list[Text] = Field(default_factory=list)
    malgrupp: NullableNonEmptyString = Field(default=None, title="Malgrupp")


class Reference(Public):
    variant_id: NullableNonEmptyString = Field(default=None, title="Variant Id")
    kursbenamning: NullableNonEmptyString = Field(default=None, title="Kursbenamning")
    villkor: NullableString = Field(default=None, title="Villkor")

    @model_validator(mode="after")
    def named(self):
        if not (self.variant_id or self.kursbenamning):
            raise ValueError("Missing course reference")
        return self


class Requirement(Public):
    typ: Literal["AND", "OR"]
    alternativ: list[Reference] = Field(min_length=1)


class OtherRequirements(Public):
    ovriga_krav: StringList = Field(default_factory=list, title="Ovriga Krav")


class Prerequisites(OtherRequirements):
    kurser: list[Requirement] = Field(default_factory=list)


class CourseLink(Public):
    variant_id: Text
    villkor: NullableNonEmptyString = Field(default=None, title="Villkor")


class CourseGroup(Public):
    typ: Literal["AND", "OR"]
    alternativ: list[CourseLink] = Field(min_length=1)


class Relationships(Public):
    course_id: Text
    forkunskaper: list[CourseGroup] = Field(min_length=1)


class Workload(Public):
    dagar: NullablePositiveNumber = Field(default=None, title="Dagar")
    timmar: NullablePositiveNumber = Field(default=None, title="Timmar")


class PublishedSyllabus(Public):
    typ: Literal["kursplan", "beskrivning"] = "kursplan"
    omfattning: Workload = Field(default_factory=Workload)
    syfte: NullableString = Field(default=None, title="Syfte")
    innehall: NullableString = Field(default=None, title="Innehall")
    slutmal: NullableString = Field(default=None, title="Slutmal")
    delmal: StringList = Field(default_factory=list, title="Delmal")
    kursansvarig: NullableString = Field(default=None, title="Kursansvarig")
    genomforande_skola: NullableString = Field(default=None, title="Genomforande Skola")
    examination: NullableString = Field(default=None, title="Examination")
    urval: NullableString = Field(default=None, title="Urval")
    ovrigt: NullableString = Field(default=None, title="Ovrigt")
    faststallande_datum: NullableString = Field(default=None, title="Faststallande Datum")
    kurslitteratur: StringList = Field(default_factory=list, title="Kurslitteratur")
    forkunskaper: OtherRequirements = Field(default_factory=OtherRequirements)


class Syllabus(PublishedSyllabus):
    """Joined representation for review snapshots and legacy files."""
    forkunskaper: Prerequisites = Field(default_factory=Prerequisites)
    ger_behorighet_till: list[Reference] = Field(default_factory=list)


class PublishedCourse(Public):
    id: Text
    kursbenamning: Text
    kursgrupp: str = "Övrigt"
    varianter: list[Variant] = Field(min_length=1)
    komponenter: list[Text] = Field(default_factory=list)
    befattningstaggar: StringList = Field(default_factory=list, title="Befattningstaggar")
    kursplan: PublishedSyllabus | None = None


class Course(PublishedCourse):
    kursplan: Syllabus | None = None


class PartDate(Public):
    datum: str = Field(json_schema_extra={"format": "date"})
    kalla: Literal["vecka", "granskad", "tryckt"] | None = None

    @field_validator("datum")
    @classmethod
    def valid_date(cls, value):
        parse_date(value)
        return value


def nest_dates(part):
    """Convert flat review, SQLite and older publication fields without editing the input."""
    result = dict(part)
    for field in DATE_FIELDS:
        value = result.get(field)
        if isinstance(value, str):
            result[field] = dict(datum=value, kalla=result.pop(field + "_kalla", None))
        elif value is None and result.get(field + "_kalla") is None:
            result.pop(field + "_kalla", None)
    return result


class Part(Public):
    benamning: str | None = None
    form: Literal["plats", "distans", "okänd"] = "okänd"
    dagar: int | None = Field(default=None, gt=0)
    startdatum: PartDate | None = None
    slutdatum: PartDate | None = None
    period: str | None = Field(default=None, pattern=r"^\d{4}(-0[1-9]|-1[012])?$")

    @model_validator(mode="before")
    @classmethod
    def read_old_dates(cls, value, info: ValidationInfo):
        if isinstance(value, dict) and (info.context or {}).get("legacy_dates"):
            return nest_dates(value)
        return value

    def flat(self):
        result = self.model_dump(exclude=set(DATE_FIELDS))
        for field in DATE_FIELDS:
            date = getattr(self, field)
            result[field] = date.datum if date else None
            result[field + "_kalla"] = date.kalla if date else None
        return result

    @model_validator(mode="after")
    def valid_dates(self):
        if self.startdatum and self.slutdatum and self.startdatum.datum > self.slutdatum.datum:
            raise ValueError("Reversed dates")
        if self.period and (self.startdatum or self.slutdatum):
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
    registreringskoder: dict[str, str] = Field(default_factory=dict)

    def flat(self):
        """Keep site records and synchronization baselines in their existing format."""
        return dict(self.model_dump(exclude={"delar"}), delar=[p.flat() for p in self.delar])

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


PUBLISHED_COURSES = TypeAdapter(list[PublishedCourse])
RELATIONSHIPS = TypeAdapter(list[Relationships])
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
    for name, adapter in (("courses", PUBLISHED_COURSES), ("sessions", SESSIONS),
                          ("relationships", RELATIONSHIPS)):
        schema = adapter.json_schema()
        schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
        schema["title"] = f"Hemvärnets kurskatalog v2 - {name}"
        write_json(folder / (name + ".schema.json"), schema)

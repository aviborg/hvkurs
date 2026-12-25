from typing import List, Literal, Optional

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, model_serializer, model_validator


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class CourseRef(Record):
    canonical_kurskod: str = Field(
        default_factory=str, validation_alias=AliasChoices("canonical_kurskod", "kurskod"),
        description="Explicit course code if stated. Otherwise leave empty."
    )
    kursbenamning: str = Field(default_factory=str)

    @model_validator(mode="after")
    def require_reference(self):
        if not (self.canonical_kurskod.strip() or self.kursbenamning.strip()):
            raise ValueError("Ange en kurskod eller en kursbenämning.")
        return self

    @model_serializer(mode="wrap")
    def compact_reference(self, handler):
        data = handler(self)
        code = data.pop("canonical_kurskod", "").strip()
        if code:
            data["kurskod"] = code
        if not data.get("kursbenamning"):
            data.pop("kursbenamning", None)
        return data


class PrerequisiteGroup(Record):
    typ: Literal["AND", "OR"] = Field(
        description="'OR' when alternatives are listed ('alternativt', 'alt', '/'), 'AND' for single required courses"
    )
    alternativ: List[CourseRef]


class StructuredPrerequisites(Record):
    kurser: List[PrerequisiteGroup] = Field(default_factory=list)
    ovriga_krav: List[str] = Field(
        default_factory=list,
        description="Non-catalog requirements such as 'VPL, GMU, eller GU', 'Körkort klass B', 'Brukare ISHV', 'God fysisk status'"
    )
    raw_text: Optional[str] = None


class ProgressionTarget(CourseRef):
    villkor: Optional[str] = None


class Omfattning(Record):
    dagar: Optional[float] = None
    timmar: Optional[float] = None
    raw_text: Optional[str] = None


class Course(Record):
    canonical_kurskod: str = Field(
        description="Official course code, preserving meaningful spaces and Swedish letters."
    )
    raw_kurskoder: List[str] = Field(default_factory=list)
    kursbenamning: str
    kursgrupp: Literal[
        "Chefsutbildningar",
        "Instruktörsutbildningar",
        "Funktionsutbildningar",
        "Ledarskapsutbildningar",
        "Vapenutbildningar",
        "Sjukvårdsutbildningar",
        "Fordonsutbildningar",
        "Musikutbildningar",
        "Övrigt",
    ]
    har_kursplan: bool = True
    aktiv: bool = True
    alternativa_kurskoder: List[str] = Field(default_factory=list)
    befattningstaggar: List[str] = Field(
        default_factory=list,
        description="Normalized Swedish military roles from Urval, e.g. ['Gruppchef', 'Plutonchef', 'Kvartermästare', 'Instruktör']"
    )
    forkunskapskrav_strukturerad: StructuredPrerequisites = Field(
        default_factory=StructuredPrerequisites
    )
    ger_behorighet_till: List[ProgressionTarget] = Field(default_factory=list)
    omfattning: Omfattning = Field(default_factory=Omfattning)
    kursansvarig: Optional[str] = None
    faststallande_datum: Optional[str] = None
    katalogdatum: Optional[str] = Field(
        default=None,
        description="Catalog publication or update date, if explicitly stated, ISO YYYY-MM-DD.",
    )
    kallor: List[str] = Field(default_factory=list)
    needs_human_review: bool = False
    review_note: Optional[str] = None
    innehall: Optional[str] = None
    urval_raw: Optional[str] = None
    genomforande_skola: Optional[str] = None
    examination: Optional[str] = None
    kurslitteratur: List[str] = Field(default_factory=list)
    syfte: Optional[str] = None
    slutmal: Optional[str] = None
    delmal: List[str] = Field(default_factory=list)
    ovrigt: Optional[str] = None


class SessionPart(Record):
    benamning: Optional[str] = Field(default=None, description="For example, Del 1.")
    dagar: Optional[int] = Field(default=None, gt=0, exclude_if=lambda value: value is None,
                                 description="Explicit teaching days for this part. Never infer dates from duration.")
    vecka: Optional[str] = None
    startdatum: Optional[str] = None
    slutdatum: Optional[str] = None
    datum_raw: Optional[str] = None


class Session(Record):
    session_id: str
    installd: bool = False
    import_keys: List[str] = Field(default_factory=list)
    raw_kurskod: Optional[str] = Field(
        default=None,
        description="Exact verbatim string from the KURSKOD cell before any correction, or null if the cell was blank."
    )
    canonical_kurskod: str = Field(
        description="Primary course code, or empty when unresolved. For multiple courses use canonical_kurskoder."
    )
    canonical_kurskoder: List[str] = Field(
        default_factory=list,
        description="All distinct course codes covered by this single session.",
    )
    olosta_kurskoder: List[str] = Field(
        default_factory=list, exclude_if=lambda codes: not codes,
        description="Codes awaiting a syllabus. Managed locally, leave empty during extraction.",
    )
    kursbenamning: str
    del_av_kurs: Optional[str] = Field(
        default=None, description="e.g. 'Del 1', 'Del 2', 'Digital', or null"
    )
    ar: int = Field(description="Calendar year of the course session, e.g. 2026 or 2027")
    region: str = Field(
        description="Top-level section header: 'RHS', 'HVSS', 'MR S', 'MR M', 'MR V', 'MR N', 'Hemvärnsmusik', etc."
    )
    ansvarig_enhet: Optional[str] = Field(
        default=None, description="Responsible unit/organization in ANSVARIG column, e.g. 'SSK', 'FJG', 'HvSS', 'FMCK'"
    )
    ort: Optional[str] = None
    vecka: Optional[str] = None
    startdatum: Optional[str] = Field(
        default=None, description="ISO date YYYY-MM-DD if a valid calendar date exists, else null"
    )
    slutdatum: Optional[str] = Field(
        default=None, description="ISO date YYYY-MM-DD if a valid calendar date exists, else null"
    )
    datum_raw: Optional[str] = Field(
        default=None, description="Original date/duration string if not a clean ISO range (e.g. 'ESO', 'Sep 2027', '10 dagar')"
    )
    delar: List[SessionPart] = Field(
        default_factory=list,
        description="Dated parts of one session, preserving separate week and date ranges.",
    )
    malgrupp: Optional[str] = Field(
        default=None, description="Audience for an audience-specific course session."
    )
    kallor: List[str] = Field(default_factory=list, description="Source PDF filenames.")
    sista_ansokningsdag: Optional[str] = Field(
        default=None, description="ISO date YYYY-MM-DD if valid date, else null"
    )
    ansokningsstatus: Literal[
        "open", "passed", "external_website", "tbd_eso", "unknown"
    ]
    ansokan_raw: Optional[str] = None
    ovrigt: Optional[str] = None
    kontakt_epost: Optional[str] = None
    needs_human_review: bool = Field(
        default=False,
        description="Set True if course code was missing/ambiguous, date was malformed (e.g. '2026-' or 'Augusti 207'), or multiple codes were stacked."
    )
    review_note: Optional[str] = None



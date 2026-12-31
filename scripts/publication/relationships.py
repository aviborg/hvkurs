"""Separate the published prerequisite graph from joined review records."""
from collections import defaultdict
from graphlib import TopologicalSorter

from scripts.publication.contracts import (
    COURSES, PUBLISHED_COURSES, RELATIONSHIPS, Reference, Requirement,
)


def split_courses(courses):
    """Only explicit prerequisites create links. Progression claims can qualify them."""
    owners = {v.id: c.id for c in courses for v in c.varianter}
    conditions = {}
    for c in courses:
        if c.kursplan:
            for ref in c.kursplan.ger_behorighet_till:
                if ref.variant_id and ref.villkor:
                    key = c.id, owners[ref.variant_id]
                    if conditions.setdefault(key, ref.villkor) != ref.villkor:
                        raise ValueError(f"Conflicting progression conditions for {key}")
    records, relationships = [], []
    for c in courses:
        record = c.model_dump(exclude_none=True)
        records.append(record)
        if not c.kursplan:
            continue
        plan = record["kursplan"]
        plan.pop("ger_behorighet_till")
        groups = []
        for group in plan["forkunskaper"].pop("kurser"):
            links = []
            for ref in group["alternativ"]:
                vid = ref.get("variant_id")
                if not vid:
                    continue
                link = {"variant_id": vid}
                condition = conditions.get((owners[vid], c.id))
                if condition:
                    link["villkor"] = condition
                links.append(link)
            if not links:
                continue
            if group["typ"] == "OR" and len(links) != len(group["alternativ"]):
                raise ValueError(f"Review mixed catalog and text alternatives for {c.kursbenamning}")
            groups.append(dict(typ=group["typ"], alternativ=links))
        if groups:
            relationships.append(dict(course_id=c.id, forkunskaper=groups))
    return records, relationships


def join_courses(records, relationships):
    """Validate both files and reconstruct the review representation without inferred links."""
    published = PUBLISHED_COURSES.validate_python(records)
    courses = COURSES.validate_python([c.model_dump() for c in published])
    by_id = {c.id: c for c in courses}
    owners = {v.id: c for c in courses for v in c.varianter}
    graph = {}
    for row in RELATIONSHIPS.validate_python(relationships):
        target = by_id.get(row.course_id)
        if not target or not target.kursplan or row.course_id in graph:
            raise ValueError(f"Unknown, duplicate or syllabus-free relationship target {row.course_id}")
        graph[target.id] = set()
        seen = set()
        for group in row.forkunskaper:
            refs = []
            for link in group.alternativ:
                source = owners.get(link.variant_id)
                if not source or source is target or link.variant_id in seen:
                    raise ValueError(f"Invalid or duplicate prerequisite {link.variant_id} for {target.id}")
                seen.add(link.variant_id)
                graph[target.id].add(source.id)
                refs.append(Reference(variant_id=link.variant_id))
                if link.villkor:
                    if not source.kursplan:
                        raise ValueError(f"Missing syllabus for progression condition on {source.id}")
                    source.kursplan.ger_behorighet_till.extend(
                        Reference(variant_id=v.id, villkor=link.villkor) for v in target.varianter)
            target.kursplan.forkunskaper.kurser.append(Requirement(typ=group.typ, alternativ=refs))
    TopologicalSorter(graph).prepare()
    return courses


def progressions(courses):
    """Derive follow-on courses, also crediting the components of a combined course."""
    direct = defaultdict(dict)
    conditions = {(v.id, r.variant_id): r.villkor for c in courses if c.kursplan
                  for v in c.varianter for r in c.kursplan.ger_behorighet_till if r.variant_id}
    for target in courses:
        if not target.kursplan:
            continue
        for group in target.kursplan.forkunskaper.kurser:
            for ref in group.alternativ:
                if ref.variant_id:
                    for v in target.varianter:
                        direct[ref.variant_id][v.id] = Reference(
                            variant_id=v.id, villkor=conditions.get((ref.variant_id, v.id)))
    by_id = {c.id: c for c in courses}
    result = {}
    for course in courses:
        covered = set()
        pending = list(course.komponenter)
        while pending:
            child = by_id[pending.pop()]
            covered.update(v.id for v in child.varianter)
            pending.extend(child.komponenter)
        for v in course.varianter:
            links = direct[v.id].copy()
            for vid in sorted(covered):
                for key, link in direct[vid].items():
                    links.setdefault(key, link)
            result[v.id] = [link for key, link in links.items() if key not in covered and key != v.id]
    return result

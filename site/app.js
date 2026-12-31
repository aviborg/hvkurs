import { openApplication } from "./application.js";

const byId = (id) => document.getElementById(id);
const search = byId("search");
const category = byId("category");
const region = byId("region");
const year = byId("year");
const period = byId("period");
const collator = new Intl.Collator("sv");
const calendarDate = new Intl.DateTimeFormat("sv-SE", { timeZone: "Europe/Stockholm" });
const prettyDate = new Intl.DateTimeFormat("sv-SE", {
  day: "numeric", month: "short", year: "numeric", timeZone: "UTC",
});
const swedishDate = () => calendarDate.format(new Date());
const normalized = (text) => text.normalize("NFC").toLocaleLowerCase("sv").trim().replace(/\s+/g, " ");
const compare = (a, b) => collator.compare(a.kursbenamning, b.kursbenamning);
const privacyDialog = byId("privacy-dialog");
const currentView = { name: "courses" };
let courses = [];
let sessions = [];
let coursesByCode = new Map();
let coursesByAlias = new Map();
let sessionsByCode = new Map();
let ready = false;
let visibleRoute = "";

function el(tag, value = "", css = "") {
  const node = document.createElement(tag);
  node.textContent = value;
  if (css) node.className = css;
  return node;
}

function courseLink(code, label) {
  const target = coursesByCode.get(code);
  if (!target) return document.createTextNode(label);
  const a = el("a", label);
  a.href = "#kurs/" + encodeURIComponent(code);
  return a;
}

function audienceLinks(parent, record) {
  for (const [code, audience] of Object.entries(record.malgruppsalternativ || {})) {
    const note = el("p", "Annan målgrupp · ", "meta");
    note.append(courseLink(code, audience + " · " + code));
    parent.append(note);
  }
}

function syllabusLinks(session) {
  return session.kombinerad_kurskod
    ? [session.kombinerad_kurskod, ...session.canonical_kurskoder]
    : session.canonical_kurskoder;
}

function startOf(session) {
  return [session.startdatum, ...session.delar.map((part) => part.startdatum)].filter(Boolean).sort()[0];
}

function upcoming(session, today) {
  if (session.period) return !session.installd && session.period >= today.slice(0, session.period.length);
  const last = [session.startdatum, session.slutdatum, ...session.delar.flatMap((part) => [
    part.startdatum, part.slutdatum,
  ])].filter(Boolean).sort().at(-1);
  const undatedPart = session.delar.some((part) => !part.startdatum && !part.slutdatum &&
    !(part.dagar && !part.vecka && /distans|självstudier/i.test(part.benamning)));
  return session.installd ? false : undatedPart || !last
    ? session.ar >= Number(today.slice(0, 4)) || Boolean(last && last >= today)
    : last >= today;
}

function deadline(session, today) {
  if (session.installd) return "Inställt";
  if (!session.sista_ansokningsdag) return "Ansökningsdatum saknas";
  const label = prettyDate.format(new Date(session.sista_ansokningsdag));
  return session.sista_ansokningsdag < today ? "Ansökan stängd " + label : "Ansök senast " + label;
}

function dates(item) {
  if (item.period) return item.period + " · exakta datum saknas";
  const estimated = [item, ...(item.delar || [])].some(p =>
    p.startdatum_kalla === "vecka" || p.slutdatum_kalla === "vecka");
  const weeks = item.form && item.vecka && item.startdatum && item.slutdatum ? " · v. " + item.vecka : "";
  return dateRange(item) + weeks + (estimated ? " · beräknat från kursvecka" : "");
}

function dateRange(item) {
  const format = (value) => prettyDate.format(new Date(value));
  const { startdatum, slutdatum, vecka } = item;
  if (startdatum && slutdatum && startdatum !== slutdatum) return format(startdatum) + " – " + format(slutdatum);
  if (startdatum) return format(startdatum);
  if (slutdatum) return "Till " + format(slutdatum);
  return vecka ? "Vecka " + vecka : "Datum saknas";
}

function sessionCard(session, today, showCourses = true) {
  const li = el("li", "", "entry");
  const heading = el("div");
  const registrations = [...new Set(Object.values(session.registreringskoder || {}))];
  const displayCodes = registrations.length ? registrations : session.canonical_kurskoder;
  const code = session.kombinerad_kurskod || [...new Set(displayCodes)].join(" | ");
  if (code) heading.append(el("p", code, "course-code"));
  heading.append(el("h3", session.kursbenamning));
  const where = [...new Set([session.region, session.ort, session.malgrupp].filter(Boolean))].join(" · ");
  if (where) heading.append(el("p", where, "meta"));
  if (showCourses) audienceLinks(heading, session);
  const extras = el("div", "", "right");
  let span = dates(session);
  if (session.delar.length) {
    const count = session.delar.length === 1 ? "1 kursdel" : session.delar.length + " kursdelar";
    span = session.startdatum || session.slutdatum ? count + " · " + span : count;
  }
  extras.append(el("p", span), el("p", deadline(session, today), "meta"));
  const apply = el("button", "Skapa ansökan", "report-button primary");
  apply.type = "button";
  apply.addEventListener("click", () => openApplication(session, code, dates(session)));
  extras.append(apply);
  window.catalogReview?.attach(extras, "sessions", session.session_id, session);
  li.append(heading, extras);
  const detail = el("details");
  detail.append(el("summary", "Visa detaljer"));
  if (session.needs_human_review) detail.append(el("p", "Kontrollera uppgifterna med arrangören.", "notice"));
  if (session.ansvarig_enhet) detail.append(el("p", "Arrangör: " + session.ansvarig_enhet, "meta"));
  if (session.del_av_kurs) detail.append(el("p", session.del_av_kurs));
  if (session.delar.length) {
    const parts = el("ul");
    session.delar.forEach((part, index) => {
      const scheduled = part.startdatum || part.slutdatum || part.vecka || part.period;
      parts.append(el("li", [part.benamning || "Del " + (index + 1),
        part.dagar && part.dagar + (part.dagar === 1 ? " dag" : " dagar"),
        (scheduled || !part.dagar) && dates(part)].filter(Boolean).join(" · ")));
    });
    detail.append(parts);
  }
  if (showCourses) {
    if (syllabusLinks(session).length) {
      const links = el("ul");
      for (const code of syllabusLinks(session)) {
        const item = el("li");
        item.append(courseLink(code, coursesByCode.get(code).kursbenamning));
        links.append(item);
      }
      detail.append(links);
    } else {
      detail.append(el("p", "Ingen kursplan är kopplad till det här tillfället.", "meta"));
    }
  }
  if (detail.children.length > 1) li.append(detail);
  return li;
}

function courseCard(course, today) {
  const li = el("li", "", "entry");
  const body = el("div");
  const heading = el("h3");
  heading.append(courseLink(course.canonical_kurskod, course.kursbenamning));
  body.append(el("p", course.canonical_kurskod, "course-code"), heading, el("p", course.kursgrupp, "meta"));
  if (course.malgrupp) body.append(el("p", course.malgrupp));
  const scheduled = (sessionsByCode.get(course.canonical_kurskod) || []).filter(
    (item) => matchesSchedule(item) && upcoming(item, today),
  );
  const summary = scheduled.length ? scheduled.length + " kommande" : "Inga kommande tillfällen";
  const extra = el("div", "", "right");
  extra.append(el("p", summary, "meta"));
  window.catalogReview?.attach(extra, "courses", course.canonical_kurskod, course);
  li.append(body, extra);
  return li;
}

function filterOptions(select, values, all) {
  const unique = [...new Set(values.filter(Boolean))].sort(collator.compare);
  select.replaceChildren(new Option(all, ""), ...unique.map((value) => new Option(value, value)));
}

function matchesSchedule(session) {
  return (!region.value || session.region === region.value)
    && (!year.value || String(session.ar) === year.value);
}

function matchTerms(terms, values) {
  const joined = normalized(values.filter(Boolean).join(" "));
  return terms.every((term) => joined.includes(term));
}

function renderList() {
  if (!ready) return;
  const today = swedishDate();
  const showCourses = currentView.name === "courses";
  const terms = normalized(search.value).split(" ").filter(Boolean);
  byId("courses-tab").setAttribute("aria-pressed", String(showCourses));
  byId("sessions-tab").setAttribute("aria-pressed", String(!showCourses));
  byId("period-label").hidden = showCourses;
  byId("results-heading").textContent = showCourses ? "Kurser" : "Kurstillfällen";
  const rows = showCourses ? courses.filter((course) => {
    if (category.value && course.kursgrupp !== category.value) return false;
    if ((region.value || year.value) && !(sessionsByCode.get(course.canonical_kurskod) || []).some(matchesSchedule)) return false;
    return matchTerms(terms, [course.kursbenamning, course.canonical_kurskod, course.malgrupp, ...course.alternativa_kurskoder]);
  }) : sessions.filter((session) => {
    if (!matchesSchedule(session) || (period.value === "upcoming" && !upcoming(session, today))) return false;
    const linked = syllabusLinks(session).map((code) => coursesByCode.get(code) || coursesByAlias.get(code));
    if (category.value && !linked.some((course) => course.kursgrupp === category.value)) return false;
    return matchTerms(terms, [session.kursbenamning, session.ort, session.region, session.malgrupp, ...linked.flatMap(
      (course) => [course.kursbenamning, course.canonical_kurskod, ...course.alternativa_kurskoder],
    )]);
  });
  const result = byId("results-list");
  result.replaceChildren(...rows.map((row) => showCourses ? courseCard(row, today) : sessionCard(row, today)));
  byId("status").textContent = rows.length ? rows.length + " träffar" : "Inga träffar. Prova andra filter.";
}

function listSection(parent, label, nodes) {
  if (!nodes.length) return;
  const section = el("section");
  const list = el("ul");
  for (const content of nodes) {
    const item = el("li");
    item.append(content);
    list.append(item);
  }
  section.append(el("h3", label), list);
  parent.append(section);
}

function renderDetail(code) {
  const article = byId("detail");
  const course = coursesByCode.get(code);
  const back = el("a", "← Till katalogen", "back");
  back.href = "#katalog";
  const card = el("div", "", "detail-card");
  const title = el("h2", course ? course.kursbenamning : "Kursen finns inte");
  title.tabIndex = -1;
  card.append(title);
  article.replaceChildren(back, card);
  article.hidden = false;
  byId("catalog").hidden = true;
  if (!course) {
    title.focus();
    return;
  }
  const today = swedishDate();
  card.prepend(el("p", course.canonical_kurskod + " · " + course.kursgrupp, "course-code"));
  window.catalogReview?.attach(card, "courses", course.canonical_kurskod, course);
  if (course.malgrupp) card.append(el("p", "Målgrupp · " + course.malgrupp));
  audienceLinks(card, course);
  const length = [
    course.omfattning.dagar != null ? course.omfattning.dagar + " dagar" : "",
    course.omfattning.timmar != null ? course.omfattning.timmar + " timmar" : "",
  ].filter(Boolean);
  const info = [course.kursansvarig, length.join(" / ")].filter(Boolean).join(" · ");
  if (info) card.append(el("p", info, "meta"));
  if (course.delkurser) {
    listSection(card, "Delkurser", course.delkurser.map(part =>
      courseLink(part, coursesByCode.get(part)?.kursbenamning || part)));
  }
  if (course.needs_human_review) card.append(el("p", "Kontrollera kursuppgifterna med arrangören.", "notice"));
  if (!course.har_kursplan) card.append(el("p", "Ingen kursplan finns i katalogen.", "meta"));
  if (course.syfte) {
    const purpose = el("section");
    purpose.append(el("h3", "Syfte"), el("p", course.syfte));
    card.append(purpose);
  }
  for (const [label, value] of [
    ["Kursinnehåll", course.innehall],
    ["Urval", course.urval_raw],
    ["Genomförande", course.genomforande_skola],
    ["Examination", course.examination],
    ["Slutmål", course.slutmal],
    ["Kurslitteratur", course.kurslitteratur],
    ["Övrigt", course.ovrigt],
  ]) {
    if (!value || (Array.isArray(value) && !value.length)) continue;
    const section = el("section");
    section.append(el("h3", label));
    if (Array.isArray(value)) {
      const list = el("ul");
      for (const item of value) list.append(el("li", item));
      section.append(list);
    } else {
      for (const paragraph of value.split(/\n+/).filter(Boolean)) {
        section.append(el("p", paragraph));
      }
    }
    card.append(section);
  }
  listSection(card, "Målgrupp", course.befattningstaggar.filter((tag) => tag !== course.malgrupp));
  const durationText = course.omfattning.raw_text;
  if (durationText && !course.omfattning.dagar && !course.omfattning.timmar) {
    const section = el("section");
    section.append(el("h3", "Omfattning"), el("p", durationText));
    card.append(section);
  }
  const prerequisites = course.forkunskaper.kurser.map((group) => {
    const row = el("span");
    group.alternativ.forEach((ref, index) => {
      if (index) row.append(group.typ === "OR" ? " eller " : " och ");
      row.append(courseLink(ref.canonical_kurskod, ref.kursbenamning));
    });
    return row;
  });
  listSection(card, "Förkunskapskrav", [...prerequisites, ...course.forkunskaper.ovriga_krav]);
  listSection(card, "Kurser där utbildningen kan räknas som förkunskap", course.ger_behorighet_till.map(ref => {
    const target = el("span");
    target.append(courseLink(ref.canonical_kurskod, ref.kursbenamning));
    if (ref.villkor) target.append(" – " + ref.villkor);
    return target;
  }));
  const schedule = el("section");
  schedule.append(el("h3", "Kommande kurstillfällen"));
  const rows = (sessionsByCode.get(code) || []).filter((item) => upcoming(item, today));
  if (rows.length) {
    const list = el("ul", "", "results-list");
    list.append(...rows.map((row) => sessionCard(row, today, false)));
    schedule.append(list);
  } else {
    schedule.append(el("p", "Inga kommande kurstillfällen i katalogen.", "meta"));
  }
  card.append(schedule);
  title.focus();
}

function route() {
  if (!ready) return;
  const hash = window.location.hash;
  const wasDetail = visibleRoute.startsWith("#kurs/");
  visibleRoute = hash;
  if (hash.startsWith("#kurs/")) {
    let code;
    try {
      code = decodeURIComponent(hash.slice(6));
    } catch {
      code = "";
    }
    renderDetail(code);
  } else {
    byId("catalog").hidden = false;
    byId("detail").hidden = true;
    renderList();
    if (wasDetail) byId("results").focus();
  }
}

function setView(name) {
  currentView.name = name;
  renderList();
}

byId("courses-tab").addEventListener("click", () => setView("courses"));
byId("sessions-tab").addEventListener("click", () => setView("sessions"));
byId("privacy-open").addEventListener("click", () => privacyDialog.showModal());
byId("privacy-close").addEventListener("click", () => privacyDialog.close());
byId("clear").addEventListener("click", () => {
  for (const input of [search, category, region, year]) input.value = "";
  period.value = "upcoming";
  renderList();
  search.focus();
});
document.querySelector("form").addEventListener("submit", (event) => {
  event.preventDefault();
  renderList();
});
search.addEventListener("input", renderList);
for (const select of [category, region, year, period]) select.addEventListener("change", renderList);
window.addEventListener("hashchange", route);

try {
  const response = await fetch("./catalog.json");
  if (!response.ok) throw new Error("HTTP " + response.status);
  const catalog = await response.json();
  courses = catalog.courses.sort(compare);
  sessions = catalog.sessions.sort((a, b) => (startOf(a) || a.ar + "-99").localeCompare(startOf(b) || b.ar + "-99") || compare(a, b));
  coursesByCode = new Map(courses.map((course) => [course.canonical_kurskod, course]));
  coursesByAlias = new Map(courses.flatMap((course) =>
    course.alternativa_kurskoder.map((code) => [code, course])));
  for (const session of sessions) {
    for (const code of syllabusLinks(session)) {
      if (!sessionsByCode.has(code)) sessionsByCode.set(code, []);
      sessionsByCode.get(code).push(session);
    }
  }
  filterOptions(category, courses.map((c) => c.kursgrupp), "Alla kursgrupper");
  filterOptions(region, sessions.map((s) => s.region), "Alla regioner");
  filterOptions(year, sessions.map((s) => String(s.ar)), "Alla år");
  ready = true;
  route();
} catch (error) {
  byId("status").textContent = "Katalogen kunde inte läsas in. Ladda om sidan för att försöka igen.";
  console.error(error);
}


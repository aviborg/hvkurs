import { applicationData, courseData, fillApplication, PdfFieldError, personFilename, validDate, week } from "./blankett.js";

const key = "hvkurs.persondata.v1";
const dialog = document.querySelector("#application");
const form = dialog.querySelector("form");
const submit = form.querySelector("[type=submit]");
const personal = form.querySelector("#personal-fields");
const status = form.querySelector("#application-status");
const dataStatus = form.querySelector("#data-status");
const file = form.querySelector("#data-file");
const declaration = form.querySelector("#declaration");
const sessionFields = form.querySelector("#session-fields");
// Ignore pending reads and downloads after closing or clearing the dialog.
let revision = 0;
let activeSession;

function append(parent, tag, text = "") {
  const node = document.createElement(tag);
  node.textContent = text;
  parent.append(node);
  return node;
}

function grid(parent) {
  const node = append(parent, "div");
  node.className = "data-grid";
  return node;
}

function field(parent, name, title = name, autocomplete = "off", type = "text") {
  const label = append(parent, "label", title);
  const input = document.createElement("input");
  input.type = type;
  input.name = name;
  input.autocomplete = autocomplete;
  input.maxLength = 150;
  if (type === "checkbox") label.prepend(input);
  else label.append(input);
  return input;
}

function dateField(parent, name, title, yearOnly = false) {
  const input = field(parent, name, title);
  input.dataset.format = yearOnly ? "YYYY" : "YYYY-MM-DD, YYYY-MM eller YYYY";
  input.placeholder = input.dataset.format;
  if (yearOnly) input.inputMode = "numeric";
  return input;
}

function fieldLabel(name) {
  const input = form.elements[name];
  const sectionName = input.closest("details")?.querySelector("summary").textContent
    || (personal.contains(input) ? "Personuppgifter" : sessionFields.contains(input) ? "Sökt kurs" : "");
  const label = input.labels[0].textContent.trim();
  return [sectionName !== label && sectionName, input.dataset.skill, label].filter(Boolean).join("/");
}

const fieldError = document.createElement("span");
fieldError.id = "application-error";
fieldError.setAttribute("role", "alert");

function clearFieldError() {
  const input = fieldError.previousElementSibling;
  if (!input) return;
  input.removeAttribute("aria-invalid");
  input.removeAttribute("aria-describedby");
  fieldError.remove();
  status.textContent = "";
}

form.addEventListener("input", clearFieldError);
form.addEventListener("reset", clearFieldError);

function showFieldError(input, message) {
  clearFieldError();
  const details = input.closest("details");
  if (details) details.open = true;
  status.textContent = message;
  fieldError.textContent = message;
  input.after(fieldError);
  input.setAttribute("aria-invalid", "true");
  input.setAttribute("aria-describedby", fieldError.id);
  input.focus();
}

function validateDates(container) {
  clearFieldError();
  for (const input of container.querySelectorAll("[data-format]")) {
    const format = input.dataset.format;
    if (!validDate(input.value.trim(), format === "YYYY")) {
      showFieldError(input, fieldLabel(input.name) + ". Ange ett giltigt " +
        (format === "YYYY" ? "år" : "datum") + " i formatet " + format + ".");
      return false;
    }
  }
  return true;
}

function section(title) {
  const details = append(personal, "details");
  append(details, "summary", title);
  return details;
}

function checks(parent, start, names) {
  const row = append(parent, "div");
  row.className = "checks";
  names.forEach((name, i) => field(row, "Kryssruta " + (start + i), name, "off", "checkbox"));
  return row;
}

const course = form.querySelector("#course-fields");
field(course, "Sökt kurs");
field(course, "Kurskod prio", "Kurskod i PRIO");
const startDate = dateField(course, "Kursdatum start", "Startdatum");
const endDate = dateField(course, "Kursdatum stopp", "Slutdatum");
const startWeek = field(course, "Kursvecka start 1", "Startvecka (YWW)");
const endWeek = field(course, "Kursdatum stopp 1", "Slutvecka (YWW)");
for (const [date, input] of [[startDate, startWeek], [endDate, endWeek]]) {
  input.inputMode = "numeric";
  input.pattern = "[0-9](0[1-9]|[1-4][0-9]|5[0-3])";
  input.title = "Ange årets sista siffra och två siffror för vecka, till exempel 714.";
  date.onchange = () => { input.value = week(date.value.trim()); };
}

const contact = grid(personal);
field(contact, "Förnamn", "Förnamn", "given-name");
field(contact, "Efternamn", "Efternamn", "family-name");
field(contact, "Personnummer");
field(contact, "Adress", "Adress", "address-line1");
field(contact, "Postnummer", "Postnummer", "postal-code");
field(contact, "Stad", "Stad", "address-level2");
field(contact, "Epost", "E-post", "email", "email");
field(contact, "Mobil", "Mobil", "tel", "tel");

const extra = section("Specialkost, allergier och körkort");
checks(extra, 2, ["Laktos", "Gluten", "Vegetarisk", "Ej fläsk"]);
field(extra, "Alleriger", "Allergier");
append(extra, "h4", "Körkort");
checks(extra, 6, ["A", "B", "C", "C1", "D", "BE", "CE"]);

const basic = section("Militär grundutbildning");
const training = checks(basic, 13, ["GU", "GMU", "GU-F"]);
field(training, "Kryssruta 15-2", "FMU", "off", "checkbox");
checks(basic, 16, ["Kombatant", "Icke kombatant"]);
const unit = grid(basic);
field(unit, "Förband");
field(unit, "Befattning");
dateField(unit, "År 1", "År", true);

const officers = section("Militär befälsutbildning");
checks(officers, 18, ["GB", "PB", "KB", "OF/K", "OF/T", "SO/K", "SO/T", "KMU"]);
const command = grid(officers);
field(command, "Förband 1", "Förband");
field(command, "Befattning 1", "Befattning");
dateField(command, "År 2", "År", true);
field(command, "Grad");

const guard = grid(section("Hemvärnet"));
field(guard, "Nuvarande befattning");
field(guard, "Grad HV", "Grad");
dateField(guard, "Förordnad år", "Förordnad år", true);
field(guard, "Nuvarande förband");
field(guard, "Avses tillträda i befattning");
dateField(guard, "Tillträdes år", "Tillträdesår", true);
field(guard, "MR grupp eller motsvarande");
field(guard, "Passnummer", "Passnummer för utländska kurser");
field(guard, "Anställningnummer", "Anställningsnummer i PRIO");

function qualifications(title, names, first, prefix, label) {
  const group = section(title);
  names.forEach((name, index) => {
    const row = grid(group);
    // The final skill is 71 in the PDF. Checkbox 70 is the health declaration.
    const number = first + index;
    field(row, "Kryssruta " + (number === 69 ? 71 : number), name, "off", "checkbox");
    const date = dateField(row, prefix + (index + 1), label, label === "År");
    date.dataset.skill = name;
    date.setAttribute("aria-label", label + " för " + name);
  });
}
qualifications("Vapenfärdigheter", ["AK", "Pistol", "KSP", "GRG"], 26, "Vapen år ", "År");
checks(section("Förarbevis"), 30, ["PB/Llb", "Minibuss", "PB8", "Lptgb", "Tptgb", "Tlb", "Tgb 30/40", "Bv206/208", "1000p", "ADR"]);
qualifications("Övriga färdigheter", [
  "Gk Stab", "Skyddsvakt", "TOS", "Instruktörskurs 1", "Instruktörskurs 2",
  "Gruppchefskurs 1", "Gruppchefskurs 2", "Gruppchefskurs 3", "Gruppchefskurs X",
  "Plutonchefskurs 1", "Plutonchefskurs 2", "Plutonchefskurs 3",
  "Kompanichefskurs 1", "Kompanichefskurs 2", "Kompanichefskurs 3",
  "Bataljonschefskurs 1", "Bataljonschefskurs 2", "Bataljonschefskurs 3",
  "Kompanistridskurs", "Bataljonsstridskurs", "Stabschef", "Nordisk chefskurs",
  "Kvartermästarkurs 1", "Kvartermästarkurs 2", "Bataljonskvartermästare",
  "Chef Stab och Tross", "UGL", "Utvecklande ledarskap UL", "Indirekt ledarskap IL",
  "Ledarskap och självkännedom",
], 40, "Övriga färdigheter datum ", "Datum");

function values(container) {
  return Object.fromEntries([...container.querySelectorAll("input[name], textarea[name]")].map(input =>
    [input.name, input.type === "checkbox" ? input.checked : input.value.trim()]));
}

function restore(json) {
  const { version, persondata } = JSON.parse(json);
  const schema = values(personal);
  if (version !== 1 || !persondata || typeof persondata !== "object" ||
      !Object.keys(persondata).length || Object.entries(persondata).some(([name, value]) =>
        !Object.hasOwn(schema, name) || typeof value !== typeof schema[name] || value.length > 150)) {
    throw new Error("Ogiltig persondata");
  }
  setPersonalData(persondata);
}

function setPersonalData(persondata) {
  clearFieldError();
  for (const input of personal.querySelectorAll("input")) {
    if (input.type === "checkbox") input.checked = persondata[input.name] ?? false;
    else input.value = persondata[input.name] ?? "";
  }
}

function download(filename, type, content) {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([content], { type }));
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 60000);
}

export function openApplication(session, code, dates) {
  form.reset();
  activeSession = session;
  status.textContent = dataStatus.textContent = "";
  try {
    const saved = localStorage.getItem(key);
    if (saved) restore(saved);
  } catch {
    dataStatus.textContent = "Kunde inte läsa sparade persondata. Du kan läsa in en JSON-fil.";
  }
  const applying = Boolean(session);
  declaration.hidden = sessionFields.hidden = !applying;
  form.elements["Kryssruta 70"].required = applying;
  dialog.querySelector("h2").textContent = applying ? "Skapa ansökan" : "Persondata";
  submit.textContent = applying ? "Skapa blankett" : "Spara i webbläsaren";
  if (applying) {
    form.querySelector("#session-summary").textContent = [session.kursbenamning, session.ort, session.ansvarig_enhet, dates].filter(Boolean).join(" · ");
    for (const [name, value] of Object.entries(courseData(session, code))) form.elements[name].value = value;
  }
  dialog.showModal();
  dialog.scrollTop = 0;
}

document.querySelector("#person-open").onclick = () => openApplication();
dialog.querySelector("#application-close").onclick = () => dialog.close();
dialog.onclose = () => {
  revision++;
  submit.disabled = false;
  form.reset();
  for (const details of personal.querySelectorAll("details")) details.open = false;
};
form.querySelector("#clear-data").onclick = () => {
  revision++;
  submit.disabled = false;
  setPersonalData({});
  status.textContent = "";
  try {
    localStorage.removeItem(key);
    dataStatus.textContent = "Persondata har rensats.";
  } catch {
    dataStatus.textContent = "Kunde inte rensa webbläsarens lagring.";
  }
};
form.querySelector("#load-data").onclick = () => file.click();
file.onchange = async () => {
  const selected = file.files[0];
  if (!selected) return;
  file.value = "";
  const current = revision;
  try {
    if (selected.size > 100000) throw new Error();
    const json = await selected.text();
    if (!dialog.open || current !== revision) return;
    restore(json);
    status.textContent = "";
    dataStatus.textContent = "Persondata inlästa. Kontrollera uppgifterna innan du sparar.";
  } catch {
    dataStatus.textContent = "Kunde inte läsa filen. Välj en JSON-fil från Persondata.";
  }
};
function serialize() {
  return JSON.stringify({ version: 1, persondata: values(personal) }, null, 2);
}
form.querySelector("#export-data").onclick = () => {
  if (validateDates(personal)) download(personFilename(values(personal)), "application/json", serialize());
};

form.onsubmit = async event => {
  event.preventDefault();
  const applying = !sessionFields.hidden;
  if (!validateDates(applying ? form : personal)) return;
  const save = !applying || form.querySelector("#remember-data").checked;
  const json = serialize();
  status.textContent = "";
  if (applying) {
    const current = revision;
    const { pdfName, fields } = applicationData(activeSession, values(form));
    submit.disabled = true;
    status.textContent = "Skapar blankett…";
    try {
      const response = await fetch("./kursansokan.pdf");
      if (!response.ok) throw new Error();
      const today = new Intl.DateTimeFormat("sv-SE", { timeZone: "Europe/Stockholm" }).format(new Date());
      const pdf = await fillApplication(await response.arrayBuffer(), fields, today, fieldLabel);
      if (!dialog.open || current !== revision) return;
      download(pdfName, "application/pdf", pdf);
      status.textContent = "Blanketten har skapats, du måste själv skicka in den. ";
    } catch (error) {
      if (current !== revision) return;
      if (error instanceof PdfFieldError) showFieldError(form.elements[error.field], error.message);
      else status.textContent = "Blanketten kunde inte skapas. Försök igen.";
      return;
    } finally {
      if (current === revision) submit.disabled = false;
    }
  }
  if (save) {
    try {
      localStorage.setItem(key, json);
      status.textContent += "Persondata har sparats i webbläsaren.";
    } catch {
      status.textContent += "Kunde inte spara i webbläsaren. Du kan spara som JSON.";
    }
  }
};

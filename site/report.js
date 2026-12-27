import { LIMITS, cleanReport, issueFor } from "./issue.js";

// Both values are public. See worker/README.md. While either is empty, reports open as a
// prefilled GitHub issue, which requires the visitor to have an account.
const ENDPOINT = "https://hvkurs-report.aviborg.workers.dev/";
const TURNSTILE_SITE_KEY = "0x4AAAAAAHEcP9reFDCuY_Zi";

const NEW_ISSUE = "https://github.com/aviborg/hvkurs/issues/new";
const TURNSTILE = "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit";
// The course and session fields match FIELDS in scripts/preview_marks.py.
const FIELDS = {
  courses: ["Kursgrupp", "Kursnamn", "Kurskod", "Förkunskapskrav", "Omfattning",
    "Kursplan", "Kurslitteratur", "Målgrupp", "Kopplade tillfällen", "Övrigt"],
  sessions: ["Datum", "Kursdelar", "Ansökan", "Plats", "Arrangör", "Målgrupp",
    "Kurskoppling", "Dubblett", "Inställt", "Övrigt"],
  general: ["Sökning och filter", "Visning och layout", "Länkar", "Saknad kurs", "Tillgänglighet", "Övrigt"],
};
const direct = Boolean(ENDPOINT && TURNSTILE_SITE_KEY);
let dialog;
let widget;
let token = "";
let turnstileScript;

function make(tag, text = "", css = "") {
  const node = document.createElement(tag);
  node.textContent = text;
  if (css) node.className = css;
  return node;
}

function button(label, onClick, css = "") {
  const node = make("button", label, "report-button " + css);
  node.type = "button";
  if (onClick) node.addEventListener("click", onClick);
  return node;
}

function subjectOf(kind, key, record) {
  const dates = [...new Set([record.startdatum, record.slutdatum].filter(Boolean))].join(" – ");
  const context = kind === "courses" ? [key, record.kursgrupp, record.malgrupp]
    : [dates || record.period || record.ar, record.region, record.ort, record.malgrupp,
      record.canonical_kurskoder.join(" | ")];
  return {
    kind, key, title: record.kursbenamning.slice(0, LIMITS.title),
    context: context.filter(Boolean).join(" · ").slice(0, LIMITS.context),
  };
}

function prefilledIssue(report) {
  const siteUrl = location.origin + location.pathname;
  const { title, body } = issueFor(report, siteUrl);
  const url = NEW_ISSUE + "?" + new URLSearchParams({ title, body });
  // GitHub rejects long addresses. The visitor can then copy the text from the dialog.
  return url.length < 7500 ? url : NEW_ISSUE + "?" + new URLSearchParams({ title });
}

function loadTurnstile() {
  turnstileScript ||= new Promise((resolve, reject) => {
    const script = make("script");
    script.src = TURNSTILE;
    script.onload = resolve;
    script.onerror = () => {
      turnstileScript = undefined;
      script.remove();
      reject(new Error("Kontrollen mot skräppost kunde inte läsas in."));
    };
    document.head.append(script);
  });
  return turnstileScript;
}

function removeWidget() {
  if (widget !== undefined) window.turnstile.remove(widget);
  widget = undefined;
  token = "";
}

function show(title) {
  removeWidget();
  if (!dialog) {
    dialog = make("dialog", "", "report-dialog");
    dialog.setAttribute("aria-labelledby", "report-heading");
    dialog.addEventListener("close", () => {
      removeWidget();
      dialog.replaceChildren();
    });
    document.body.append(dialog);
  }
  const heading = make("h2", title);
  heading.id = "report-heading";
  heading.tabIndex = -1;
  const head = make("div", "", "report-row");
  head.append(heading, button("Stäng", () => dialog.close()));
  dialog.replaceChildren(head);
  if (!dialog.open) dialog.showModal();
  return heading;
}

function control(form, label, name, node, required = false) {
  const wrapper = make("label", label);
  node.name = name;
  node.required = required;
  if (node.tagName !== "SELECT") node.maxLength = LIMITS[name];
  wrapper.append(node);
  form.append(wrapper);
  return node;
}

function textarea(rows, placeholder = "") {
  const node = make("textarea");
  node.rows = rows;
  node.placeholder = placeholder;
  return node;
}

function showSent(url) {
  const heading = show("Tack för din rapport!");
  const link = make("a", "Följ ärendet på GitHub ↗");
  link.href = url;
  link.target = "_blank";
  link.rel = "noopener";
  dialog.append(make("p", "Rapporten är skickad."), link);
  heading.focus();
}

function open(subject) {
  const general = subject.kind === "general";
  show(general ? "Rapportera fel på webbplatsen" : "Markera fel");
  if (!general) dialog.append(make("strong", subject.title), make("p", subject.context, "meta"));
  const form = make("form");
  const field = make("select");
  field.add(new Option("Välj", ""));
  for (const name of FIELDS[subject.kind]) field.add(new Option(name, name));
  control(form, "Vad är fel?", "field", field, true);
  control(form, "Beskriv felet", "comment", textarea(4), true);
  control(form, general ? "Vad förväntade du dig? (valfritt)" : "Vad bör det stå i stället? (valfritt)",
    "correction", textarea(2));
  if (!general) control(form, "Källa (valfritt)", "source", textarea(1, "Till exempel länk eller dokument och sida"));
  form.append(make("p", "Rapporten blir offentlig på GitHub. Skriv inga personuppgifter eller annat som inte får publiceras.", "notice"));
  if (!direct) form.append(make("p", "Du skickar rapporten på GitHub i nästa steg. Det kräver ett GitHub-konto.", "meta"));
  const check = make("div", "", "report-check");
  const message = make("p", "", "report-error");
  message.setAttribute("role", "alert");
  const submit = button(direct ? "Skicka rapport" : "Fortsätt till GitHub", null, "primary");
  submit.type = "submit";
  const actions = make("div", "", "report-row");
  actions.append(button("Avbryt", () => dialog.close()), submit);
  form.append(check, message, actions);
  dialog.append(form);
  field.focus();

  const read = () => cleanReport({ ...subject, ...Object.fromEntries(new FormData(form)) });
  function fail(text) {
    message.textContent = text + " ";
    const report = read();
    if (!report) return;
    const link = make("a", "Rapportera via GitHub i stället (kräver konto) ↗");
    link.href = prefilledIssue(report);
    link.target = "_blank";
    link.rel = "noopener";
    message.append(link);
  }

  if (direct) {
    loadTurnstile().then(() => {
      if (!form.isConnected) return;
      widget = window.turnstile.render(check, {
        sitekey: TURNSTILE_SITE_KEY, language: "sv",
        // The flexible widget needs at least 300 pixels.
        size: check.clientWidth < 300 ? "compact" : "flexible",
        callback: (value) => { token = value; message.textContent = ""; },
        "expired-callback": () => { token = ""; },
        "error-callback": () => {
          token = "";
          fail("Kontrollen mot skräppost misslyckades.");
          return true;
        },
      });
    }).catch((error) => { if (form.isConnected) fail(error.message); });
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const report = read();
    if (!report) {
      message.textContent = "Välj vad som är fel och beskriv felet.";
      return;
    }
    if (!direct) {
      window.open(prefilledIssue(report), "_blank", "noopener");
      return;
    }
    if (!token) {
      fail("Kontrollen mot skräppost är inte klar. Vänta några sekunder och försök igen.");
      return;
    }
    submit.disabled = true;
    submit.textContent = "Skickar…";
    message.textContent = "";
    try {
      const response = await fetch(ENDPOINT, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...report, token }), signal: AbortSignal.timeout(20000),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error);
      if (form.isConnected) showSent(result.url);
    } catch (error) {
      console.error(error);
      if (!form.isConnected) return;
      // Error is our own Swedish message from the Worker. Network errors have other types.
      const known = error.constructor === Error && error.message;
      fail(known || "Rapporten kunde inte skickas. Försök igen om en stund.");
      // A token is only valid once.
      token = "";
      if (widget !== undefined) window.turnstile.reset(widget);
    } finally {
      submit.disabled = false;
      submit.textContent = "Skicka rapport";
    }
  });
}

// The local review server supplies its own private marks through the same hook.
if (!window.catalogReview) {
  window.catalogReview = {
    attach(parent, kind, key, record) {
      const actions = make("div", "", "report-actions");
      const mark = button("Markera fel", () => open(subjectOf(kind, key, record)), "report-mark");
      mark.setAttribute("aria-label", "Markera fel i " + record.kursbenamning);
      actions.append(mark);
      // The caller is still filling the card. Wait so that the button ends up last.
      queueMicrotask(() => parent.append(actions));
    },
  };
  const general = document.getElementById("report-general");
  general.addEventListener("click", () => open({ kind: "general" }));
  general.hidden = false;
}

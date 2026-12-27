// Builds the public GitHub issue. Shared by the website (prefilled link) and the
// report Worker, so redeploy the Worker after changing this file.
export const LIMITS = {
  kind: 20, key: 200, title: 200, context: 400, field: 60,
  comment: 2000, correction: 1000, source: 500,
};
const REQUIRED = { general: ["field", "comment"], courses: ["key", "title", "field", "comment"] };
REQUIRED.sessions = REQUIRED.courses;

/** Return a copy with only known, printable text fields, or null if the report is invalid. */
export function cleanReport(input) {
  if (!input || typeof input !== "object" || !Object.hasOwn(REQUIRED, input.kind)) return null;
  const report = {};
  for (const [name, limit] of Object.entries(LIMITS)) {
    const value = input[name] ?? "";
    if (typeof value !== "string") return null;
    // Drop control, invisible and unpaired surrogate characters. Keep line breaks in long text.
    report[name] = value.normalize("NFC").replace(/\r\n?/g, "\n")
      .replace(/[^\P{C}\n]/gu, "").trim();
    if (report[name].length > limit) return null;
    if (!["comment", "correction", "source"].includes(name)) report[name] = report[name].replace(/\s+/g, " ");
  }
  return REQUIRED[report.kind].every((name) => report[name]) ? report : null;
}

// A code block disables mentions, issue references, links, images and HTML on GitHub.
function block(text) {
  if (!text) return "Inte angivet.";
  const longest = Math.max(0, ...(text.match(/`+/g) || []).map((run) => run.length));
  const fence = "`".repeat(Math.max(3, longest + 1));
  const wrapped = text.split("\n")
    .map((line) => line.replace(/(.{1,88})(?:\s+|$)/gu, "$1\n").trimEnd()).join("\n");
  return `${fence}text\n${wrapped}\n${fence}`;
}

/** Follows .github/ISSUE_TEMPLATE/fel_i_kursinnehall.md. Expects a report from cleanReport. */
export function issueFor(report, siteUrl) {
  const plainTitle = (text) => text.replace(/@/g, "(at)").replace(/`/g, "'");
  if (report.kind === "general") {
    return {
      title: plainTitle(`Fel på kursportalen: ${report.field}`),
      body: ["## Vad har hänt?", block(report.comment),
        "## Förväntat resultat", block(report.correction)].join("\n\n"),
    };
  }
  const link = report.kind === "courses" ? [`<${siteUrl}#kurs/${encodeURIComponent(report.key)}>`] : [];
  const subject = [report.title, report.context, `ID: ${report.key}`].filter(Boolean).join("\n");
  return {
    title: plainTitle(`Fel i kursinnehåll: ${report.title} – ${report.field}`),
    body: [
      "## Vilken kurs gäller det?", block(subject), ...link,
      "## Felaktig uppgift", block(`${report.field}\n\n${report.comment}`),
      "## Korrekt uppgift", block(report.correction),
      "## Källa", block(report.source),
    ].join("\n\n"),
  };
}

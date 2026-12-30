export function validDate(value, yearOnly = false) {
  if (!value) return true;
  if (!/^\d{4}(-\d{2}(-\d{2})?)?$/.test(value) || value.startsWith("0000")) return false;
  if (yearOnly) return value.length === 4;
  const [year, month = "01", day = "01"] = value.split("-");
  const full = [year, month, day].join("-");
  const date = new Date(full + "T00:00:00Z");
  return Number.isFinite(date.getTime()) && date.toISOString().startsWith(full);
}

export function week(date, fallback = "", year) {
  if (!date) {
    if (!fallback || fallback.length === 3 || !year) return fallback;
    return String(year % 10) + fallback.padStart(2, "0");
  }
  if (date.length !== 10 || !validDate(date)) return "";
  const day = new Date(date);
  // Thursday determines the ISO week-year, even across New Year.
  day.setUTCDate(day.getUTCDate() + 4 - (day.getUTCDay() || 7));
  const isoYear = day.getUTCFullYear();
  const number = Math.ceil(((day - Date.UTC(isoYear, 0, 1)) / 86400000 + 1) / 7);
  return String(isoYear % 10) + String(number).padStart(2, "0");
}

// Catalog text can wrap across lines in the source PDF, including after a slash.
function singleLine(text) {
  return (text || "").replace(/\/\s*[\r\n]\s*/g, "/").replace(/\s+/g, " ").trim();
}

// Keys use the original AcroForm field names, including the template's spelling.
export function courseData(session, code) {
  const { startdatum, slutdatum, vecka } = session;
  const weeks = String(vecka || "").match(/\d+/g) || [];
  // The catalog uses an internal course ID for linking when no PRIO code exists.
  const codes = singleLine(code).split("|").map(part => part.trim())
    .filter(part => !/^c_[0-9a-f]{32}$/i.test(part));
  return {
    "Sökt kurs": singleLine(session.kursbenamning),
    "Kurskod prio": codes.join(" | "),
    "Kursdatum start": startdatum || "",
    "Kursdatum stopp": slutdatum || "",
    "Kursvecka start 1": week(startdatum, weeks[0], session.ar),
    "Kursdatum stopp 1": week(slutdatum, weeks.at(-1), session.ar),
  };
}

function filename(...parts) {
  return parts.filter(Boolean).join("_").replace(/[\s<>:"/\\|?*\x00-\x1f]+/g, "_");
}

export function personFilename(data) {
  return filename("persondata", data.Förnamn, data.Efternamn) + ".json";
}

export function applicationData(session, data) {
  const name = singleLine(data["Sökt kurs"]);
  const unit = singleLine(session.ansvarig_enhet);
  const start = data["Kursvecka start 1"];
  const codes = data["Kurskod prio"].split("|").map(code => code.trim()).filter(Boolean);
  return {
    pdfName: filename(start && "v" + start, name, unit, data.Förnamn, data.Efternamn) + ".pdf",
    fields: {
      ...data,
      "Sökt kurs": [name, singleLine(session.ort), unit].filter(Boolean).join(", "),
      // Give a pair one line each. Let longer lists share lines in the narrow field.
      "Kurskod prio": codes.join(codes.length === 2 ? "\n" : " "),
    },
  };
}

export class PdfFieldError extends Error {
  constructor(name, label, tooLong) {
    super(tooLong
      ? "För lång text för blanketten. Förkorta fältet " + label + "."
      : "Blanketten stöder inte alla tecken i " + label + ".");
    this.field = name;
  }
}

export async function fillApplication(template, values, today, fieldLabel = name => name) {
  const { PDFDocument, StandardFonts, layoutMultilineText } = await import("./pdf-lib.min.js");
  const pdf = await PDFDocument.load(template);
  const form = pdf.getForm();
  const font = await pdf.embedFont(StandardFonts.Helvetica);
  for (const [name, value] of Object.entries(values)) {
    if (!value) continue;
    if (value === true) {
      form.getCheckBox(name).check();
      continue;
    }
    const field = form.getTextField(name);
    const { width, height } = field.acroField.getWidgets()[0].getRectangle();
    const available = width - 4;
    const minSize = name === "Kurskod prio" ? 4.5 : 5;
    let size = 10;
    try {
      if ((name === "Sökt kurs" || name === "Kurskod prio") &&
          (value.includes("\n") || font.widthOfTextAtSize(value, 6) > available)) {
        field.enableMultiline();
      }
      if (field.isMultiline()) {
        // Use the same wrapping as pdf-lib's appearance generator.
        const bounds = { x: 0, y: 0, width: available, height: height - 2 };
        for (size = 8; size >= minSize; size -= 0.5) {
          const { lines, lineHeight } = layoutMultilineText(value, {
            alignment: field.getAlignment(), fontSize: size, font, bounds,
          });
          if (lines.length * lineHeight + size * 0.2 <= bounds.height &&
              lines.every(line => line.width <= available)) break;
        }
      } else {
        size = Math.min(size, available / font.widthOfTextAtSize(value, 1));
      }
      if (size < minSize) throw new RangeError();
    } catch (error) {
      throw new PdfFieldError(name, fieldLabel(name), error instanceof RangeError);
    }
    field.setText(value);
    field.setFontSize(size);
    field.updateAppearances(font);
  }
  // The printed date label has no corresponding form field.
  pdf.getPage(0).drawText(today, { x: 498, y: 765, size: 9, font });
  return pdf.save();
}

import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { applicationData, courseData, fillApplication, personFilename, validDate, week } from "../site/blankett.js";
import { PDFDocument } from "../site/pdf-lib.min.js";

const template = readFileSync(new URL("../site/kursansokan.pdf", import.meta.url));

test("dates allow partial precision and validate calendar days", () => {
  for (const value of ["", "2024", "2024-02", "2024-02-29", "2000-02-29"]) {
    assert.ok(validDate(value), value);
    assert.equal(validDate(value, true), value.length <= 4, value);
  }
  for (const value of ["0000", "24", "20240", "2024-1", "2024-00", "2024-13", "2024/01/01",
    "2023-02-29", "1900-02-29", "2024-04-31", "2024-02-00", "2024-02-3"]) {
    assert.equal(validDate(value), false, value);
    assert.equal(validDate(value, true), false, value);
  }
  assert.equal(week("2024-02"), "");
  assert.equal(week("2024"), "");
});

test("session dates use ISO weeks across New Year", () => {
  const values = courseData({
    kursbenamning: "Övning", startdatum: "2027-01-01", slutdatum: "2027-01-04",
  }, "HV123");
  assert.equal(values["Kursvecka start 1"], "653");
  assert.equal(values["Kursdatum stopp 1"], "701");
  const undated = courseData({ vecka: "12–14", ar: 2027 }, "");
  assert.equal(undated["Kursdatum start"], "");
  assert.equal(undated["Kursvecka start 1"], "712");
  assert.equal(undated["Kursdatum stopp 1"], "714");
  assert.equal(courseData({ vecka: "704" }, "")["Kursvecka start 1"], "704");
});

test("filenames and combined courses preserve the applicant's notes", async () => {
  const session = {
    kursbenamning: "Gruppchefskurs 1", ort: "Åmål", ansvarig_enhet: "BLG",
    startdatum: "2027-04-05", slutdatum: "2027-04-16",
  };
  const data = {
    ...courseData(session, "MAHFÖ2111564 | MAHFÖ2111565 | MAHFÖ2111566"),
    Förnamn: "Andreas", Efternamn: "Viborg", Övrigt: "Egen anteckning",
  };
  const { pdfName, fields } = applicationData(session, data);
  assert.equal(pdfName, "v714_Gruppchefskurs_1_BLG_Andreas_Viborg.pdf");
  assert.equal(personFilename(data), "persondata_Andreas_Viborg.json");
  const pdf = await PDFDocument.load(await fillApplication(template, fields, "2027-01-01"));
  const text = name => pdf.getForm().getTextField(name).getText();
  assert.equal(text("Sökt kurs"), "Gruppchefskurs 1, Åmål, BLG");
  assert.equal(text("Kurskod prio"), "MAHFÖ2111564 MAHFÖ2111565 MAHFÖ2111566");
  assert.ok(pdf.getForm().getTextField("Kurskod prio").isMultiline());
  assert.equal(text("Övrigt"), "Egen anteckning");
  assert.equal(text("Kursvecka start 1"), "714");
  assert.equal(text("Kursdatum stopp 1"), "715");
});

test("two PRIO codes appear on separate lines and leave blank notes empty", async () => {
  const { fields } = applicationData({}, { ...courseData({}, "HV123 | HV234"), Övrigt: "" });
  const pdf = await PDFDocument.load(await fillApplication(template, fields, "2027-01-01"));
  const form = pdf.getForm();
  const codes = form.getTextField("Kurskod prio");
  assert.equal(codes.getText(), "HV123\nHV234");
  assert.ok(codes.isMultiline());
  assert.equal(form.getTextField("Övrigt").getText(), undefined);
});

test("wrapped catalog locations fit the course field without losing Swedish letters", async () => {
  const session = {
    kursbenamning: "Instruktörskurs SäkR avlyst terräng",
    ort: "Revingehed/\nRinkaby", ansvarig_enhet: "SSK",
  };
  const { fields } = applicationData(session, courseData(session, "MAHFÖ2111564"));
  const pdf = await PDFDocument.load(await fillApplication(template, fields, "2026-12-30"));
  assert.equal(pdf.getForm().getTextField("Sökt kurs").getText(),
    "Instruktörskurs SäkR avlyst terräng, Revingehed/Rinkaby, SSK");
});

test("omit catalog IDs and wrap long PRIO codes without truncating them", async () => {
  const internal = "c_" + "a".repeat(32);
  assert.equal(courseData({}, internal)["Kurskod prio"], "");
  assert.equal(courseData({}, internal + " | HV123")["Kurskod prio"], "HV123");
  const code = "FÖRBANDSPLATS NY HEMVÄRNET";
  const pdf = await PDFDocument.load(await fillApplication(template, courseData({}, code), "2026-12-30"));
  const field = pdf.getForm().getTextField("Kurskod prio");
  assert.equal(field.getText(), code);
  assert.ok(field.isMultiline());
});

test("download preserves editable Swedish text, skills and reviewer fields", async () => {
  const data = {
    ...courseData({ kursbenamning: "Övning", startdatum: "2031-02-01", slutdatum: "2031-02-05" }, "HV123"),
    Förnamn: "Åsa", "Kryssruta 15-2": true, "Kryssruta 71": true, "Kryssruta 70": false,
    "Övriga färdigheter datum 30": "2025-01-05", Övrigt: "Första raden\nAndra raden",
  };
  const pdf = await PDFDocument.load(await fillApplication(template, data, "2030-10-01"));
  assert.equal(pdf.getPageCount(), 2);
  const form = pdf.getForm();
  assert.equal(form.getFields().length, 144);
  for (const [name, value] of Object.entries(data)) {
    const actual = typeof value === "boolean" ? form.getCheckBox(name).isChecked() : form.getTextField(name).getText();
    assert.equal(actual, value, name);
  }
  assert.equal(form.getTextField("Namn sid2 1").getText(), undefined);
});

test("report unsupported text instead of silently clipping it", async () => {
  await assert.rejects(fillApplication(template, { "År 1": "123456789012345" }, "2027-01-01",
    () => "Militär grundutbildning/År"), {
    field: "År 1", message: "För lång text för blanketten. Förkorta fältet Militär grundutbildning/År.",
  });
  await assert.rejects(fillApplication(template, { Förnamn: "A".repeat(150) }), /För lång text/);
  await assert.rejects(fillApplication(template, { Övrigt: "🙂" }), /stöder inte/);
});

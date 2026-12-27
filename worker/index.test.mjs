import assert from "node:assert/strict";
import { createVerify, generateKeyPairSync } from "node:crypto";
import { afterEach, test } from "node:test";
import worker from "./index.mjs";
import { cleanReport, issueFor } from "../site/issue.js";

const SITE = "https://example.test/kurser/";
const { privateKey, publicKey } = generateKeyPairSync("rsa", { modulusLength: 2048 });
const realFetch = globalThis.fetch;
afterEach(() => { globalThis.fetch = realFetch; });

const course = {
  kind: "courses", key: "A1 | B2", title: "Grundkurs", context: "A1 | B2 · Övrigt",
  field: "Omfattning", comment: "Fel antal dagar", correction: "5 dagar", source: "",
};

function environment(changes = {}) {
  return {
    SITE_URL: SITE, GITHUB_REPO: "owner/repo", GITHUB_CLIENT_ID: "client", TURNSTILE_SECRET_KEY: "secret",
    GITHUB_PRIVATE_KEY: privateKey.export({ type: "pkcs1", format: "pem" }),
    REPORT_LIMIT: { limit: async () => ({ success: true }) }, ...changes,
  };
}

function send(body, { env = environment(), origin = "https://example.test", ...init } = {}) {
  return worker.fetch(new Request("https://worker.test/", {
    method: "POST", headers: { Origin: origin, "Content-Type": "application/json" },
    body: typeof body === "string" ? body : JSON.stringify(body), ...init,
  }), env);
}

function services({ human = true, issueStatus = 201 } = {}) {
  const calls = [];
  globalThis.fetch = async (url, init) => {
    const body = init.body && JSON.parse(init.body);
    calls.push({ url, body, auth: init.headers.Authorization });
    if (url.includes("siteverify")) return Response.json({ success: human });
    if (url.endsWith("/installation")) return Response.json({ id: 7 });
    if (url.endsWith("/access_tokens")) return Response.json({ token: "short-lived" });
    return Response.json({ html_url: "https://github.com/owner/repo/issues/1" }, { status: issueStatus });
  };
  return calls;
}

for (const type of ["pkcs1", "pkcs8"]) {
  test(`creates an issue with a scoped token from a ${type} key`, async () => {
    const calls = services();
    const env = environment({ GITHUB_PRIVATE_KEY: privateKey.export({ type, format: "pem" }) });
    const response = await send({ ...course, token: "ok" }, { env });
    assert.equal(response.status, 201);
    assert.equal(response.headers.get("Access-Control-Allow-Origin"), "https://example.test");
    assert.deepEqual(await response.json(), { url: "https://github.com/owner/repo/issues/1" });
    const [verify, installation, access, issue] = calls;
    assert.equal(verify.body.response, "ok");
    const [header, payload, signature] = installation.auth.slice(7).split(".");
    assert.ok(createVerify("SHA256").update(header + "." + payload).verify(publicKey, signature, "base64url"));
    const claims = JSON.parse(Buffer.from(payload, "base64url"));
    assert.equal(claims.iss, "client");
    assert.ok(claims.exp - claims.iat <= 600);
    assert.deepEqual(access.body, { repositories: ["repo"], permissions: { issues: "write" } });
    assert.equal(issue.auth, "Bearer short-lived");
    assert.equal(issue.url, "https://api.github.com/repos/owner/repo/issues");
    assert.match(issue.body.body, /<https:\/\/example\.test\/kurser\/#kurs\/A1%20%7C%20B2>/);
  });
}

test("rejects bad requests before contacting any service", async () => {
  const calls = services();
  const limited = environment({ REPORT_LIMIT: { limit: async () => ({ success: false }) } });
  const valid = { ...course, token: "ok" };
  for (const [status, body, options] of [
    [403, valid, { origin: "https://other.test" }],
    [429, valid, { env: limited }],
    [400, "{", {}], [400, "null", {}],
    [400, { ...valid, comment: " " }, {}],
    [400, { ...valid, comment: "x".repeat(2001) }, {}],
    [400, { ...valid, comment: { a: 1 } }, {}],
    [400, { ...valid, kind: "constructor" }, {}],
    [413, "x".repeat(20_001), {}],
    [415, valid, { headers: { Origin: "https://example.test", "Content-Type": "text/plain" } }],
    [403, course, {}],
  ]) assert.equal((await send(body, options)).status, status);
  assert.equal(calls.length, 0);
});

test("a failed Turnstile check never reaches GitHub", async () => {
  const calls = services({ human: false });
  assert.equal((await send({ ...course, token: "bad" })).status, 403);
  assert.equal(calls.length, 1);
});

test("a GitHub failure is hidden from the visitor", async (t) => {
  t.mock.method(console, "error", () => {});
  services({ issueStatus: 500 });
  const response = await send({ ...course, token: "ok" });
  assert.equal(response.status, 502);
  assert.doesNotMatch(JSON.stringify(await response.json()), /GitHub|api/);
});

test("answers the browser's preflight request", async () => {
  const response = await worker.fetch(new Request("https://worker.test/", {
    method: "OPTIONS", headers: { Origin: "https://example.test" },
  }), environment());
  assert.equal(response.status, 204);
  assert.equal(response.headers.get("Access-Control-Allow-Headers"), "Content-Type");
});

test("visitor text cannot leave its code block or mention anyone", () => {
  const report = cleanReport({
    ...course, title: "Kurs @someone\n# Rubrik", comment: "````\n@someone #1 <img src=x>\n```` \u202eslut\ud800",
  });
  assert.doesNotMatch(report.comment, /[\u202e\ud800]/);
  const { title, body } = issueFor(report, SITE);
  assert.doesNotMatch(title, /@|\n/);
  assert.match(body, /`{5}text\nOmfattning\n\n`{4}\n@someone #1 <img src=x>\n`{4} slut\n`{5}\n/);
});

test("long lines wrap without losing text or breaking links", () => {
  const url = "https://example.test/" + "a".repeat(150);
  const comment = "ord ".repeat(60) + url + " slut";
  const { body } = issueFor(cleanReport({ ...course, comment }), SITE);
  assert.ok(body.includes(url));
  assert.ok(body.replace(/\n/g, " ").includes(comment));
});

test("general reports need no course", () => {
  const report = cleanReport({ kind: "general", field: "Länkar", comment: "Trasig" });
  assert.equal(issueFor(report, SITE).title, "Fel på kursportalen: Länkar");
  assert.equal(cleanReport({ ...report, kind: "sessions" }), null);
});

// Receives anonymous reports from the public website and creates GitHub issues.
import { cleanReport, issueFor } from "../site/issue.js";

const MAX_BYTES = 20_000;
const LABEL = "webbrapport";
const encoder = new TextEncoder();

class ReportError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

function der(tag, ...parts) {
  const content = parts.flatMap((part) => [...part]);
  const size = [];
  for (let n = content.length; n; n >>= 8) size.unshift(n & 255);
  const length = content.length < 128 ? [content.length] : [128 | size.length, ...size];
  return Uint8Array.from([tag, ...length, ...content]);
}

/** GitHub issues PKCS#1 keys. Web Crypto only reads PKCS#8, which wraps the same bytes. */
function pkcs8(pem) {
  const bytes = Uint8Array.from(atob(pem.replace(/-----[^-]+-----|\s/g, "")), (c) => c.charCodeAt(0));
  if (!pem.includes("BEGIN RSA PRIVATE KEY")) return bytes;
  const rsaEncryption = [0x06, 0x09, 0x2a, 0x86, 0x48, 0x86, 0xf7, 0x0d, 0x01, 0x01, 0x01, 0x05, 0x00];
  return der(0x30, [0x02, 0x01, 0x00], der(0x30, rsaEncryption), der(0x04, bytes));
}

function base64url(bytes) {
  return btoa(String.fromCharCode(...bytes)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=/g, "");
}

async function appToken(env) {
  const now = Math.floor(Date.now() / 1000);
  const encode = (value) => base64url(encoder.encode(JSON.stringify(value)));
  const unsigned = encode({ alg: "RS256", typ: "JWT" }) + "." +
    encode({ iat: now - 60, exp: now + 300, iss: env.GITHUB_CLIENT_ID });
  const algorithm = { name: "RSASSA-PKCS1-v1_5", hash: "SHA-256" };
  const key = await crypto.subtle.importKey("pkcs8", pkcs8(env.GITHUB_PRIVATE_KEY), algorithm, false, ["sign"]);
  const signature = await crypto.subtle.sign(algorithm, key, encoder.encode(unsigned));
  return unsigned + "." + base64url(new Uint8Array(signature));
}

async function github(path, token, body) {
  const response = await fetch("https://api.github.com" + path, {
    method: body ? "POST" : "GET",
    headers: {
      Accept: "application/vnd.github+json",
      Authorization: "Bearer " + token,
      "User-Agent": "course-report-worker",
      "X-GitHub-Api-Version": "2022-11-28",
    },
    body: body && JSON.stringify(body),
  });
  if (!response.ok) throw new Error(`GitHub ${path}: ${response.status} ${await response.text()}`);
  return response.json();
}

async function createIssue(report, env) {
  const jwt = await appToken(env);
  const { id } = await github(`/repos/${env.GITHUB_REPO}/installation`, jwt);
  const { token } = await github(`/app/installations/${id}/access_tokens`, jwt, {
    repositories: [env.GITHUB_REPO.split("/")[1]], permissions: { issues: "write" },
  });
  const { title, body } = issueFor(report, env.SITE_URL);
  return github(`/repos/${env.GITHUB_REPO}/issues`, token, {
    title, labels: [LABEL],
    body: body + "\n\n---\nSkickad anonymt via formuläret på webbplatsen. Uppgifterna är inte kontrollerade.",
  });
}

async function human(token, ip, env) {
  if (typeof token !== "string" || !token || token.length > 2048) return false;
  const response = await fetch("https://challenges.cloudflare.com/turnstile/v0/siteverify", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ secret: env.TURNSTILE_SECRET_KEY, response: token, remoteip: ip }),
  });
  const result = await response.json();
  if (!result.success) console.warn("Turnstile", result["error-codes"]);
  return result.success === true;
}

async function handle(request, env) {
  if (request.method !== "POST") throw new ReportError(405, "Metoden stöds inte.");
  if (request.headers.get("Content-Type")?.split(";")[0].trim() !== "application/json") {
    throw new ReportError(415, "Rapporten har fel format.");
  }
  // Limit before reading the body or calling other services.
  const ip = request.headers.get("CF-Connecting-IP") || "unknown";
  if (!(await env.REPORT_LIMIT.limit({ key: ip })).success) {
    throw new ReportError(429, "Du har skickat flera rapporter på kort tid. Vänta en minut och försök igen.");
  }
  if (Number(request.headers.get("Content-Length")) > MAX_BYTES) throw new ReportError(413, "Rapporten är för lång.");
  const text = await request.text();
  if (text.length > MAX_BYTES) throw new ReportError(413, "Rapporten är för lång.");
  let input;
  try {
    input = JSON.parse(text);
  } catch {
    throw new ReportError(400, "Rapporten har fel format.");
  }
  const report = cleanReport(input);
  if (!report) throw new ReportError(400, "Kontrollera fälten i rapporten.");
  if (!(await human(input.token, ip, env))) {
    throw new ReportError(403, "Kontrollen mot skräppost misslyckades. Försök igen.");
  }
  return { url: (await createIssue(report, env)).html_url };
}

export default {
  async fetch(request, env) {
    const origin = new URL(env.SITE_URL).origin;
    const headers = { "Access-Control-Allow-Origin": origin, Vary: "Origin" };
    // Browsers enforce this. Turnstile and the rate limit stop other clients.
    if (request.headers.get("Origin") !== origin) {
      return Response.json({ error: "Otillåten webbplats." }, { status: 403, headers });
    }
    if (request.method === "OPTIONS") {
      return new Response(null, { status: 204, headers: {
        ...headers, "Access-Control-Allow-Methods": "POST",
        "Access-Control-Allow-Headers": "Content-Type", "Access-Control-Max-Age": "86400",
      } });
    }
    try {
      return Response.json(await handle(request, env), { status: 201, headers });
    } catch (error) {
      if (error instanceof ReportError) {
        return Response.json({ error: error.message }, { status: error.status, headers });
      }
      console.error(error);
      return Response.json({ error: "Rapporten kunde inte skickas. Försök igen om en stund." }, { status: 502, headers });
    }
  },
};

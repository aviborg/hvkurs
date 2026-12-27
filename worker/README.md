# Error reports from the public website

Visitors report errors with **Markera fel** and **Rapportera fel** without a
GitHub account. The form in [site/report.js](../site/report.js) sends the
report to this Cloudflare Worker. The Worker checks it and creates an issue
in this public repository through a GitHub App. The course catalog is never
changed.

Until you complete the setup below, the buttons open a prefilled GitHub issue
instead. That requires an account. The same link is the fallback if the
Worker fails.

## Set up

You need Node.js, a free Cloudflare account and admin access to the
repository. Run Wrangler only from this `worker/` folder. If it asks for a
framework or asset directory, you are in the wrong folder. Press Ctrl+C.

1. **Create a GitHub App** under
   [Developer settings](https://github.com/settings/apps/new). Clear
   **Webhook → Active**. Under **Repository permissions**, set only **Issues**
   to **Read and write**. Allow installation only on your own account.
   - Copy the **Client ID** to `GITHUB_CLIENT_ID` in
     [wrangler.toml](wrangler.toml). It is not secret.
   - Choose **Generate a private key** and save the file outside the
     repository.
   - Choose **Install App** and select only this repository.
2. **Create a Turnstile widget** in the Cloudflare dashboard with the hostname
   `aviborg.github.io`. Copy its site key and secret key.
3. **Create the label** `webbrapport` in the repository.
4. **Deploy the Worker and store its secrets.** Paste the Turnstile secret
   when asked. Replace the path with your downloaded key.

   ```powershell
   cd worker
   npx wrangler login
   npx wrangler deploy
   npx wrangler secret put TURNSTILE_SECRET_KEY
   Get-Content -Raw C:\path\to\private-key.pem | npx wrangler secret put GITHUB_PRIVATE_KEY
   ```

5. **Connect the website.** In [site/report.js](../site/report.js), set
   `ENDPOINT` to the `workers.dev` address printed by the deploy command and
   `TURNSTILE_SITE_KEY` to the site key. Both are public. Commit and publish
   the website.
6. Send a test report from the published site, check the issue and close it.
   Then delete the downloaded private key. You can generate a new one in the
   GitHub App at any time.

## Maintain

- Deploy again after changing this folder or
  [site/issue.js](../site/issue.js), which builds the issue text for both the
  Worker and the website. The Pages workflow does not deploy the Worker.
- Each IP address can send about five reports a minute. Change the limit in
  [wrangler.toml](wrangler.toml).
- To stop anonymous reports, empty `ENDPOINT` and publish the website. If you
  are being spammed, also run `npx wrangler delete`, since the address remains
  callable.
- Use `npx wrangler tail` to see errors. The Worker does not log or store the
  reports.
- If the website moves, update `SITE_URL` and the Turnstile hostname.

## Test

From the repository root:

```powershell
node --test worker/index.test.mjs
```

The tests use fake services and send nothing to GitHub or Cloudflare.

LEADZ | MASTER KEY ONE | Beta 0.2 | December 3, 2026
==================================================
A standalone, single-owner local application for Windows, Mac or Linux.
Includes your approved orange LEADZ icon. WORKERZ is unchanged.

START
1. Extract the entire ZIP to a new folder. Python 3.10 or later is required.
2. On Windows double-click START-WINDOWS.bat. If the browser opens too soon, refresh http://127.0.0.1:8765. Or run python app.py in the folder.
3. Select A1 Advertising & Designs (nationwide) or Scott's Lock & Key (West Pasco), or add a business. Campaigns are disabled on startup.
4. Save campaign settings: target description, industry keywords, locations, offer, website, actual sender email, valid physical business postal address, schedule and limits. The default limit is 5 delivery attempts per day, 25 per week, and 10 shared Hunter API requests per day. Initial sends and follow-ups both count. The schedule uses the computer's local time.
5. Open Connections. Enter your existing Hunter API key. Never send keys or passwords in chat. Connect the sender mailbox using a provider-supported app password (not your normal password). Gmail settings are prefilled. If Google app passwords aren't available, this version cannot connect that account; OAuth is not implemented. Use separate mailbox credentials for each business. SMTP and IMAP logins must both succeed.
6. Find companies manually or turn on automatic discovery and verification in Campaign settings. Auto-approval is optional: it requires verified public generic contact, and a matching industry/location in Hunter's company data or a factual qualification note entered by you. Review the message preview. Enable the campaign only after confirming the sender, offer, mailing address and provider rules. Run now performs a live cycle; do not press it unless ready for real outreach. Pausing prevents future cycles; a cycle already running must finish before settings can be changed.
7. Keep the application process and computer awake. Closing only the browser is fine; closing the console or shutting down stops the scheduler. On restart re-enter credentials and enable again. Daily scheduled attempts occur once after the selected local time on selected days. Run now may be used manually subject to caps.

FUNCTIONS
- Hunter Discover, company enrichment, public generic domain contact lookup, email verification. Hunter Discover requires plan access; this searches indexed domains, not businesses without a website. Default offset 0 can repeat results; adjust search or paid-plan offset for fresh batches. Requests consume actual Hunter allowances; request cap is not a monetary cap. No purchases made by the app.
- Workspace-specific prospect queue, approval, evidence, suppression, CSV export.
- SMTP sends on an enabled schedule; one follow-up after the configured calendar-day delay, only after successful inbox sync. Uncertain deliveries are not retried automatically. SMTP accepted is not proof of delivery.
- IMAP inbox scanning, basic reply/opt-out/bounce detection; inspect the actual mailbox regularly for messages in other folders, atypical unsubscribe phrasing or bounces not matched by the parser. Use manual suppression as needed. No inbound reply is automatically answered.
- Template-based personalized greeting and business offer (not an AI-generated website audit), tagged campaign links for external analytics. No built-in click tracking, sales attribution, AI-generated copy, or billing yet.
- SQLite local records, local-only HTTP UI with session token; keys/passwords remain in process memory, not SQLite. Database contains business data in plaintext; protect the computer and backups. Do not expose the server on the public internet. This is not a multi-tenant SaaS release.

TESTS
python test_leadz.py executes simulated Hunter, SMTP and inbox tests in a disposable database. No live email or Hunter requests are made. TEST-RESULTS.txt records the build tests. Live account compatibility, real deliverability, all provider-specific mailbox formats and always-on hosting remain unverified. This ZIP does not migrate old beta records; export any prior records separately.

BEFORE SELLING
Production needs authenticated multi-tenant hosting, encrypted secrets and OAuth, per-tenant provider quotas, reliable durable job workers, compliant unsubscribe management and manual mailbox oversight, privacy/deletion policies, billing, monitoring, load tests and provider acceptance. Check the product name for trademark conflicts. US commercial email requirements apply even to B2B: accurate headers and subject, clear commercial identification, valid physical postal address, easy opt-out and prompt suppression. Check other applicable laws and provider policies. This app is not a guarantee of compliance.

References: https://hunter.io/api-documentation/v2/ ; https://support.google.com/mail/answer/185833 ; https://www.ftc.gov/business-guidance/resources/can-spam-act-compliance-guide-business

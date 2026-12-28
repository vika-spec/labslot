<h1 align="center">LabSlot</h1>
 
<p align="center">
  <b>Book shared college lab machines without the queue.</b>
</p>
 
<p align="center">
  <a href="https://labslot-wloq.onrender.com"><b>Live demo</b></a> · first load can take about a minute
</p>
 
<p align="center">
  <a href="https://github.com/vika-spec/labslot/actions/workflows/ci.yml"><img src="https://github.com/vika-spec/labslot/actions/workflows/ci.yml/badge.svg" alt="CI"/></a>
  <img src="https://img.shields.io/badge/Django-5.2%2B-092E20?logo=django" alt="Django"/>
  <img src="https://img.shields.io/badge/PostgreSQL-16%2B-4169E1?logo=postgresql&logoColor=white" alt="PostgreSQL"/>
  <img src="https://img.shields.io/badge/Docker-ready-2496ED?logo=docker&logoColor=white" alt="Docker"/>
</p>
 
<table>
  <tr>
    <td width="50%"><img src="screenshots/landing-desktop.png" alt="Landing page"/></td>
    <td width="50%"><img src="screenshots/dashboard-desktop.webp" alt="Student dashboard"/></td>
  </tr>
  <tr>
    <td align="center"><b>Landing page</b></td>
    <td align="center"><b>Student dashboard</b></td>
  </tr>
  <tr>
    <td><img src="screenshots/slots-desktop.png" alt="Slot booking"/></td>
    <td><img src="screenshots/report-desktop.webp" alt="Usage report"/></td>
  </tr>
  <tr>
    <td align="center"><b>Slot booking</b></td>
    <td align="center"><b>Staff usage report</b></td>
  </tr>
</table>
 
## How it works
 
**Sign up → Staff approval → Book a slot → Scan the QR code to check in**
 
If nobody checks in within 10 minutes, the slot is released and offered to the waitlist.
 
| Students | Staff | Automation |
|---|---|---|
| Live slot availability | Account approvals | Email confirmations and reminders |
| Earliest free slot by category | Maintenance windows | Weekly usage report |
| Waitlist and QR check-in | Weekly booking limits | Make / n8n webhooks |
| Booking history | Usage and no-show report | HubSpot sync, Razorpay deposit |
 
## Architecture
 
```mermaid
flowchart LR
    U[Students and staff] -->|browser| W[Django web app]
    W -->|bookings and jobs| D[(PostgreSQL)]
    K[Background worker] -->|reads jobs, releases missed slots| D
    K -->|webhooks| M[Make] --> S[Google Sheets]
    K -.->|optional| E[Email and HubSpot]
    R[Razorpay] -.->|payment webhook| W
```
 
The web app never calls email, CRM or Make during a request. It saves a job in the database, and the worker sends it and retries on failure. Dotted lines are optional integrations.
 
## Engineering highlights
 
- **No double booking:** a PostgreSQL exclusion constraint rejects overlapping bookings for a machine.
- **Safe limits:** a row lock stops parallel requests from passing the weekly limit.
- **Reliable side effects:** emails and syncs are stored as jobs in the same transaction, then retried with backoff.
- **Fewer queries:** slot data is loaded in batches, so home page queries do not grow with the number of machines (38 → 11 with 10 machines).
- **Heap merge:** the earliest free slots come from merging each machine's time-ordered slots with `heapq.merge`.
 
**Stack:** Python · Django · PostgreSQL · HTML/CSS/JavaScript · Docker · GitHub Actions
 
## Run it locally
 
You need [Git](https://git-scm.com) and [Docker Desktop](https://www.docker.com/products/docker-desktop/).
 
**1. Get the code and create the settings file**
 
```bash
git clone https://github.com/vika-spec/labslot.git
cd labslot
cp .env.example .env
```
 
Open `.env` and replace the `SECRET_KEY` value with any long random text.
 
**2. Start the app** (database, web server and worker)
 
```bash
docker compose up --build -d
```
 
**3. Add demo data**, choosing your own password:
 
```bash
docker compose exec web python manage.py seed_demo --password "choose-a-password"
```
 
**4. Open** http://localhost:8000 and log in with that password:
 
| Account | What you can try |
|---|---|
| `student@demo.local` | Book, cancel and join a waitlist |
| `staff@demo.local` | Approvals, usage report and admin panel |
| `new@demo.local` | See an account that is awaiting approval |
 
**Run the tests**
 
```bash
docker compose run --rm -e DEBUG=1 web python manage.py test
```
 
**Stop the app** with `docker compose down`. Emails are printed in `docker compose logs worker` unless SMTP is set up.
 
## Integrations
 
All are optional. Add the values to `.env` (or your host's environment) and restart.
 
| Service | Settings | Status |
|---|---|---|
| Make / n8n | `AUTOMATION_WEBHOOK_URL`, `AUTOMATION_WEBHOOK_SECRET` | Tested live with Make |
| Email (HTTPS API) | `BREVO_API_KEY`, `DEFAULT_FROM_EMAIL` (a verified Brevo sender) | Tested with mocks |
| Email (SMTP) | `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD` | Tested with mocks |
| HubSpot | `HUBSPOT_TOKEN` (needs `crm.objects.contacts.write`) | Tested with mocks |
| Razorpay | `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET` | Tested with mocks |
 
<details>
<summary><b>Set up the Make to Google Sheets workflow</b></summary>
 
<br/>
 
1. In Make, create a scenario that starts with **Webhooks → Custom webhook** (not *Custom mailhook*) and copy its URL.
2. Add **Google Sheets → Add a Row**. Map `event`, `data.name`, `data.email` and the current time.
3. Set `AUTOMATION_WEBHOOK_URL` to the copied URL, restart the app, and switch the scenario on.
4. Sign up with a new account. A row should appear within a minute.
 
Events sent: `student.signed_up` (name, email), `student.approved` (email) and `weekly.report` (usage summary).
Each request carries an `X-Webhook-Secret` header that your workflow can check.
 
</details>
 
<details>
<summary><b>Set up Razorpay</b></summary>
 
<br/>
 
Use test-mode keys and add an `order.paid` webhook pointing to `https://<host>/webhooks/razorpay/`.
 
</details>
 
<details>
<summary><b>Deploy free on Render and Neon</b></summary>
 
<br/>
 
1. Create a PostgreSQL database on [Neon](https://neon.tech).
2. On [Render](https://render.com), create a **Web Service** from your fork with the **Docker** runtime, in a region near the database.
3. Add these environment variables:
 
| Key | Value |
|---|---|
| `SECRET_KEY` | a long random string |
| `DB_HOST`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_PORT` | from Neon (direct host, port `5432`) |
| `PGSSLMODE` | `require` |
| `ALLOWED_HOSTS` | `.onrender.com` |
| `SITE_URL` | your `https://….onrender.com` address, no trailing slash |
| `HTTPS`, `RUN_WORKER` | `1` |
 
4. Deploy. Database tables are created automatically.
5. Create your staff account from your own computer. Put the `SECRET_KEY`, `DB_*` and `PGSSLMODE` values in a file named `neon.env` (ignored by Git), then run:
 
```bash
docker build -t labslot .
docker run --rm -it --env-file neon.env labslot python manage.py createsuperuser
```
 
The free service sleeps when idle, which also pauses scheduled jobs, and it blocks standard SMTP ports.
 
</details>
 
Day-to-day tasks are covered in the [staff guide](docs/STAFF_GUIDE.md).
 
## Limitations and next steps
 
- Check-in codes change every 30 seconds and expire after 2 minutes, so each machine needs a screen. A photo forwarded within that window still works.
- The screen needs a staff login. Use a separate account with staff status and no permissions.
 
## License
 
See [LICENSE](LICENSE).
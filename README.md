# JobPilot 🛫

JobPilot runs every 3 hours for free on GitHub Actions. On each run it:

1. **Finds** new openings on the career boards of the companies in `companies.yaml` (Greenhouse, Lever and Ashby, through their public job APIs).
2. **Filters** for fresher/intern CS roles in India or open to remote work from India. It drops senior roles, sales/ops titles, postings that ask for "2+ years", and postings meant for other batches ("2025/2026 batch only").
3. **Matches** each posting against your resume (skills overlap + text similarity) and keeps the ones above `min_match`.
4. **Applies** in a headless browser. It uploads `resume.pdf`, fills each field by reading its label, answers screening questions from `answers.yaml`, writes a short cover letter, and submits.
5. **Notifies** you on WhatsApp and/or Telegram right away (Telegram includes a screenshot of the filled form), sends an optional email digest, and updates the dashboard website:
   - ✅ **Applied**: role, company, location, match %, link
   - 🙋 **Needs you**: the bot couldn't finish, for example a required question with no answer, a CAPTCHA, or an emailed verification code. The message gives the exact reason and the link to apply.

It never applies to the same posting twice, never submits a form that has a required question it can't answer, and stops after `daily_limit` applications a day.

```
jobpilot/
├── config.yaml            ← your profile, filters, limits, notifications
├── answers.yaml           ← answers to screening questions (grows over time)
├── companies.yaml         ← which companies to watch
├── secure/               ← encrypted resume, contact details, application log
├── tools/                ← seal.sh (encrypt/decrypt), discover.py (find more companies)
├── jobpilot/              ← the code
├── tests/                 ← offline tests (mock Lever/Greenhouse forms)
└── .github/workflows/jobpilot.yml   ← the every-3-hours scheduler
```

---

## Dashboard website

**https://rohangarg803.github.io/jobpilot/** shows every application, the forms that need you, the queue, charts, and the recent runs. It updates after each run.

The site is public, but its data file (`docs/data.enc.json`) is encrypted with AES-256-GCM. The page asks for the password, which is the same value as the `RESUME_KEY` secret, and decrypts the data in your browser. Tick "Remember on this device" so you only type it once per phone or laptop. **Run now** opens the GitHub page where you start a run.

To turn the site on (one time): Repo → **Settings → Pages** → Source: *Deploy from a branch* → Branch **main**, folder **/docs** → Save.

## WhatsApp alerts

These use the free [CallMeBot](https://www.callmebot.com/blog/free-api-whatsapp-messages/) API (personal use, text only):
1. Open that page on your phone and add the CallMeBot number it shows to your contacts.
2. Send it this WhatsApp message exactly: `I allow callmebot to send me messages`
3. It replies with your **APIKEY**. If no reply comes within 2 minutes, try again after 24 hours.
4. Add the repo secrets **`WHATSAPP_PHONE`** (e.g. `+919876543210`, the number that sent the message) and **`WHATSAPP_APIKEY`**.

You get a WhatsApp message for every application (✅) and every form that needs you (🙋), plus a summary with the dashboard link. If more than 5 alerts come in one run, they arrive as one message.

## Your private files stay private

This repo can be public. The resume, the phone number and email, and the log of where you applied are stored **encrypted** in `secure/`. Without the key they can't be read:

| File in the repo | What it holds | Unlocked to |
|---|---|---|
| `secure/resume.pdf.gpg` | the resume | `resume.pdf` |
| `secure/private.yaml.gpg` | email, phone (merged into the profile) | `private.yaml` |
| `secure/jobpilot.db.gpg` | every job seen, applied or skipped | `data/jobpilot.db` |

The key is the **`RESUME_KEY`** repo secret. Each run unlocks the files, applies, then encrypts the updated log and commits it. The plain files are in `.gitignore`, so they never get committed. On GitHub the run logs show only counts, never job titles or your details, and screenshots go to Telegram, never to public artifacts. Forks can't run the bot because they don't have the key.

**To update the resume or contact details** (you need `gpg`, which comes with Git Bash on Windows):
```bash
export RESUME_KEY='<the key>'
tools/seal.sh unlock            # gives you resume.pdf, private.yaml, data/jobpilot.db
cp ~/new_resume.pdf resume.pdf  # and/or edit private.yaml
tools/seal.sh lock && git add secure && git commit -m "update resume" && git push
```

## Setup

1. Go to Repo → Settings → Secrets and variables → Actions and add:

   | Secret | Value |
   |---|---|
   | `RESUME_KEY` | the key that unlocks `secure/` (required) |
   | `TELEGRAM_BOT_TOKEN` | from @BotFather: send `/newbot` |
   | `TELEGRAM_CHAT_ID` | message your bot, then open `https://api.telegram.org/bot<TOKEN>/getUpdates` and copy `"chat":{"id": ...}` |
   | `WHATSAPP_PHONE`, `WHATSAPP_APIKEY` | WhatsApp alerts (see above) |
   | `GMAIL_USER`, `GMAIL_APP_PASSWORD` | optional email digest (use a Gmail App Password) |

2. Check the lines marked ✏️ in `config.yaml` and `answers.yaml`.
3. Go to **Actions → JobPilot → Run workflow** and tick *dry run* for a first look. After that, it runs every 3 hours on its own.

**Using it for someone else:** fork or copy the repo. Then delete `secure/`, put in your own `resume.pdf` and `private.yaml` (see `private.example.yaml`), pick your own `RESUME_KEY`, run `tools/seal.sh lock`, edit `config.yaml`, and add the secrets.

---

## Running on your laptop instead

```bash
pip install -r requirements.txt
python -m playwright install chromium
RESUME_KEY='<the key>' tools/seal.sh unlock
export TELEGRAM_BOT_TOKEN=... TELEGRAM_CHAT_ID=...

python -m jobpilot verify          # which boards in companies.yaml are live
python -m jobpilot scan            # list matches, apply to nothing
python -m jobpilot try <apply-url> # watch it fill one form in a visible browser (doesn't submit)
python -m jobpilot run --dry-run   # full run, no submitting
python -m jobpilot run             # the real thing
python -m jobpilot status          # what's applied / needs you
```
To run it on a schedule locally, use `crontab -e` → `0 */3 * * * cd ~/jobpilot && python -m jobpilot run`. (The laptop has to be awake.)

## Day-to-day

- **"Needs you: unanswered required questions: …"**: copy the question into `answers.yaml` with your answer and push. The bot retries on the next run, up to `max_attempts`. Your answer bank grows and fewer forms need you over time.
- **Add a company**: open its careers page, click a job, and read the URL. `jobs.lever.co/acme/...` means you add `acme` under `lever:`. Then run `verify`.
- **Fewer but better-fit applications**: raise `filters.min_match` (for example to `0.45`) or lower `apply.daily_limit`.
- **Only alerts, no auto-apply**: set `apply.enabled: false`. You'll get a message for every match.
- **The record**: `data/jobpilot.db` (SQLite, after `tools/seal.sh unlock`) lists every posting seen, why it was skipped or applied, and when. `python -m jobpilot status` prints it.

## Limits to know

- **LinkedIn, Naukri, Internshala, Wellfound and Workday portals are not automated on purpose.** They need your login, their terms ban bots, and accounts that get flagged are banned. Greenhouse, Lever and Ashby pages are public, logged-out forms, and a large share of startup and product-company hiring in India goes through them.
- Some forms show a **CAPTCHA** or **email you a code** before they accept a submission. The bot doesn't try to get around these. It sends you the link so you can finish in about a minute.
- Questions that need a real written answer ("describe a project you're proud of") come to you the first time. Once you add the answer to `answers.yaml`, it's reused.
- Auto-applying is only as good as your filters. Keep `min_match` and `daily_limit` sensible so recruiters see focused applications, not spam.

## Tests
```bash
pip install pytest && python -m pytest -q tests
```
The tests cover the filters, resume scoring, and the full scan → apply → notify flow against mock Lever and Greenhouse forms served locally.

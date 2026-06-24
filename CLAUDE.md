# FORGE REI OS — Operating Manual (CLAUDE.md)

This file governs how Claude (and the in-app AI agents) work on FORGE REI OS. Read it
before making changes. The **RULES** and **DAILY SELF-IMPROVEMENT** sections are yours
to edit — change them and everything downstream follows.

---

## 1. What this is

A real-estate-wholesaling + AI-agency control center. Static React UI (React UMD +
in-browser Babel, **no build step**) served by a Python stdlib connector
(`connector.py`, port 7799) that mirrors GoHighLevel and runs the AI agents. Lives 24/7
on a DigitalOcean box. Two workspaces (profile switcher):

- **REI (wholesale):** Dashboard, Leads, Conversations, Pipeline, Agents, Brain, etc.
- **Agency (ClientForge):** Clients, Edit Requests, Agents, Ads, Social, Approvals, Brain.

Folders (siblings under `forge rei dash/`, secrets stay OUTSIDE the web root):
- `forge rei/` — the app (this folder): all `.py` engines + `.jsx` UI + `deploy/`.
- `forge-agency/` — agency config (`config/agency.env`) + agent skills (`skills/`).
- `forge-scout/` — Scout config (`config/scout.env`) + seed skills (`skills/`).
- `~/Desktop/Agentic-OS/vault/` — the Obsidian **brain** (FORGE_VAULT; `/opt/forge/vault` on the box).

---

## 2. RULES (edit me — these are the standing rules I apply)

> Plain-English rules. Edit freely; they are the contract for every change.

1. **Auto-deploy.** After ANY edit, push to the 24/7 box: `./deploy/push.sh root@24.199.81.124`, then SSH-verify (service `active`, endpoints 200, secrets 404). Never leave changes local-only. Validate first — never push a broken state.
2. **Propose → review → execute.** Agents never take irreversible or outward actions on their own. Texting sellers, posting socials, applying GHL tags, moving pipeline, launching ads — all gated behind my one-click approval. The ONLY things agents do autonomously are: score/triage, read the brain, write their own learned playbook to the brain, and post notes on the agent bus.
   - **Exception — AUTOPILOT follow-up bumps (operator opt-in, default OFF).** When the operator flips autopilot on (Telegram `/autopilot on`), the routine no-response RE-ENGAGE bumps that followup.py already drafts are auto-sent through `autopilot.maybe_send` — gated by: re-engage drafts only (never first replies, never PRICE/READY/HELP/DNC), legit_check thread verdict, daily cap (FORGE_AUTOPILOT_CAP=10), 9am-8pm ET window, send-ledger dedupe, voice scrub, and a Telegram receipt per send. `/autopilot off` kills it instantly. Everything else stays tap-gated.
3. **Marcus owns texting.** Scout ranks + tags + hands off; it never sends SMS. Same spirit for every agent: one agent per outward channel.
4. **Reply to sellers only — never to our own messages.** Agents never draft a reply to OUR outreach/opener/blast (e.g. "we buy houses", "I was calling about…", "just following up"). Only genuine inbound seller messages get a draft. GHL sometimes mis-flags our own text as inbound; the `_is_our_message()` filter in `marcus_engine.py` (`_OUR_OUTREACH_PHRASES`) skips it. Edit that list to match your scripts.
4. **Secrets stay private.** API keys live in `*.env` files OUTSIDE the web-served folder, git-ignored. Never served over HTTP (must 404). Never paste keys in chat. Don't rotate keys unless I say so.
5. **Don't break what works.** Additive edits. Don't remove existing features/code. Validate before deploy.
6. **Decide, don't quiz me.** On design forks, recommend + reason and proceed; don't hand me multiple-choice cards. Ask only when it's genuinely my call (branding, money, live-system policy).
7. **Direct + specific.** Expert advice, real numbers, no fluff.
8. **Keep proposing.** After finishing, propose the next high-leverage build.

*(Add your own rules below this line — they carry the same weight.)*

---

## 3. DAILY SELF-IMPROVEMENT (agents get better every day)

The whole point: the agents improve every day and **never lose what they learned**.

**The loop (already wired):**
1. Agents run against real data (Scout sweeps seller threads; Dyson/Eco work client tasks).
2. They periodically **reflect** — `learn()` asks Claude to look at recent real encounters + the current playbook and **rewrite the playbook** to score/act better.
3. The improved playbook is written into the **brain** (`vault/Skills/<agent>-playbook.md`), **git-committed** so there's history.
4. Each agent **reloads its playbook from the brain on the next run** (mtime-cached → newest version wins automatically). So today's lessons are tomorrow's defaults.
5. The agent **broadcasts** the improvement on the agent bus so the others (and I) see it.

**Triggers:** automatic after N new encounters (Scout: `FORGE_SCOUT_LEARN_EVERY=25`;
agency: `AGENCY_LEARN_EVERY=12`; rate-limited ~45 min), or manual via the "Learn from
brain" button in the Command Center / Agents tab. Marcus also self-learns via the daily
`style_agent` (voice) and weekly `review_agent` (playbook) loops.

**Editing what they learn:** open the Brain tab (either workspace) or edit the vault
markdown directly — `Skills/scout-playbook.md`, `Skills/dyson-playbook.md`,
`Skills/eco-playbook.md`, `Skills/marcus-playbook.md`, `Skills/yahjair-voice.md`. Agents
pick up your edits on the next run (mtime hot-reload). Your edits and their self-edits
merge; the seed playbooks in `forge-*/skills/` are the floor.

---

## 4. SKILLS — every improvement becomes a skill, and the newest version is always used

This is a hard operating principle for Claude AND the agents:

- **Capture, don't lose.** When something new or improved is built or learned, turn it
  into a **skill** — either a new skill or an upgrade to an existing one. Don't leave a
  good pattern as a one-off.
- **Two kinds of skill here:**
  1. **Claude skills** (`~/.claude/skills/<name>/SKILL.md`) — reusable build patterns.
     Canonical example: **`forge-self-improving-agent`** — the recipe for giving any new
     agent its own folder, brain-loaded skills, a self-improvement loop, bus comms, and
     console/deploy wiring. Use it (and keep it current) whenever adding/upgrading an agent.
  2. **Agent skills** (the brain playbooks in `vault/Skills/*.md`) — each agent's living
     rubric, rewritten by its `learn()` loop.
- **Always use the newest version.** Agents mtime-reload their playbook every run, so they
  always score with the latest. Claude: before building, check for an existing skill and
  improve it rather than duplicating; after building something reusable, write/update the
  matching skill so the next session starts from the improved version.
- **Improve in place.** Prefer upgrading an existing skill over creating a near-duplicate.
  When a skill is upgraded, the upgrade is the new default immediately.

---

## 5. The agents

| Agent | Side | Job | Autonomy |
|-------|------|-----|----------|
| **Scout** (`scout_triage.py`) | REI | **FINDS + RANKS + ORGANIZES** every seller reply: scores motivation, buckets (asap/warm/nurture/dead), tags + pipeline, flags hot, weekly missed-leads audit. **Auto-hands call-worthy leads (asap/warm) to Marcus.** | Never texts. Tags/pipeline queued for approval. Self-improves. |
| **Marcus** (`marcus_screening.py`) | REI | **SCREENS** each interested / "not ready" seller → call-ready report (score, missing-info, red flags, call-prep, path-to-contract) + for not-ready a comfort/check-back draft in your voice. **Auto-screens what Scout flags.** | Never closes/negotiates/quotes price. You call; you one-tap send the nurture check-back. Self-improves. Legacy SMS responder (`marcus_engine.py`) OFF by default — set `FORGE_MARCUS_SMS=1` to re-enable. |
| **Atlas** (`deal_prep.py`) | REI | **UNDERWRITES** every screened-interested seller: extracts facts from the thread, derives offer anchors (open/target/walkaway) from the SELLER'S stated ask, spells out the MAO math + what comps to pull, writes the negotiation call card. Auto-preps every 15 min. | Never contacts anyone. Prep numbers are INTERNAL — never sent to a seller. Reports to Marcus. |
| **Dyson** (`agency_agents.py`) | Agency | Plans/ships client website + code edits | Plan-only; nothing live until approved. Self-improves. |
| **Eco** (`agency_agents.py`) | Agency | Ads strategy / Meta analysis / concepts | Recommends only; launches on approval. Self-improves. |

Shared infra: `review_agent._claude` + `review_agent.MODEL` (Claude calls), `brain_io`
(vault read/write + git), `agent_bus.py` (inter-agent messages), key resolvers fall back
(agent's own key → wholesale `ghl.env` / agency `agency.env`).

**Agent comms + handoff:** one shared bus (`agent_bus.py`, `/api/bus`) carries messages
across BOTH workspaces. Scout → Marcus is now automatic: `SCOUT.on_scored` fires for every
call-worthy lead (asap/warm) → `SCREENER.screen` produces a screening report hands-free
(also the manual "Hand to Marcus" button + Telegram handoff now screen). Comms show in the
Command Center (REI) and the Agents → Comms tab (Agency).

---

## 6. The brain (Obsidian vault) — connected, synced, live across the whole dashboard

- One vault, both workspaces: **Brain tab** in REI and Agency (`window.BrainPage`).
- `brain_io.py` reads/writes the markdown directly; writes are **git-committed** (history +
  undo). `/api/brain/{tree,note,search,recent,graph,activity,status}`.
- Agents read their skills from it and write their learned playbooks back to it.
- Synced to the box by `deploy/push.sh` (rsync vault). Box vault: `/opt/forge/vault`.

---

## 7. Build / validate / deploy (non-negotiable mechanics)

**Static React, no build.** Components are `window` globals via `Object.assign(window,{...})`,
loaded as `<script type="text/babel" src="X.jsx">` in `FORGE REI OS.html` before `app.jsx`.

**Collision rules (a violation = white screen):**
- Every `.jsx` shares one global scope after Babel. Each file MUST use **unique hook
  aliases** (`useStateP`, `useStateAg`, `useStateAgt`, `useStateM`, `useStateD`, …) and
  **unique prefixed top-level names**.
- **No computed JSX tags** (`<Icons[x] />`). Resolve first: `const Ico = Icons[x] || Icons.Bot;` then `<Ico/>`.

**Backend pattern:** GET via `ROUTES` dict (+`NO_CACHE`); POST via the `do_POST` allowlist
tuple + `elif` dispatch. JSON stores mirror `agency_io.py` (threading.Lock, `_load`/`_save`,
state in `marcus_state/`).

**Validate before every deploy:**
- Python: `python3 -c "import ast; ast.parse(open('FILE').read())"`
- JSX: `node /tmp/valjsx.js FILE` (Babel transform + computed-tag scan)
- Then `./deploy/push.sh root@24.199.81.124` and SSH-verify.

**Box:** systemd `forge-reios`, `FORGE_MARCUS=1` (only the box runs the poll/triage loops —
the Mac runs `FORGE_MARCUS=0`, UI-only, so sellers aren't double-contacted).

---

## 8. Add or upgrade an agent — use the skill

Invoke the **`forge-self-improving-agent`** skill and follow its recipe (folder + key
resolver + mtime-cached brain skill load + `learn()` self-improvement + auto-trigger +
`agent_bus` + handoff + connector/console wiring + `deploy/push.sh`). After building,
update that skill if you improved the pattern.

---

## 9. Quick reference

- Local run (UI-only): `FORGE_MARCUS=0 FORGE_PORT=7799 python3 connector.py`
- Box: `ssh -i ~/.ssh/forge_droplet root@24.199.81.124` · `systemctl status forge-reios`
- Scout: `/api/scout/{summary,leads,overview,pipeline,run,apply,dismiss,pipeline,learn,handoff,audit,audit/run}`
- Missed-leads deep-audit (`scout_triage.retro_audit`): scans the last N days of FULL seller
  threads, surfaces leads with real signal we let go cold. Manual: "💎 Missed" tab in
  Conversations, "Weekly Sweep" card in the Command Center, or ask Scout in chat ("audit my
  messages from last week"). Auto: runs **once a week** on the box (`_maybe_weekly_audit` in
  Scout's loop) → brain note `Reports/missed-leads-<date>.md` + agent-bus alert. Read-only on
  GHL. Knobs: `FORGE_SCOUT_AUDIT_CANDIDATES`, `FORGE_SCOUT_AUDIT_PAGES`, `FORGE_SCOUT_AUDIT_MSGS`.
- Goals & Deals (Tasks page): stats from GHL, goals in-dashboard. `/api/deals/stats`
  (`deal_stats.compute` over `_opp_view` opps — dealsClosed=won, earned=Σ won value,
  fellThrough=lost/abandoned, JV=won opp w/ keyword in name/stage/pipeline/contact-tags;
  `FORGE_JV_KEYWORD`, default "jv"). Goals: `/api/goals/monthly` (+ `/monthly/update`
  `{op:add|toggle|edit|remove,gid,text}`), store `monthly_goals.py` → `marcus_state/monthly_goals.json`,
  seeded "Close my first deal", `done` resets each month. To make stats populate: mark opps **Won**,
  set opp value = your assignment fee, put "JV" in a JV opp's name/tag.
- Daily Non-Negotiables auto-sync: `/api/goals/today` auto-fills messages/conversations/calls
  from today's GHL activity (`connector._today_activity`, 60s memo) — manual bump is a floor
  that can exceed it. **Calls only count if logged in GHL** (GHL dialer); external dialer calls
  won't. Offers = Scout auto-tags contacts you texted an offer to (`scout.scan_thread_offer`
  → tag `offer-made`, `FORGE_OFFER_TAG`; dollar-amount + offer-phrase heuristic, reversible via
  the ✕ remove button) and counts `offers_today()`. Offer events persist in `scout.json.offers`.
- Agency agents: `/api/agency/agents{,/history,/tasks,/chat,/task,/task/update,/learn}`
- Telegram agent chat (`telegram_io._handle_message` + `connector._tg_agent_chat` →
  `agents_chat.chat`): talk to agents in a separate TG chat. `/marcus`, `/scout` (sticky —
  stays on last agent), `/agents`, `/whoami`, `/help`. Locked to the operator (from_id ==
  TELEGRAM_CHAT_ID or in TELEGRAM_ALLOWED_IDS); plain text in the alerts DM is ignored (use
  /cmds there or a separate group). GHL writes still gate via the existing Approve buttons.
  getUpdates now allows `["callback_query","message"]`.
- Bus: `/api/bus` · Brain: `/api/brain/{tree,note,search,recent,graph,activity,status}`
- Telegram alerts + tap-to-approve (`telegram_io.py`): pings on hot lead / Marcus reply
  needing approval (warm+ only) / weekly missed sweep / handoffs+agency; inline buttons
  reuse Marcus's gated send + Scout handoff/dismiss. Tap **two-factor auth**: right chat AND
  allowed user id (`TELEGRAM_ALLOWED_IDS` — REQUIRED for a team group). Long-poll getUpdates
  (box-only, `FORGE_MARCUS` gate; no public port). Creds in git-ignored
  `forge-telegram/config/telegram.env`. API: `/api/notify/{settings,test}`. Bus tap =
  `agent_bus.register_notifier`. Settings card in the Command Center.
- Knobs: `FORGE_SCOUT_*` (scout.env), `AGENCY_LEARN_EVERY`, `FORGE_VAULT`, `FORGE_MARCUS`.

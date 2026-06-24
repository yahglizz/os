"""do_today.py — the operator's morning battle plan for FORGE REI OS.

Every morning at 9:00 AM Eastern the engine rebuilds a single checkable "Do Today"
list from what the agents already know, then emails it to the operator:

  - Text back  — Scout's ASAP bucket (hot sellers waiting on a reply)
  - Approve    — Marcus proposals sitting in the approval inbox
  - Call       — screened leads Marcus marked "interested" (call-ready reports)
  - Check-back — "not ready" sellers whose check-back window elapsed
  - Task       — GHL tasks due today (or overdue)

The dashboard reads /api/today and checks items off; done flags persist per-day in
marcus_state/do_today.json and survive the 9 AM rebuild (same task id = flag kept).
The email rides the existing GHL credentials (LeadConnector email to the operator's
own contact record) — no SMTP secrets needed.
"""
import hashlib
import os
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import forge_atomic

try:
    from zoneinfo import ZoneInfo
except ImportError:          # very old python — fall back to server-local time
    ZoneInfo = None

HERE = Path(__file__).resolve().parent
STATE = HERE / "marcus_state" / "do_today.json"

TZ_NAME = os.environ.get("FORGE_TODAY_TZ", "America/New_York")
RUN_HOUR = int(os.environ.get("FORGE_TODAY_HOUR", "9"))   # 9 AM Eastern
MAX_PER_KIND = int(os.environ.get("FORGE_TODAY_MAX", "10"))
MAX_TASKS = int(os.environ.get("FORGE_TODAY_CAP", "15"))  # battle plan, not a backlog
CALL_FRESH_DAYS = 5                                       # screened-interested stays a call task this long

# Display metadata the frontend leans on. Priority orders the list (lower = higher).
KINDS = {
    "reply":     {"label": "Text back",  "priority": 1},
    "call":      {"label": "Call",       "priority": 2},
    "approve":   {"label": "Approve",    "priority": 3},
    "checkback": {"label": "Check-back", "priority": 4},
    "ghl":       {"label": "Task",       "priority": 5},
}


def _now_local():
    if ZoneInfo:
        try:
            return datetime.now(ZoneInfo(TZ_NAME))
        except Exception:
            pass
    return datetime.now()


def _today():
    return _now_local().strftime("%Y-%m-%d")


def _tid(kind, key):
    return hashlib.sha1(f"{kind}|{key}".encode()).hexdigest()[:10]


class DoTodayEngine:
    def __init__(self, scout, screener, marcus, ghl_get, ghl_post,
                 location_id, operator_email, ghl_tasks_fn=None):
        self.scout = scout
        self.screener = screener
        self.marcus = marcus
        self.ghl_get = ghl_get
        self.ghl_post = ghl_post
        self.location_id = location_id
        self.operator_email = (operator_email or "").strip()
        self.ghl_tasks_fn = ghl_tasks_fn
        self.lock = threading.RLock()
        self.last_error = None

    # -- persistence ---------------------------------------------------------
    def _load(self):
        try:
            import json
            return json.loads(STATE.read_text())
        except Exception:
            return {}

    def _save(self, d):
        forge_atomic.atomic_write_json(STATE, d)

    # -- collectors (each best-effort: one broken source never kills the list) -
    def _collect(self):
        tasks = []

        def safe(fn):
            try:
                fn()
            except Exception as e:  # noqa: BLE001
                self.last_error = str(e)

        def add(kind, key, title, detail="", contact_id=None, conv_id=None):
            tasks.append({
                "id": _tid(kind, key), "kind": kind,
                "label": KINDS[kind]["label"], "priority": KINDS[kind]["priority"],
                "title": title, "detail": (detail or "")[:160],
                "contactId": contact_id, "convId": conv_id,
            })

        def scout_asap():
            leads = (self.scout.leads("asap") or {}).get("leads", []) if self.scout else []
            for l in leads[:MAX_PER_KIND]:
                # Scout's slim lead: id = convId, contactId = the GHL contact.
                add("reply", l.get("contactId") or l.get("id"),
                    f"Text back {l.get('name') or 'seller'}",
                    l.get("reason") or l.get("lastMessage"),
                    contact_id=l.get("contactId"), conv_id=l.get("id"))

        def marcus_pending():
            props = self.marcus.proposals_list() if self.marcus else []
            for p in props:
                if p.get("status") != "pending":
                    continue
                add("approve", p.get("contactId") or p.get("id"),
                    f"Review & send Marcus's draft to {p.get('name') or 'seller'}",
                    p.get("inbound"), contact_id=p.get("contactId"),
                    conv_id=p.get("conversationId"))

        def screenings():
            if not self.screener:
                return
            now = int(time.time() * 1000)
            fresh_ms = CALL_FRESH_DAYS * 24 * 3600 * 1000
            for cid, r in list(self.screener.screenings.items()):
                rep = r.get("report") or {}
                name = r.get("name") or "seller"
                if r.get("checkBackDue"):
                    add("checkback", cid, f"Send check-back to {name}",
                        rep.get("nurtureDraft"), contact_id=cid, conv_id=r.get("convId"))
                elif (rep.get("interest") == "interested"
                        and now - (r.get("updatedAt") or 0) < fresh_ms):
                    score = rep.get("score")          # Marcus scores 1-10
                    detail = rep.get("summary") or rep.get("notes") or ""
                    dp = getattr(self, "deal_prep", None)
                    if dp is not None:                 # Atlas's anchors arm the call
                        try:
                            a = ((dp.get(cid) or {}).get("prep") or {}).get("anchors") or {}
                            if a.get("opening"):
                                detail = (f"anchors ${a['opening']:,.0f} open / "
                                          f"${a.get('target', 0):,.0f} target / "
                                          f"${a.get('walkaway', 0):,.0f} walk · " + detail)
                        except Exception:  # noqa: BLE001
                            pass
                    add("call", cid,
                        f"Call {name}" + (f" — screened {score}/10, interested" if score else " — screened & interested"),
                        detail,
                        contact_id=cid, conv_id=r.get("convId"))

        def ghl_due():
            if not self.ghl_tasks_fn:
                return
            today = _today()
            for t in (self.ghl_tasks_fn() or {}).get("tasks", []):
                if t.get("completed"):
                    continue
                due = (t.get("dueDate") or "")[:10]
                if not due or due > today:
                    continue                       # only due today or overdue
                who = t.get("contactName") or ""
                add("ghl", t.get("id"), t.get("title") + (f" — {who}" if who else ""),
                    t.get("body"), contact_id=t.get("contactId"))

        safe(scout_asap)
        safe(marcus_pending)
        safe(screenings)
        safe(ghl_due)

        # One row per contact: a hot seller shouldn't show as both "text back" and
        # "call" — keep the highest-priority touch.
        tasks.sort(key=lambda t: (t["priority"], t["title"]))
        seen, out = set(), []
        for t in tasks:
            k = t.get("contactId") or t["id"]
            if k in seen:
                continue
            seen.add(k)
            out.append(t)
        return self._strict_filter(out)

    def _strict_filter(self, tasks):
        """Quality gate: the operator's own contact never makes the list, and every
        seller-touch task must pass a READ-THE-THREAD legit-interest verdict
        (legit_check) before it earns a slot. GHL tasks (operator-created) skip the
        verdict. Capped so the list stays a battle plan, not a backlog."""
        try:
            import legit_check
        except Exception:  # noqa: BLE001
            return tasks[:MAX_TASKS]
        me = (self.operator_email or "").split("@")[0].lower()
        out = []
        for t in tasks:
            title_l = (t.get("title") or "").lower()
            if me and me in title_l:                 # don't tell me to text myself
                continue
            if t["kind"] != "ghl" and t.get("convId"):
                v = legit_check.verdict(self.scout, t.get("convId"), t.get("title"))
                if not v.get("legit"):
                    continue
                if v.get("reason") and not t.get("detail"):
                    t["detail"] = v["reason"][:160]
            out.append(t)
            if len(out) >= MAX_TASKS:
                break
        return out

    # -- build / view / check --------------------------------------------------
    def build(self, email=False):
        with self.lock:
            d = self._load()
            prev = {t["id"]: t for t in d.get("tasks", [])} if d.get("date") == _today() else {}
            fresh = self._collect()
            for t in fresh:
                old = prev.get(t["id"])
                if old and old.get("done"):
                    t["done"], t["doneAt"] = True, old.get("doneAt")
            d = {"date": _today(), "generatedAt": int(time.time() * 1000),
                 "emailedAt": d.get("emailedAt") if d.get("date") == _today() else None,
                 "tasks": fresh}
            self._save(d)
        if email:
            self._email_digest(d)
        return self.view()

    def view(self):
        with self.lock:
            d = self._load()
            if d.get("date") != _today() or "tasks" not in d:
                return self.build(email=False)
            tasks = d.get("tasks", [])
            return {"date": d.get("date"), "generatedAt": d.get("generatedAt"),
                    "emailedAt": d.get("emailedAt"), "lastError": self.last_error,
                    "emailTo": self.operator_email or None,
                    "doneCount": sum(1 for t in tasks if t.get("done")),
                    "total": len(tasks), "tasks": tasks}

    def check(self, task_id, done=True):
        with self.lock:
            d = self._load()
            for t in d.get("tasks", []):
                if t["id"] == task_id:
                    t["done"] = bool(done)
                    t["doneAt"] = int(time.time() * 1000) if done else None
                    self._save(d)
                    break
        return self.view()

    # -- the 9 AM email ---------------------------------------------------------
    def _operator_contact_id(self):
        """Find-or-create the operator's own GHL contact (email digests ride GHL's
        LeadConnector email — no SMTP secrets on the box)."""
        res = self.ghl_post("/contacts/upsert", {
            "locationId": self.location_id, "email": self.operator_email,
            "firstName": "Yahjair", "lastName": "(Operator)",
            "source": "forge-do-today"})
        c = res.get("contact") or res
        return c.get("id")

    def _email_digest(self, d):
        if not self.operator_email:
            self.last_error = "no GHL_USER_EMAIL in ghl.env — digest email skipped"
            return
        try:
            cid = self._operator_contact_id()
            if not cid:
                raise RuntimeError("could not upsert operator contact")
            # Email rides a conversation, same as every other GHL message.
            convs = self.ghl_get("/conversations/search",
                                 {"locationId": self.location_id, "contactId": cid})
            clist = convs.get("conversations", []) or []
            if clist:
                conv_id = clist[0]["id"]
            else:
                new = self.ghl_post("/conversations/",
                                    {"locationId": self.location_id, "contactId": cid})
                conv_id = (new.get("conversation", {}) or {}).get("id") or new.get("id")
            tasks = d.get("tasks", [])
            nice = _now_local().strftime("%A, %B %-d")
            payload = {
                "type": "Email", "contactId": cid,
                "subject": f"DO TODAY — {len(tasks)} moves · {nice}",
                "emailTo": self.operator_email,
                "html": self._digest_html(tasks, nice),
            }
            if conv_id:
                payload["conversationId"] = conv_id
            self.ghl_post("/conversations/messages", payload)
            with self.lock:
                cur = self._load()
                cur["emailedAt"] = int(time.time() * 1000)
                self._save(cur)
            self.last_error = None
        except Exception as e:  # noqa: BLE001
            self.last_error = f"email: {e}"
        # Belt-and-suspenders: same digest hits Telegram via the bus.
        try:
            import agent_bus
            top = "\n".join(f"• {t['label']}: {t['title']}" for t in d.get("tasks", [])[:8])
            agent_bus.send("marcus", "all", "alert",
                           f"☀️ DO TODAY — {len(d.get('tasks', []))} moves on the board:\n{top}",
                           {"type": "do_today"})
        except Exception:
            pass

    def _digest_html(self, tasks, nice_date):
        colors = {"reply": "#EF4444", "call": "#22C55E", "approve": "#4F7CFF",
                  "checkback": "#F59E0B", "ghl": "#8B5CF6"}
        rows = []
        for t in tasks:
            c = colors.get(t["kind"], "#4F7CFF")
            detail = f"<div style='color:#94A3B8;font-size:12px;margin-top:2px'>{t['detail']}</div>" if t.get("detail") else ""
            rows.append(
                f"<tr><td style='padding:10px 12px;border-bottom:1px solid #1E293B'>"
                f"<span style='display:inline-block;background:{c}22;color:{c};font-size:11px;"
                f"font-weight:700;padding:2px 8px;border-radius:4px;margin-right:8px'>{t['label'].upper()}</span>"
                f"<span style='color:#E2E8F0;font-size:14px;font-weight:600'>{t['title']}</span>{detail}</td></tr>")
        body = "".join(rows) or ("<tr><td style='padding:18px 12px;color:#94A3B8'>"
                                 "Board's clear — nothing waiting on you this morning.</td></tr>")
        return (
            f"<div style='background:#0B1220;padding:28px;font-family:-apple-system,Segoe UI,sans-serif'>"
            f"<div style='max-width:560px;margin:0 auto'>"
            f"<div style='color:#4F7CFF;font-size:12px;font-weight:800;letter-spacing:2px'>FORGE REI OS</div>"
            f"<h1 style='color:#F8FAFC;font-size:22px;margin:6px 0 2px'>Do Today — {nice_date}</h1>"
            f"<div style='color:#94A3B8;font-size:13px;margin-bottom:18px'>{len(tasks)} moves on the board. "
            f"Check them off on the dashboard.</div>"
            f"<table style='width:100%;border-collapse:collapse;background:#0F172A;"
            f"border:1px solid #1E293B;border-radius:10px'>{body}</table>"
            f"</div></div>")

    # -- the 9 AM loop ------------------------------------------------------------
    def _seconds_until_run(self):
        now = _now_local()
        nxt = now.replace(hour=RUN_HOUR, minute=0, second=0, microsecond=0)
        if nxt <= now:
            nxt += timedelta(days=1)
        return max(60, (nxt - now).total_seconds())

    def run_forever(self):
        while True:
            try:
                time.sleep(self._seconds_until_run())
                # Clean house first: judge every tagged thread, demote the sellers who
                # aren't actually interested — THEN build today's list from what's left.
                # Verdicts cache per thread, so the build's own gate re-uses them free.
                try:
                    import legit_check
                    legit_check.audit_tagged(self.scout, self.screener)
                except Exception as e:  # noqa: BLE001
                    self.last_error = f"legit audit: {e}"
                self.build(email=True)
                # Marcus (lead agent) reads the fresh board + issues the day's orders.
                try:
                    import marcus_lead
                    marcus_lead.directives(self.scout, self.screener, self.marcus,
                                           self, trigger="morning")
                except Exception as e:  # noqa: BLE001
                    self.last_error = f"directives: {e}"
            except Exception as e:  # noqa: BLE001
                self.last_error = str(e)
                time.sleep(300)

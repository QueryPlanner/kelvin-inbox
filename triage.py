"""Replay Kelvin's inbox locally. No mailbox, external calls or ticket writes."""

import argparse
import json
import re
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta, timezone
from html import escape
from pathlib import Path
from string import Template

ROOT = Path(__file__).resolve().parent
IST = timezone(timedelta(hours=5, minutes=30))
REFERENCE = re.compile(r"\bsr[- ]?([0-9]+)\b(?![-/][\w])", re.I)
# Unknown words send a request to a person. Only a small status vocabulary
# can reach the templates, even if an exception rule misses a new intent.
STATUS_WORDS = set(
    """
    a again any can confirm confirmed could date for from fridge hai happen hi i is
    it kab kal leave me mera my need of or please rahe repair request scheduled
    se service share status take technician tell thanks the ticket to tomorrow update
    visit wait when will work you aayega batao bhaiya hain hoga kar ka not
""".split()
)
STATUS_INTENT = re.compile(r"\b(status|update|when|where|kab|date|scheduled|confirmed)\b")
# Order matters. Identify hazards even in messages that also contain private data.
RULES = [
    (
        "Safety",
        "Burning, smoke or heat",
        r"\b(burn\w*|smok\w*|fire|flames?|overheat\w*)\b",
        "Page the safety lead now. Use the approved incident procedure and check for injury.",
    ),
    (
        "Safety",
        "Possible appliance hazard",
        r"\b(spark\w*|shock\w*|unsafe|safe to use)\b",
        "Page the safety lead now. Use the approved incident procedure and check for injury.",
    ),
    (
        "Restricted",
        "Sensitive document or number",
        r"\b(aadhaa?r|aadhar|passport|pan card|otp|bank account)\b|(?:\d[ -]?){10,}",
        "Limit access to the original. Ask the privacy lead to review collection and retention before processing the claim.",
    ),
    (
        "Escalate",
        "Technician conduct",
        r"\b(rude|cash|misconduct|behaviou?r|bribe|harass\w*)\b",
        "Refer to the service manager. Preserve the complaint and check the charge against policy.",
    ),
    (
        "Escalate",
        "Service complaint",
        r"\b(leak\w*|consumer forum|legal|complaint|lawyer)\b",
        "Ask the service lead to check for a hazard and review prior visits, even if the case is closed.",
    ),
    (
        "Review",
        "Cancellation request",
        r"\bcancel\w*\b",
        "Verify the requester and check dispatch before changing the booking. No cancellation has been made.",
    ),
    (
        "Review",
        "Refund enquiry",
        r"\b(refund\w*|money back)\b",
        "Ask returns to verify the order, pickup and payment record. The service export cannot establish a refund date.",
    ),
    (
        "Review",
        "Supplier invoice",
        r"\binvoice\b.*\b(overdue|payment)\b",
        "Route to accounts payable for supplier verification. Keep it out of customer support replies.",
    ),
    (
        "Review",
        "Sales enquiry",
        r"\b(partnership|sales pitch)\b",
        "Route to business development for screening.",
    ),
    (
        "Review",
        "Installation request",
        r"\binstall\w*\b",
        "Ask bookings to check coverage and the purchase channel before offering a visit.",
    ),
]
ORDER = ["Safety", "Escalate", "Restricted", "Dispatch", "Review", "Related", "Draft"]


def local(value):
    stamp = datetime.fromisoformat(value)
    if stamp.utcoffset() is None:
        raise ValueError("Expected a timezone offset")
    return stamp.astimezone(IST)


def read_message(message):
    text = (message["subject"] + " " + message["body"]).lower()
    numbers = set(REFERENCE.findall(text))
    valid = len(numbers) == 1 and len(next(iter(numbers))) == 5
    ref = "SR-" + next(iter(numbers)) if valid else None
    matches = [
        (lane, reason, action)
        for lane, reason, pattern, action in RULES
        if re.search(pattern, text, re.S)
    ]
    matches.sort(key=lambda hit: ORDER.index(hit[0]))
    return text, ref, matches


def scheduled(ticket, received):
    try:
        day = date.fromisoformat(ticket["visit_date"])
        if not re.fullmatch(r"\d{2}:\d{2}-\d{2}:\d{2}", ticket["slot"]):
            return None
        start, end = map(time.fromisoformat, ticket["slot"].split("-"))
        if start >= end:
            return None
    except (ValueError, TypeError, KeyError):
        return None
    return (day - received.date()).days, f"{day:%d %b %Y}, {start:%H:%M}–{end:%H:%M} IST"


def status_draft(ticket, text, received):
    """Return a provisional reply or the reason an agent must take over."""
    ref = ticket["ticket"]
    hindi = bool(re.search(r"\bkab\b", text))
    status = ticket.get("status")
    if status == "scheduled":
        visit = scheduled(ticket, received)
        if visit:
            days, window = visit
            if days <= 0:
                return (
                    "Dispatch",
                    "Visit today or earlier",
                    f"Exported window: {window}. Check live dispatch and prior contacts before giving an arrival time.",
                    None,
                )
            reply = (
                f"Namaste, {ref} ke liye visit {window} par scheduled hai."
                if hindi
                else f"Your service visit for {ref} is scheduled for {window}."
            )
            return (
                "Draft",
                "Scheduled visit",
                "Check the date and time against live dispatch.",
                reply,
            )
    elif (
        status in {"unassigned", "awaiting_part"}
        and ticket.get("visit_date") is None
        and ticket.get("slot") is None
    ):
        if status == "unassigned":
            reply = (
                f"Namaste, {ref} ke liye abhi technician assign nahi hua hai. Visit ka samay abhi tay nahi hai."
                if hindi
                else f"A technician has not yet been assigned to {ref}. There is no visit time on file."
            )
            return "Draft", "Unassigned", "Check for a new assignment before replying.", reply
        return (
            "Draft",
            "Waiting for a part",
            "Check for a parts update. Do not estimate delivery.",
            f"We’re waiting for a part for {ref}. There’s no visit date on file yet.",
        )
    return (
        "Review",
        "No reliable schedule",
        "Check the service record and resolve missing or conflicting details.",
        None,
    )


def decide(text, ref, matches, records, received, exported):
    if matches:
        lane, reason, action = matches[0]
        return lane, reason, action, None
    if not ref or re.search(r"\bsr", REFERENCE.sub("", text)):
        return (
            "Review",
            "Check reference",
            "Request one complete service ID through a verified channel. Never infer missing digits.",
            None,
        )
    if len(records) != 1:
        return (
            "Review",
            "No unique ticket",
            "Look up the exact reference in the live system. Do not substitute a similar ID.",
            None,
        )
    if received < exported or received.date() != exported.date():
        return "Review", "Snapshot out of date", "Get a matching snapshot for this message.", None
    words = set(re.findall(r"\w+", REFERENCE.sub("", text)))
    # A same-day dispatch question needs attention even with unusual wording.
    ticket = records[0]
    result = status_draft(ticket, text, received)
    if result[0] != "Dispatch" and (words - STATUS_WORDS or not STATUS_INTENT.search(text)):
        return (
            "Review",
            "Unclear request",
            "Read the original and identify the request before responding.",
            None,
        )
    return result


def replay(data):
    snapshot = data["open_tickets_export"]
    exported = local(snapshot["exported_at"])
    tickets = defaultdict(list)
    for ticket in snapshot["tickets"]:
        tickets[ticket["ticket"]].append(ticket)

    rows, groups, seen = [], defaultdict(list), set()
    for message in sorted(data["inbox"], key=lambda m: local(m["received"])):
        mid = message["id"]
        if not re.fullmatch(r"m[0-9]+", mid) or mid in seen:
            raise ValueError("Missing, malformed or duplicate message ID")
        seen.add(mid)
        received = local(message["received"])
        text, ref, matches = read_message(message)
        records = tickets.get(ref, [])
        lane, reason, action, draft = decide(text, ref, matches, records, received, exported)
        row = dict(
            id=mid,
            received=received.isoformat(),
            ticket=ref,
            lane=lane,
            reason=reason,
            action=action,
            draft=draft,
            related=[],
            restricted=any(hit[0] == "Restricted" for hit in matches),
            status=records[0].get("status") if len(records) == 1 else None,
        )
        rows.append(row)
        if ref:
            groups[ref].append(row)

    # Ticket equality is a clue, never proof of a shared customer or thread.
    for group in groups.values():
        blocked = any(row["lane"] != "Draft" for row in group)
        for row in group:
            row["related"] = [other["id"] for other in group if other is not row]
            if row["draft"] and (blocked or row is not group[-1]):
                row.update(
                    lane="Related",
                    reason="Repeated reference",
                    draft=None,
                    action="Compare the original senders and conversation history before deciding who needs a reply.",
                )
    return {"exported_at": exported.isoformat(), "messages": rows}


def render(report):
    rows = report["messages"]
    counts = Counter(r["lane"] for r in rows)
    filters = {
        "all": ("All", len(rows)),
        "priority": ("Priority", sum(counts[k] for k in ORDER[:4])),
        "manual": ("Review", counts["Review"] + counts["Related"]),
        "draft": ("Drafts", counts["Draft"]),
    }
    buttons = "".join(
        f'<input type="radio" name="filter" id="{key}" {"checked" if key == "all" else ""}>'
        f'<label for="{key}">{name} <b>{count}</b></label>'
        for key, (name, count) in filters.items()
    )
    entries = []
    for row in sorted(rows, key=lambda r: ORDER.index(r["lane"])):
        lane = row["lane"]
        kind = "priority" if lane in ORDER[:4] else "draft" if row["draft"] else "manual"
        status = escape((row["status"] or "").replace("_", " "))
        ref = row["ticket"] or (
            "Check ID" if row["reason"] == "Check reference" else "No service ID"
        )
        related = ", ".join(row["related"])
        extra = (
            f"<p>Also mentions this ticket: {related}. Verify each sender separately.</p>"
            if related
            else ""
        )
        if row["restricted"]:
            extra += "<p><strong>Restricted content.</strong> Keep personal details in the original secure inbox.</p>"
        if row["draft"]:
            extra += (
                f'<label>Proposed reply for {row["id"]}<textarea spellcheck="false">'
                f"{escape(row['draft'])}</textarea></label>"
            )
        stamp = local(row["received"])
        entries.append(f"""
        <details class="{kind}" {"open" if lane == "Safety" else ""}>
          <summary><span class="ident">{row["id"]} <time>{stamp:%H:%M}</time></span>
            <strong class="lane">{lane}</strong><span class="reason">{row["reason"]}</span>
            <span class="ticket">{ref}</span><span class="chevron" aria-hidden="true"></span></summary>
          <div class="body"><p>{row["action"]}</p>
            <p class="meta">{stamp:%d %b %Y · %H:%M} IST &nbsp; / &nbsp; Export status: {status or "unavailable"}</p>
            {extra}</div>
        </details>""")
    return Template((ROOT / "queue.html").read_text(encoding="utf-8")).substitute(
        exported=f"{local(report['exported_at']):%d %b %Y · %H:%M} IST",
        buttons=buttons,
        entries="".join(entries),
        total=len(rows),
        drafts=counts["Draft"],
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", nargs="?", type=Path, default=ROOT / "client-inbox.json")
    parser.add_argument("--out", type=Path, default=Path("output"))
    args = parser.parse_args()
    report = replay(json.loads(args.source.read_text(encoding="utf-8")))
    files = {
        "decisions.json": json.dumps(report, indent=2, ensure_ascii=False) + "\n",
        "review.html": render(report),
    }
    args.out.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        path = args.out / name
        if path.exists():
            if path.read_bytes() != content.encode():
                parser.error(f"{path} differs. Supply a fresh --out directory.")
        else:
            with path.open("x", encoding="utf-8", newline="\n") as handle:
                handle.write(content)
    print(f"{len(report['messages'])} messages · 0 sent · Open {args.out / 'review.html'}")


if __name__ == "__main__":
    main()

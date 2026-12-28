"""Hot leads: the daily Telegram reminder and the /leads and /note commands.
Plain file handling only (no Claude): the list lives in hot_leads.md."""
import json
import re
from datetime import datetime, timedelta
from pathlib import Path

from config import OWNER

HERE = Path(__file__).resolve().parent
LEADS = HERE / "hot_leads.md"
STATE = HERE / "reminder_state.json"
TZ = datetime.now().astimezone().tzinfo   # your computer's time zone
DAY_STARTS_AT_HOUR = 4


def today_key():
    return (datetime.now(TZ) - timedelta(hours=DAY_STARTS_AT_HOUR)).date().isoformat()


def due_today():
    try:
        return json.loads(STATE.read_text(encoding="utf-8")).get("last_day") != today_key()
    except Exception:
        return True


def mark_sent():
    STATE.write_text(json.dumps({"last_day": today_key()}), encoding="utf-8")


def parse():
    """-> list of (name, next_step, notes[list of str])"""
    text = LEADS.read_text(encoding="utf-8") if LEADS.exists() else ""
    leads = []
    for block in re.split(r"^## +", text, flags=re.M)[1:]:
        lines = block.splitlines()
        name = lines[0].strip()
        nxt, notes, in_notes = "", [], False
        for l in lines[1:]:
            s = l.strip()
            if s.lower().startswith("- next step:"):
                nxt, in_notes = s.split(":", 1)[1].strip(), False
            elif s.lower().startswith("- notes:"):
                in_notes = True
                rest = s.split(":", 1)[1].strip()
                if rest:
                    notes.append(rest)
            elif in_notes and s.startswith("-"):
                notes.append(s.lstrip("- ").strip())
        leads.append((name, nxt, notes))
    return leads


def reminder_text():
    leads = parse()
    if not leads:
        return "Hot leads: the list is empty (Jarvis\\hot_leads.md)."
    now = datetime.now(TZ)
    out = [f"☀️ Good morning {OWNER}. Hot leads to follow up today ({now:%a %d %b}):", ""]
    for i, (name, nxt, notes) in enumerate(leads, 1):
        out.append(f"{i}. {name}")
        out.append(f"   Next: {nxt or 'follow up'}")
        if notes:
            out.append(f"   Last: {notes[-1]}")
    out += ["", "Reply /note <lead> <what happened> to log a follow-up. /leads to see this again."]
    return "\n".join(out)


def add_note(arg):
    """'/note Acme met the director' -> appends a dated note under the matching lead. Returns a reply."""
    arg = arg.strip()
    if not arg:
        return "Usage: /note <lead> <what happened>, e.g. /note Acme called the director, meeting Friday"
    names = [n for n, _, _ in parse()]
    hit = None
    for n in sorted(names, key=len, reverse=True):          # longest name first ("Acme Corp" before "Acme")
        if arg.lower().startswith(n.lower()):
            hit, note = n, arg[len(n):].strip(" :-,")
            break
    if not hit:                                             # first word as a short name: "acme ..."
        first, _, rest = arg.partition(" ")
        first = first.strip(":,-.")
        cands = [n for n in names if n.lower().startswith(first.lower())]
        if len(cands) == 1:
            hit, note = cands[0], rest.strip(" :-,")
    if not hit:
        return f"Which lead? I have: {', '.join(names)}."
    if not note:
        return f"What happened with {hit}?"
    text = LEADS.read_text(encoding="utf-8")
    m = re.search(rf"^## +{re.escape(hit)}\s*$", text, flags=re.M)
    nxt = re.search(r"^## ", text[m.end():], flags=re.M)
    end = m.end() + nxt.start() if nxt else len(text)
    block = text[m.end():end].rstrip("\n")
    line = f"  - {datetime.now(TZ):%d %b}: {note}"
    if "- Notes:" in block:
        block = block + "\n" + line
    else:
        block = block + "\n- Notes:\n" + line
    LEADS.write_text(text[:m.end()] + block + "\n\n" + text[end:].lstrip("\n"), encoding="utf-8")
    return f"Noted for {hit}: {note}"

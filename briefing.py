"""
Jarvis morning briefing.

collect_facts()  -> hard facts gathered locally, read-only (date, time since the last
                    briefing, optional ElevenLabs credits). Add your own sources here.
make_briefing()  -> Claude reads those facts + the status files listed in STATUS_FILES
                    and writes a short spoken briefing. Returns (text, session_id, facts).

Plays on the first Jarvis start of each day. Test on its own:
    .venv\\Scripts\\python.exe briefing.py          (--facts for the facts only)
"""
import json
import subprocess
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from config import OWNER, WORKDIR, read_env

HERE = Path(__file__).resolve().parent
STATE_FILE = HERE / "briefing_state.json"
OUT_DIR = HERE / "briefings"
TZ = datetime.now().astimezone().tzinfo   # your computer's time zone
DAY_STARTS_AT_HOUR = 4                    # a session after midnight but before 4 AM still counts as "yesterday"

# Files Claude reads for the briefing: project status notes, content calendars, to-do lists.
# Paths are relative to the work folder. Missing files are skipped.
STATUS_FILES = {
    "Hot leads / follow-ups": HERE / "hot_leads.md",
    # "My YouTube channel": WORKDIR / "YouTube" / "PROJECT_STATUS.md",
    # "Client X": WORKDIR / "Client X" / "status.md",
}


# ---------------------------------------------------------------- state
def briefing_day(now=None):
    now = now or datetime.now(TZ)
    return (now - timedelta(hours=DAY_STARTS_AT_HOUR)).date().isoformat()


def load_state():
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_state(state):
    STATE_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")


def due_today():
    return load_state().get("last_day") != briefing_day()


def mark_done(text, facts=""):
    """Keep a dated record: what Jarvis said + the raw facts it was based on."""
    now = datetime.now(TZ)
    save_state({"last_day": briefing_day(now), "last_at_utc": datetime.now(timezone.utc).isoformat()})
    OUT_DIR.mkdir(exist_ok=True)
    (OUT_DIR / f"{now:%Y-%m-%d}.md").write_text(
        f"# Briefing {now:%d %b %Y %I:%M %p}\n\n{text}\n\n## Raw facts\n\n{facts}\n", encoding="utf-8")


# ---------------------------------------------------------------- sources
def http_json(url, headers=None, timeout=20):
    req = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def eleven_credits():
    """Optional: set ELEVENLABS_API_KEY in .env to hear how many voice credits are left."""
    key = read_env().get("ELEVENLABS_API_KEY")
    if not key:
        return None
    s = http_json("https://api.elevenlabs.io/v1/user/subscription", headers={"xi-api-key": key})
    left = s["character_limit"] - s["character_count"]
    reset = datetime.fromtimestamp(s["next_character_count_reset_unix"], TZ)
    return f"ElevenLabs ({s['tier']}): {left:,} of {s['character_limit']:,} credits left, resets {reset:%d %b}."


def collect_facts():
    state = load_state()
    now = datetime.now(TZ)
    last = state.get("last_at_utc")
    last_txt = datetime.fromisoformat(last).astimezone(TZ).strftime("%a %d %b %I:%M %p") if last else "never"
    parts = [f"Now: {now:%A %d %B %Y, %I:%M %p}. Last briefing: {last_txt}."]
    # Add your own read-only sources here (a database, an inbox search, an API) as more text parts.
    try:
        credits = eleven_credits()
        if credits:
            parts.append(credits)
    except Exception as e:
        parts.append(f"ElevenLabs: could not check ({e.__class__.__name__}).")
    return "\n\n".join(parts)


# ---------------------------------------------------------------- the briefing itself
BRIEF_PROMPT = """Write {owner}'s morning briefing. It will be read aloud by Jarvis (an English text-to-speech voice).

START FROM SCRATCH: this briefing is about what is NEW since the last briefing, plus what needs action now.
Do not recap history and do NOT read old briefings (Jarvis\\briefings) or jarvis.log.
{owner} asks for older data when they want it.

FACTS (fresh read just now; trust these):
{facts}

STATUS FILES: read these and pick out what is new, what is due today, and what is stuck:
{files}
If a file's info looks stale, say "per the status file".

FORMAT (strict):
- Start with a one-line greeting that fits the time of day.
- Then one short section per status file, in the order listed.
- End with the top one to three things that need {owner}'s decision or action today.
- Spoken English, plain sentences, no markdown, lists, URLs, file paths or emoji. Say numbers naturally.
- 120 to 200 words. Nothing new in a section? Say so in a few words.
- Never invent numbers; if something could not be checked, say so briefly."""


def make_briefing(claude_exe, system_prompt=""):
    facts = collect_facts()
    files = "\n".join(f"- {name}: {path}" for name, path in STATUS_FILES.items() if Path(path).exists()) or "- (none set up yet)"
    cmd = [claude_exe, "-p", "--output-format", "json", "--allowedTools", "Read,Glob,Grep"]
    if system_prompt:
        cmd += ["--append-system-prompt", system_prompt]
    r = subprocess.run(cmd, input=BRIEF_PROMPT.format(owner=OWNER, facts=facts, files=files), capture_output=True,
                       text=True, encoding="utf-8", cwd=str(WORKDIR), timeout=420,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    data = json.loads(r.stdout.strip().splitlines()[-1])
    text = (data.get("result") or "").strip()
    if data.get("is_error") or not text:
        raise RuntimeError(f"Claude returned no briefing: {r.stderr[-300:]}")
    return text, data.get("session_id"), facts


if __name__ == "__main__":
    import sys
    if "--facts" in sys.argv:
        print(collect_facts())
    else:
        sys.path.insert(0, str(HERE))
        from jarvis import Brain, SYSTEM_PROMPT
        t = time.time()
        text, sid, facts = make_briefing(Brain._find_claude(), SYSTEM_PROMPT)
        print(facts, "\n\n=== BRIEFING ===\n", text, f"\n\n({time.time() - t:.0f}s)")

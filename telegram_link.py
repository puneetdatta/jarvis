"""
Jarvis on Telegram: message Jarvis from your phone while the computer is on.

- Only ONE chat is ever answered: the owner, linked once with a 6-digit code shown on the Jarvis panel.
  Everyone else is ignored silently.
- Text and voice notes (transcribed locally on the computer). Replies come back as text.
- Same read-only rules as voice mode: it can read files and search, never send/post/delete/buy.
- Commands: /briefing (today's briefing), /new (fresh conversation), /help.
Token + owner live in Jarvis\\.env (TELEGRAM_BOT_TOKEN, TELEGRAM_OWNER_CHAT_ID). Never printed.
"""
import io
import json
import random
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENV = HERE / ".env"
API = "https://api.telegram.org"
MAX_AGE_SEC = 10 * 60          # ignore messages that waited longer than this (laptop was off)
REMINDER_EARLIEST_HOUR = 7     # daily hot-leads message: first moment the computer is on, never before 7 AM


def _ssl_context():
    # Windows only fetches some root certificates on demand, so Python's view of the store can lack
    # Telegram's GoDaddy root. certifi's standard bundle has it; verification stays fully on.
    import ssl
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


SSL_CTX = _ssl_context()

from config import OWNER, read_env

PHONE_PROMPT = f"""You are Jarvis, {OWNER}'s personal assistant, running on top of Claude Code in their work folder on their computer.
{OWNER} is messaging you from their phone on Telegram, so:
- Reply in clear, short text. Short lists are fine; no tables, no long code blocks. Keep most replies under 120 words unless asked for detail.
- Reply in the same language mix {OWNER} writes in.
- Always answer from fresh data. Past briefings live in Jarvis\\briefings; read them only when asked about earlier days.
You can read files in the work folder and search the web. From the phone you must NOT send emails or messages, post, buy,
delete, or change files or settings. If asked, say briefly what you would do and that {OWNER} should confirm it in Claude Code on the computer."""


def decode_to_16k(raw):
    """Telegram voice note (ogg/opus, or any audio) -> 16 kHz mono float32 for Whisper.
    Uses PyAV directly: faster-whisper's own decode_audio breaks on newer PyAV versions."""
    import av
    import numpy as np
    out = []
    with av.open(io.BytesIO(raw), mode="r") as container:
        resampler = av.AudioResampler(format="s16", layout="mono", rate=16000)
        for frame in container.decode(audio=0):
            for f in resampler.resample(frame):
                out.append(f.to_ndarray().reshape(-1))
        for f in resampler.resample(None):            # flush
            out.append(f.to_ndarray().reshape(-1))
    pcm = np.concatenate(out) if out else np.zeros(0, np.int16)
    return pcm.astype(np.float32) / 32768.0


def save_owner(chat_id):
    lines = [l for l in (ENV.read_text(encoding="utf-8").splitlines() if ENV.exists() else [])
             if not l.startswith("TELEGRAM_OWNER_CHAT_ID")]
    lines.append(f"TELEGRAM_OWNER_CHAT_ID={chat_id}")
    ENV.write_text("\n".join(lines) + "\n", encoding="utf-8")


class TelegramLink:
    def __init__(self, ears, brain_cls, log, show):
        env = read_env()
        self.token = "".join(env.get("TELEGRAM_BOT_TOKEN", "").split())   # tokens never contain spaces
        self.owner = env.get("TELEGRAM_OWNER_CHAT_ID", "")
        self.ears, self.show = ears, show
        # never let the token reach the log, whatever an error message contains
        self.log = lambda msg: log(str(msg).replace(self.token, "<token>") if self.token else str(msg))
        self.brain = brain_cls(PHONE_PROMPT)
        self.pair_code = None
        self.offset = None

    @property
    def configured(self):
        return bool(self.token)

    # ---- Telegram API (urllib only)
    def _call(self, method, params=None, timeout=70):
        data = urllib.parse.urlencode(params or {}).encode()
        req = urllib.request.Request(f"{API}/bot{self.token}/{method}", data=data)
        with urllib.request.urlopen(req, timeout=timeout, context=SSL_CTX) as r:
            out = json.loads(r.read().decode())
        if not out.get("ok"):
            raise RuntimeError(f"Telegram {method} failed: {out.get('description')}")
        return out["result"]

    def send(self, chat_id, text):
        text = text or "(empty reply)"
        for i in range(0, len(text), 3900):
            self._call("sendMessage", {"chat_id": chat_id, "text": text[i:i + 3900]})

    def _typing(self, chat_id, stop):
        while not stop.is_set():
            try:
                self._call("sendChatAction", {"chat_id": chat_id, "action": "typing"}, timeout=10)
            except Exception:
                pass
            stop.wait(4.5)

    # ---- main loop
    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        try:
            me = self._call("getMe", timeout=20)
            self.log(f"telegram: connected as @{me.get('username')}")
        except Exception as e:
            self.log(f"telegram: cannot connect ({e.__class__.__name__}: {e})")
            return
        if not self.owner:
            self.pair_code = f"{random.randint(0, 999999):06d}"
            self.show(f"Telegram: send {self.pair_code} to your bot to link your phone")
            self.log("telegram: waiting for pairing code (shown on the panel)")
        while True:
            self._maybe_morning_reminder()
            try:
                params = {"timeout": 50, "allowed_updates": json.dumps(["message"])}
                if self.offset:
                    params["offset"] = self.offset
                for upd in self._call("getUpdates", params):
                    self.offset = upd["update_id"] + 1
                    msg = upd.get("message") or {}
                    try:
                        self._handle(msg)
                    except Exception as e:
                        self.log(f"telegram: error handling message: {e!r}")
                        if str(msg.get("chat", {}).get("id")) == self.owner:
                            self.send(self.owner, "Sorry, something went wrong on the computer. Check jarvis.log.")
            except Exception as e:
                self.log(f"telegram: poll error {e.__class__.__name__}; retrying in 15 s")
                time.sleep(15)

    def _maybe_morning_reminder(self):
        """Hot-leads reminder: once a day, as soon as the computer is on (not before 7 AM)."""
        import hot_leads
        from datetime import datetime
        if not self.owner or not hot_leads.due_today() or datetime.now(hot_leads.TZ).hour < REMINDER_EARLIEST_HOUR:
            return
        try:
            self.send(self.owner, hot_leads.reminder_text())
            hot_leads.mark_sent()
            self.log("telegram: sent hot-leads reminder")
        except Exception as e:
            self.log(f"telegram: reminder failed ({e.__class__.__name__}), will retry")

    def _handle(self, msg):
        chat_id = str(msg.get("chat", {}).get("id", ""))
        if not chat_id or msg.get("chat", {}).get("type") != "private":
            return
        text = (msg.get("text") or "").strip()

        if not self.owner:                      # pairing: the 6-digit code from the panel, nothing else
            if self.pair_code and text.replace("/start", "").strip() == self.pair_code:
                self.owner = chat_id
                save_owner(chat_id)
                self.pair_code = None
                self.show("Telegram linked to your phone")
                self.log("telegram: paired with owner chat")
                self.send(chat_id, "Linked. I'm Jarvis on your computer. Message me or send a voice note.\n"
                                   "/briefing for today's briefing, /new for a fresh conversation.")
            return
        if chat_id != self.owner:               # strangers: ignore silently
            return
        if time.time() - msg.get("date", 0) > MAX_AGE_SEC:
            self.send(chat_id, "I was offline when you sent that. Please ask again.")
            return

        if text in ("/start", "/help"):
            self.send(chat_id, "Message me or send a voice note.\n/briefing: today's briefing\n/leads: hot leads\n"
                               "/note <lead> <what happened>: log a follow-up\n/new: fresh conversation")
            return
        if text == "/new":
            self.brain.session_id = None
            self.send(chat_id, "Fresh conversation started.")
            return
        if text == "/briefing":
            self._briefing(chat_id)
            return
        if text == "/leads":
            import hot_leads
            self.send(chat_id, hot_leads.reminder_text())
            return
        if text.startswith("/note"):
            import hot_leads
            self.send(chat_id, hot_leads.add_note(text[len("/note"):]))
            return

        heard = ""
        if msg.get("voice") or msg.get("audio"):
            heard = self._transcribe(msg.get("voice") or msg.get("audio"))
            if not heard:
                self.send(chat_id, "I couldn't make out that voice note.")
                return
            text = heard
        if not text:
            self.send(chat_id, "I can read text and voice notes.")
            return

        self.log(f"telegram in: {text}")
        stop = threading.Event()
        threading.Thread(target=self._typing, args=(chat_id, stop), daemon=True).start()
        try:
            answer = self.brain.ask(text)
        finally:
            stop.set()
        self.log(f"telegram out: {answer}")
        self.send(chat_id, (f"🎙 “{heard}”\n\n" if heard else "") + answer)

    def _transcribe(self, voice):
        info = self._call("getFile", {"file_id": voice["file_id"]}, timeout=20)
        url = f"{API}/file/bot{self.token}/{info['file_path']}"
        with urllib.request.urlopen(url, timeout=60, context=SSL_CTX) as r:
            raw = r.read()
        return self.ears.transcribe(decode_to_16k(raw))

    def _briefing(self, chat_id):
        import briefing
        from datetime import datetime
        today = briefing.OUT_DIR / f"{datetime.now(briefing.TZ):%Y-%m-%d}.md"
        if today.exists():
            text = today.read_text(encoding="utf-8").split("## Raw facts")[0].strip()
            self.send(chat_id, text)
            return
        self.send(chat_id, "Preparing today's briefing, about 3 minutes ...")
        text, sid, facts = briefing.make_briefing(self.brain.claude, PHONE_PROMPT)
        briefing.mark_done(text, facts)
        self.brain.session_id, self.brain.last_used = sid, time.time()
        self.send(chat_id, text)

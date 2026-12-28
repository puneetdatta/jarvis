"""
Jarvis: a voice assistant on top of Claude Code.

Say "Hey Jarvis" or press Ctrl+Alt+J -> speak -> Jarvis transcribes (local Whisper),
asks Claude Code (running in the parent folder, read-only tools), and answers out loud
with a free local voice (Kokoro). Press the hotkey again while it talks to interrupt.
Right-click the little panel for the menu. Drag it with the left mouse button.
The panel is drawn with Qt (PySide6).
"""
import json
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

import keyboard
import numpy as np
import sounddevice as sd
from PySide6 import QtCore, QtGui, QtWidgets

# ---------------------------------------------------------------- settings
HERE = Path(__file__).resolve().parent
from config import OWNER, OWNER_IPA, WORKDIR  # your name and work folder live in .env

HOTKEY = "ctrl+alt+j"
WAKE_WORD_ON = True                         # say "Hey Jarvis" instead of pressing the hotkey
WAKE_THRESHOLD = 0.5                        # raise (e.g. 0.7) if it wakes up by mistake
WHISPER_MODEL = "small"                     # "base" = faster, "medium" = more accurate but slow
VOICE = "bm_george"                         # Kokoro British male; try "bm_lewis", "am_michael"
VOICE_SPEED = 1.05
SAMPLE_RATE = 16000
SILENCE_STOP_SEC = 1.4                      # stop listening after this much quiet
MAX_RECORD_SEC = 30
NEW_CHAT_AFTER_SEC = 10 * 60                # forget the conversation after 10 idle minutes
CLAUDE_TIMEOUT_SEC = 240
ALLOWED_TOOLS = "Read,Glob,Grep,WebSearch,WebFetch"   # read-only by design

SYSTEM_PROMPT = f"""You are Jarvis, {OWNER}'s personal voice assistant, running on top of Claude Code in their work folder.
Everything you write is read aloud by a text-to-speech voice, so:
- Answer in 1 to 3 short spoken sentences unless asked for detail. Never use markdown, bullet lists, tables, code, URLs, file paths or emoji.
- Always reply in English, even when {OWNER} speaks another language (the voice only speaks English).
- Be calm, warm and slightly witty, like a capable butler. Use their name rarely.
- The speech-to-text may mishear words; guess the sensible meaning, and ask a short question only if truly unclear.
Always answer from fresh data. Past briefings live in Jarvis\\briefings (one file per day, with raw numbers);
read them ONLY when {OWNER} asks about earlier days, e.g. "what did you tell me on Monday".
You can read files in the work folder and search the web. In this voice mode you must NOT send emails or messages, post, buy, delete, or change files or settings.
If asked to do one of those, say briefly what you would do and that {OWNER} should confirm it in Claude Code."""

LOG = HERE / "jarvis.log"


def log(msg):
    line = time.strftime("%Y-%m-%d %H:%M:%S ") + msg
    if sys.stdout:                      # pythonw (no console) has no stdout
        print(line, flush=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


# ---------------------------------------------------------------- audio helpers
def beep(freq=880, dur=0.09, vol=0.18):
    t = np.linspace(0, dur, int(24000 * dur), False)
    tone = (np.sin(2 * np.pi * freq * t) * vol * np.hanning(len(t))).astype(np.float32)
    sd.play(tone, 24000)
    sd.wait()


FRAME = 1280                     # 80 ms at 16 kHz (what the wake-word model wants)


class MicHub:
    """Owns the one microphone stream; hands 80 ms frames to the wake word and to any recorder."""

    def __init__(self, on_frame):
        self.on_frame = on_frame
        self._subs = []
        self._lock = threading.Lock()
        threading.Thread(target=self._run, daemon=True).start()

    def subscribe(self):
        q = queue.Queue()
        with self._lock:
            self._subs.append(q)
        return q

    def unsubscribe(self, q):
        with self._lock:
            if q in self._subs:
                self._subs.remove(q)

    def _run(self):
        while True:
            try:
                with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="int16", blocksize=FRAME) as stream:
                    while True:
                        data, _ = stream.read(FRAME)
                        frame = data[:, 0].copy()
                        with self._lock:
                            subs = list(self._subs)
                        for q in subs:
                            q.put(frame)
                        try:
                            self.on_frame(frame)
                        except Exception as e:
                            log(f"wake word error: {e!r}")
            except Exception as e:               # mic unplugged / busy: retry
                log(f"microphone error: {e!r}; retrying in 5 s")
                time.sleep(5)


class Recorder:
    """Records from the shared mic until silence, max length, or stop()."""

    def __init__(self, hub):
        self.hub = hub
        self._stop = threading.Event()

    def stop(self):
        self._stop.set()

    def record(self, on_level=None, noise_floor=None):
        self._stop.clear()
        step = FRAME / SAMPLE_RATE
        chunks, noise, spoke, quiet = [], [], False, 0.0
        q = self.hub.subscribe()
        try:
            start = time.time()
            while not self._stop.is_set() and time.time() - start < MAX_RECORD_SEC:
                try:
                    data = q.get(timeout=1).astype(np.float32) / 32768.0
                except queue.Empty:
                    continue
                chunks.append(data)
                rms = float(np.sqrt(np.mean(data ** 2)))
                if on_level:
                    on_level(rms)
                if noise_floor is None and len(noise) < 4:     # first 0.3 s = room noise
                    noise.append(rms)
                    continue
                base = noise_floor if noise_floor is not None else np.mean(noise)
                threshold = max(0.012, base * 3.0)
                if rms > threshold:
                    spoke, quiet = True, 0.0
                elif spoke:
                    quiet += step
                    if quiet >= SILENCE_STOP_SEC:
                        break
                elif time.time() - start > 6:   # nothing said for 6 s
                    break
        finally:
            self.hub.unsubscribe(q)
        audio = np.concatenate(chunks) if chunks else np.zeros(0, np.float32)
        return audio if spoke else None


class WakeWord:
    """'Hey Jarvis' detector (openWakeWord, runs locally on the CPU)."""

    def __init__(self):
        from openwakeword.model import Model
        d = HERE / "models" / "wakeword"
        self.model = Model(wakeword_models=[str(d / "hey_jarvis_v0.1.onnx")], inference_framework="onnx",
                           melspec_model_path=str(d / "melspectrogram.onnx"),
                           embedding_model_path=str(d / "embedding_model.onnx"))
        self.last_fire = 0.0

    def heard(self, frame):
        score = self.model.predict(frame).get("hey_jarvis_v0.1", 0.0)
        if score >= WAKE_THRESHOLD and time.time() - self.last_fire > 2.5:
            self.last_fire = time.time()
            self.model.reset()
            log(f"wake word (score {score:.2f})")
            return True
        return False


# ---------------------------------------------------------------- brains
class Ears:
    def __init__(self):
        from faster_whisper import WhisperModel
        local = HERE / "models" / f"whisper-{WHISPER_MODEL}"     # pre-downloaded copy, works offline
        src = str(local) if (local / "model.bin").exists() else WHISPER_MODEL
        log(f"loading Whisper '{WHISPER_MODEL}' ...")
        self.model = WhisperModel(src, device="cpu", compute_type="int8", cpu_threads=4)
        self._lock = threading.Lock()            # laptop mic and Telegram voice notes share one model

    def transcribe(self, audio):
        with self._lock:
            return self._transcribe(audio)

    def _transcribe(self, audio):
        # names Whisper should spell right; add your own projects and clients
        kwargs = dict(beam_size=1, vad_filter=True, initial_prompt=f"Jarvis, {OWNER}.")
        segs, info = self.model.transcribe(audio, **kwargs)
        text = " ".join(s.text for s in segs).strip()
        if info.language not in ("en", "hi"):          # mixed Hindi-English is sometimes detected as Urdu etc.
            segs, info = self.model.transcribe(audio, language="hi", **kwargs)
            text = " ".join(s.text for s in segs).strip()
        return text


class Brain:
    def __init__(self, system_prompt=None):
        self.session_id = None
        self.last_used = 0.0
        self.claude = self._find_claude()
        self.system_prompt = system_prompt or SYSTEM_PROMPT

    @staticmethod
    def _find_claude():
        # call the real exe: going through claude.cmd lets cmd.exe cut multi-line args at the first newline
        npm = Path(os.environ.get("APPDATA", "")) / "npm"
        exe = npm / "node_modules" / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe"
        if exe.exists():
            return str(exe)
        import shutil
        return shutil.which("claude.exe") or shutil.which("claude") or "claude"

    def ask(self, text):
        if time.time() - self.last_used > NEW_CHAT_AFTER_SEC:
            self.session_id = None
        cmd = [self.claude, "-p", "--output-format", "json",
               "--append-system-prompt", self.system_prompt,
               "--allowedTools", ALLOWED_TOOLS]
        if self.session_id:
            cmd += ["--resume", self.session_id]
        r = subprocess.run(cmd, input=text, capture_output=True, text=True, encoding="utf-8",
                           cwd=str(WORKDIR), timeout=CLAUDE_TIMEOUT_SEC,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.last_used = time.time()
        try:
            data = json.loads(r.stdout.strip().splitlines()[-1])
        except Exception:
            log(f"claude stderr: {r.stderr[-500:]}")
            return "Sorry, I couldn't reach Claude just now."
        self.session_id = data.get("session_id", self.session_id)
        return (data.get("result") or "").strip() or "Done."

    def reset(self):
        self.session_id = None


# How names should sound (IPA, ˈ before the stressed syllable), for names the voice gets wrong.
# Set OWNER_PRONUNCIATION in .env for your own name; add more here, e.g. "Siobhan": "ʃɪvˈɔːn".
PRONOUNCE = {OWNER: OWNER_IPA} if OWNER_IPA else {}


class Mouth:
    def __init__(self):
        from kokoro_onnx import Kokoro
        log("loading Kokoro voice ...")
        self.tts = Kokoro(str(HERE / "models" / "kokoro-v1.0.int8.onnx"),
                          str(HERE / "models" / "voices-v1.0.bin"))
        self._stop = threading.Event()
        # what the voice would normally say for each name -> what it should say
        self._fixes = [(self.tts.tokenizer.phonemize(name, "en-gb").strip(" ."), ipa)
                       for name, ipa in PRONOUNCE.items()]

    def stop(self):
        self._stop.set()
        sd.stop()

    def _speak_one(self, sentence):
        if any(name.lower() in sentence.lower() for name in PRONOUNCE):
            ph = self.tts.tokenizer.phonemize(sentence, "en-gb")
            for wrong, right in self._fixes:
                ph = ph.replace(wrong, right)
            return self.tts.create(ph, voice=VOICE, speed=VOICE_SPEED, lang="en-gb", is_phonemes=True)
        return self.tts.create(sentence, voice=VOICE, speed=VOICE_SPEED, lang="en-gb")

    def say(self, text, on_sentence=None):
        self._stop.clear()
        for sentence in split_sentences(clean_for_speech(text)):
            if self._stop.is_set():
                return
            samples, sr = self._speak_one(sentence)
            if on_sentence:
                on_sentence(sentence)
            if self._stop.is_set():
                return
            sd.play(samples, sr)
            sd.wait()


def clean_for_speech(text):
    import re
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"https?://\S+", "a link", text)
    text = re.sub(r"[*_#`>|]", "", text)
    text = re.sub(r"^\s*[-•]\s*", "", text, flags=re.M)
    return re.sub(r"\s+", " ", text).strip()


def split_sentences(text):
    import re
    parts = re.split(r"(?<=[.!?])\s+", text)
    out, buf = [], ""
    for p in parts:                     # merge tiny pieces so speech flows
        buf = (buf + " " + p).strip()
        if len(buf) > 60:
            out.append(buf)
            buf = ""
    if buf:
        out.append(buf)
    return out or [text]


# ---------------------------------------------------------------- HUD + control
COLORS = {"loading": "#555b66", "idle": "#1fb6ff", "listening": "#ff4d6d",
          "thinking": "#ffb020", "speaking": "#2ee6a6", "error": "#ff4d6d"}


class Hud(QtWidgets.QWidget):
    """Small frameless always-on-top panel with an animated ring."""

    W, H_MIN, H_MAX = 430, 150, 460
    TEXT_X = 125

    def __init__(self, app):
        super().__init__(None, QtCore.Qt.FramelessWindowHint | QtCore.Qt.WindowStaysOnTopHint | QtCore.Qt.Tool)
        self.app = app
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground)
        self.H = self.H_MIN
        self.setFixedSize(self.W, self.H)
        geo = QtWidgets.QApplication.primaryScreen().availableGeometry()
        self.move(geo.right() - self.W - 20, geo.bottom() - self.H - 20)
        self.status, self.heard, self.reply = "JARVIS  ·  starting up", "", ""
        self.f_status = QtGui.QFont("Segoe UI Semibold", 10)
        self.f_heard = QtGui.QFont("Segoe UI", 8)
        self.f_reply = QtGui.QFont("Segoe UI", 10)        # bigger: this is what Jarvis is saying
        self._t, self._drag = 0, None
        timer = QtCore.QTimer(self)
        timer.timeout.connect(self._tick)
        timer.start(40)

    def _text_h(self, font, text):
        if not text:
            return 0
        r = QtGui.QFontMetrics(font).boundingRect(QtCore.QRect(0, 0, self.W - self.TEXT_X - 16, 10000),
                                                  QtCore.Qt.TextWordWrap, text)
        return r.height()

    def _fit(self):
        """Grow/shrink the panel to fit the text, keeping its bottom edge where it is."""
        need = 40 + self._text_h(self.f_heard, self.heard) + 8 + self._text_h(self.f_reply, self.reply) + 18
        h = int(min(self.H_MAX, max(self.H_MIN, need)))
        if h != self.H:
            bottom = self.y() + self.H
            self.H = h
            self.setFixedSize(self.W, h)
            self.move(self.x(), bottom - h)

    def _tick(self):
        changed = False
        while not self.app.ui_q.empty():
            kind, val = self.app.ui_q.get()
            setattr(self, kind, val)
            changed = True
        if changed:
            self._fit()
        self._t += 1
        self.update()

    def paintEvent(self, _):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.setBrush(QtGui.QColor(11, 15, 23, 238))
        p.setPen(QtGui.QPen(QtGui.QColor(40, 60, 85), 1))
        p.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 16, 16)

        state, t = self.app.state, self._t
        col = QtGui.QColor(COLORS.get(state, "#1fb6ff"))
        cx, cy = 62, self.H / 2
        pulse = {"listening": 6 + min(self.app.level * 260, 16), "thinking": 4 + 4 * np.sin(t / 4),
                 "speaking": 5 + 4 * abs(np.sin(t / 3))}.get(state, 2 * np.sin(t / 20))
        p.setBrush(QtCore.Qt.NoBrush)
        for i, r in enumerate((44, 34)):
            rr = r + pulse * (1 - i * .5)
            p.setPen(QtGui.QPen(col, 2 if i else 3))
            p.drawEllipse(QtCore.QPointF(cx, cy), rr, rr)
        spin = t * (6 if state == "thinking" else 1.5)
        arc_pen = QtGui.QPen(col, 4)
        arc_pen.setCapStyle(QtCore.Qt.RoundCap)
        p.setPen(arc_pen)
        for k in range(3):
            p.drawArc(QtCore.QRectF(cx - 26, cy - 26, 52, 52), int((spin + k * 120) * 16), 70 * 16)
        glow = QtGui.QRadialGradient(QtCore.QPointF(cx, cy), 14)
        glow.setColorAt(0, QtGui.QColor("white"))
        glow.setColorAt(1, col)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(glow)
        p.drawEllipse(QtCore.QPointF(cx, cy), 11, 11)

        x, w = self.TEXT_X, self.W - self.TEXT_X - 16
        p.setPen(QtGui.QColor("#cfe8ff"))
        p.setFont(self.f_status)
        p.drawText(QtCore.QRectF(x, 14, w, 22), QtCore.Qt.AlignLeft, self.status)
        p.setFont(self.f_heard)
        p.setPen(QtGui.QColor("#8a97a8"))
        hh = self._text_h(self.f_heard, self.heard)
        p.drawText(QtCore.QRectF(x, 40, w, hh + 2), QtCore.Qt.TextWordWrap, self.heard)
        p.setFont(self.f_reply)
        p.setPen(QtGui.QColor("#e8f1ff"))
        top = 40 + hh + 8
        p.drawText(QtCore.QRectF(x, top, w, self.H - top - 12), QtCore.Qt.TextWordWrap, self.reply)

    def mousePressEvent(self, e):
        if e.button() == QtCore.Qt.LeftButton:
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e):
        if self._drag is not None:
            self.move(e.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, _):
        self._drag = None

    def contextMenuEvent(self, e):
        m = QtWidgets.QMenu(self)
        m.addAction("Morning briefing", lambda: self.app.events.put("briefing"))
        m.addAction("New conversation", lambda: self.app.events.put("reset"))
        wake = m.addAction("\"Hey Jarvis\" wake word", self.app.toggle_wake)
        wake.setCheckable(True)
        wake.setChecked(bool(getattr(self.app, "wake_on", False)))
        m.addAction("Quit Jarvis", self.app.quit)
        m.exec(e.globalPos())


class Jarvis:
    def __init__(self):
        self.ui_q = queue.Queue()
        self.events = queue.Queue()
        self.state = "loading"
        self.level = 0.0
        self.wake, self.wake_on = None, WAKE_WORD_ON
        from collections import deque
        self._room = deque(maxlen=40)            # last ~3 s of idle-room loudness
        self.hub = MicHub(self._on_mic_frame)
        self.recorder = Recorder(self.hub)
        self.qapp = QtWidgets.QApplication(sys.argv)
        self.qapp.setQuitOnLastWindowClosed(False)   # only "Quit Jarvis" may end the app
        self.qapp.aboutToQuit.connect(lambda: log("qt: aboutToQuit"))
        self.hud = Hud(self)
        self.hud.show()
        threading.Thread(target=self._worker, daemon=True).start()

    def ui(self, kind, val):
        self.ui_q.put((kind, val))

    # ---- microphone / wake word
    def _on_mic_frame(self, frame):
        if self.wake is None:
            return
        if self.state != "idle":
            self.wake.model.predict(frame)       # keep its buffer current, but never fire while busy
            return
        self._room.append(float(np.sqrt(np.mean((frame.astype(np.float32) / 32768.0) ** 2))))
        if self.wake_on and self.wake.heard(frame):
            self.events.put("hotkey")

    def noise_floor(self):
        if len(self._room) < 10:
            return None
        return float(np.percentile(self._room, 30))

    def ready_text(self):
        return f"ready  ·  say \"Hey Jarvis\" or {HOTKEY.title()}" if self.wake_on and self.wake \
            else f"ready  ({HOTKEY.title()})"

    def toggle_wake(self):
        self.wake_on = not self.wake_on
        if self.state == "idle":
            self.set_state("idle", self.ready_text())

    def set_state(self, state, text):
        self.state = state
        self.ui("status", f"JARVIS  ·  {text}")

    # ---- control
    def on_hotkey(self):
        # acts immediately: the worker thread is busy while listening/speaking
        if self.state == "speaking":
            self.mouth.stop()
        elif self.state == "listening":
            self.recorder.stop()
        elif self.state == "idle":
            self.events.put("hotkey")

    def _worker(self):
        try:
            self.mouth = Mouth()
            self.ears = Ears()
            self.brain = Brain()
        except Exception as e:
            log(f"startup failed: {e!r}")
            self.set_state("error", "startup failed - see jarvis.log")
            return
        try:
            self.wake = WakeWord()
        except Exception as e:                   # hotkey still works without it
            log(f"wake word unavailable: {e!r}")
        try:
            from telegram_link import TelegramLink
            self.telegram = TelegramLink(self.ears, Brain, log, lambda t: self.ui("reply", t))
            if self.telegram.configured:
                self.telegram.start()
        except Exception as e:
            log(f"telegram unavailable: {e!r}")
        keyboard.add_hotkey(HOTKEY, self.on_hotkey, suppress=False)
        self.set_state("idle", self.ready_text())
        log("ready")
        import briefing
        if briefing.due_today():
            self.events.put("briefing")          # first start of the day -> morning briefing
        else:
            threading.Thread(target=self.mouth.say, args=("Jarvis online.",), daemon=True).start()

        while True:
            ev = self.events.get()
            if ev == "briefing" and self.state == "idle":
                self._briefing()
                continue
            if ev == "reset":
                self.brain.reset()
                self.ui("heard", "")
                self.ui("reply", "New conversation.")
                continue
            if ev == "hotkey" and self.state == "idle":
                self._converse()

    def _converse(self):
        try:
            beep(880)
            self.set_state("listening", "listening ...")
            audio = self.recorder.record(on_level=lambda l: setattr(self, "level", l),
                                         noise_floor=self.noise_floor())
            self.level = 0.0
            beep(620)
            if audio is None:
                self.set_state("idle", self.ready_text())
                self.ui("heard", "(didn't hear anything)")
                return

            self.set_state("thinking", "transcribing ...")
            text = self.ears.transcribe(audio)
            log(f"heard: {text}")
            self.ui("heard", f"You: {text}")
            self.ui("reply", "")
            if not text:
                self.set_state("idle", self.ready_text())
                return

            self.set_state("thinking", "thinking ...")
            answer = self.brain.ask(text)
            log(f"reply: {answer}")
            self.set_state("speaking", "speaking  (hotkey = stop)")
            self._say_with_captions(answer)
        except subprocess.TimeoutExpired:
            self.ui("reply", "Jarvis: that took too long, try again.")
        except Exception as e:
            log(f"error: {e!r}")
            self.ui("reply", f"Error: {e}")
        finally:
            self.set_state("idle", self.ready_text())

    def _say_with_captions(self, text):
        """Show each sentence on the panel as it is spoken; short answers stay on screen in full."""
        self.mouth.say(text, on_sentence=lambda s: self.ui("reply", s))
        full = clean_for_speech(text)
        if len(full) <= 350:
            self.ui("reply", full)

    def _briefing(self):
        import briefing
        try:
            self.set_state("thinking", "preparing your briefing ...")
            self.ui("heard", "Morning briefing")
            self.ui("reply", "Checking your status files ...")
            text, sid, facts = briefing.make_briefing(self.brain.claude, SYSTEM_PROMPT)
            log(f"briefing facts:\n{facts}\nbriefing: {text}")
            briefing.mark_done(text, facts)
            # follow-up questions ("tell me more about that reply") continue the briefing's conversation
            self.brain.session_id, self.brain.last_used = sid, time.time()
            self.set_state("speaking", "briefing  (hotkey = stop)")
            self._say_with_captions(text)
        except Exception as e:
            log(f"briefing failed: {e!r}")
            self.ui("reply", "Briefing failed; retrying in 10 minutes (or right-click > Morning briefing).")
            threading.Timer(600, lambda: self.events.put("briefing")).start()
        finally:
            self.set_state("idle", self.ready_text())

    def quit(self):
        log("quit requested from the panel menu")
        try:
            keyboard.unhook_all()
        finally:
            os._exit(0)

    def run(self):
        code = self.qapp.exec()
        log(f"qt event loop ended (code {code})")
        import traceback
        for tid, frame in sys._current_frames().items():
            log("thread stack:\n" + "".join(traceback.format_stack(frame)[-4:]))


def already_running():
    """Single instance: hold a localhost port; a second copy just exits (two copies = double hotkey)."""
    import socket
    global _LOCK
    _LOCK = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        _LOCK.bind(("127.0.0.1", 47321))
        return False
    except OSError:
        return True


def _log_crash(exc_type, exc, tb, where="main"):
    import traceback
    log(f"CRASH in {where}: " + "".join(traceback.format_exception(exc_type, exc, tb))[-1500:])


if __name__ == "__main__":
    import atexit
    import faulthandler
    sys.excepthook = _log_crash
    threading.excepthook = lambda a: _log_crash(a.exc_type, a.exc_value, a.exc_traceback, a.thread.name)
    _fault = open(HERE / "jarvis_crash.txt", "a")
    faulthandler.enable(_fault)                       # native crashes leave a trace here
    atexit.register(lambda: log("process exiting"))
    if already_running():
        log("already running - not starting a second copy")
        sys.exit(0)
    Jarvis().run()

"""Personal settings, read from Jarvis\\.env so the code itself holds nothing personal.

    JARVIS_OWNER_NAME=Alex            # what Jarvis calls you
    OWNER_PRONUNCIATION=ˈæləks        # optional IPA, if the voice says your name wrong
    JARVIS_WORKDIR=C:\\Work           # optional; default is the folder that contains Jarvis
"""
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENV = HERE / ".env"


def read_env(path=ENV):
    vals = {}
    path = Path(path)
    if path.exists():
        for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                vals[k.strip()] = v.strip().strip('"').strip("'")
    return vals


_env = read_env()
OWNER = _env.get("JARVIS_OWNER_NAME") or "boss"
OWNER_IPA = _env.get("OWNER_PRONUNCIATION", "")
WORKDIR = Path(_env.get("JARVIS_WORKDIR") or HERE.parent)

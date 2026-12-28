"""Download the local models Jarvis needs (about 580 MB) into Jarvis\\models.
Run once after installing requirements:  .venv\\Scripts\\python.exe download_models.py
Files that are already there are skipped."""
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
M = HERE / "models"

KOKORO = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
OWW = "https://github.com/dscripka/openWakeWord/releases/download/v0.5.1/"
FILES = {
    "kokoro-v1.0.int8.onnx": KOKORO + "kokoro-v1.0.int8.onnx",
    "voices-v1.0.bin": KOKORO + "voices-v1.0.bin",
    "wakeword/hey_jarvis_v0.1.onnx": OWW + "hey_jarvis_v0.1.onnx",
    "wakeword/melspectrogram.onnx": OWW + "melspectrogram.onnx",
    "wakeword/embedding_model.onnx": OWW + "embedding_model.onnx",
}


def main():
    for rel, url in FILES.items():
        dest = M / rel
        if dest.exists() and dest.stat().st_size > 0:
            print("have", rel)
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        print("downloading", rel, "...")
        tmp = dest.with_suffix(dest.suffix + ".part")
        urllib.request.urlretrieve(url, tmp)
        tmp.replace(dest)
    whisper = M / "whisper-small"
    if not (whisper / "model.bin").exists():
        print("downloading Whisper small (about 460 MB) ...")
        from huggingface_hub import snapshot_download
        snapshot_download("Systran/faster-whisper-small", local_dir=str(whisper))
    print("All models ready in", M)


if __name__ == "__main__":
    main()

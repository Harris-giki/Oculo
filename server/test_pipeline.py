"""
Test the whole STT -> LLM -> TTS pipeline WITHOUT the XIAO.

It pretends to be the device: it makes a spoken question with your TTS provider,
converts it to the same 16 kHz audio format the XIAO sends, and posts it to server.py.

Usage (with server.py already running in another terminal):
    python test_pipeline.py
    python test_pipeline.py --question "What colour is this?" --image some_photo.jpg
    python test_pipeline.py --wav my_recording.wav          # use your own recording
"""
import argparse
import io
import os
from pathlib import Path

import httpx
import numpy as np
import soundfile as sf
from dotenv import load_dotenv

HERE = Path(__file__).parent
load_dotenv(HERE / ".env")
import providers  # noqa: E402


def to_16k_int16(samples: np.ndarray, sr: int) -> bytes:
    if samples.ndim > 1:
        samples = samples.mean(axis=1)
    if sr != 16000:
        n = int(len(samples) * 16000 / sr)
        samples = np.interp(np.linspace(0, len(samples) - 1, n), np.arange(len(samples)), samples)
    samples = samples * 0.1   # make it quiet like the real mic, to test normalisation
    return (np.clip(samples, -1, 1) * 32767).astype(np.int16).tobytes()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--question", default="What do you think I'm looking at right now?")
    ap.add_argument("--image", help="JPEG to send as the camera photo")
    ap.add_argument("--wav", help="Use this recording instead of generating the question")
    ap.add_argument("--server", default=f"http://localhost:{os.getenv('PORT', '8000')}")
    args = ap.parse_args()

    if args.wav:
        samples, sr = sf.read(args.wav, dtype="float32")
    else:
        print(f"Generating spoken question with TTS_PROVIDER={os.getenv('TTS_PROVIDER', 'openai')}...")
        samples, sr = providers.synthesize(args.question)
    pcm = to_16k_int16(samples, sr)
    jpeg = Path(args.image).read_bytes() if args.image else b""

    print(f"Sending {len(pcm) / 32000:.1f}s audio + {len(jpeg)} byte image to {args.server}/ask ...")
    def stream():                       # send audio in real time, like the XIAO does
        import time
        yield jpeg
        for i in range(0, len(pcm), 3200):   # 100 ms chunks
            yield pcm[i:i + 3200]
            time.sleep(0.1)
        global t_stop
        t_stop = time.time()

    import time
    r = httpx.post(
        f"{args.server}/ask",
        content=stream(),
        headers={"Content-Type": "application/octet-stream",
                 "X-Image-Length": str(len(jpeg)), "X-Sample-Rate": "16000",
                 "X-Device-Token": os.getenv("DEVICE_TOKEN", "")},
        timeout=90,
    )
    print("HTTP", r.status_code, f"(response {time.time() - t_stop:.2f}s after audio ended)")
    data = r.json()
    print("Heard:    ", data.get("transcript"))
    print("Answered: ", data.get("reply"))
    print("Timings:  ", data.get("timings"))
    if data.get("error"):
        print("ERROR:    ", data["error"])


if __name__ == "__main__":
    main()

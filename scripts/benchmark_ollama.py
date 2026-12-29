"""Measure local Ollama generation on Windows using one model at a time."""

import ctypes
import json
import sys
from pathlib import Path
from statistics import median
from threading import Event, Thread
from time import perf_counter, sleep

import httpx

MODELS = ("qwen2.5-coder:3b", "qwen3:4b")
PROMPT = (
    "Review this Python code: def average(xs): return sum(xs) / len(xs). "
    "In 40 to 60 words, describe a failing input, the cause, and a test for a fix. "
    "Return plain English only."
)
GIB = 1024 ** 3


def available_gib() -> float:
    # MEMORYSTATUSEX starts with two DWORDs followed by seven 64-bit counters.
    status = (ctypes.c_uint64 * 8)()
    status[0] = ctypes.sizeof(status)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        raise ctypes.WinError()
    return status[2] / GIB


def benchmark(client: httpx.Client, model: str) -> None:
    baseline = available_gib()
    print(f"{model}: {baseline:.2f} GiB available at start", flush=True)
    if baseline < 4.5:
        raise RuntimeError("Less than 4.5 GiB available. Free RAM before benchmarking.")

    payload = {
        "model": model,
        "prompt": PROMPT,
        "think": False,
        "stream": True,
        "keep_alive": "2m",
        "options": {"temperature": 0, "num_ctx": 2048, "num_predict": 96, "num_gpu": 0},
    }
    free_samples = [baseline]
    stop = Event()

    def sample_memory():
        while not stop.wait(0.2):
            free_samples.append(available_gib())

    sampler = Thread(target=sample_memory, daemon=True)
    sampler.start()
    warm_times = []
    try:
        for run in range(4):
            start = perf_counter()
            first_token = None
            with client.stream("POST", "/api/generate", json=payload) as response:
                response.raise_for_status()
                for line in response.iter_lines():
                    chunk = json.loads(line)
                    if "error" in chunk:
                        raise RuntimeError(chunk["error"])
                    if chunk.get("response") and first_token is None:
                        first_token = perf_counter() - start
                    if chunk.get("done"):
                        break
                else:
                    raise RuntimeError("Ollama stopped before finishing generation.")
            elapsed = perf_counter() - start
            if first_token is None or not chunk.get("eval_duration"):
                raise RuntimeError("Expected generated text and timing data from Ollama.")
            speed = chunk["eval_count"] * 1e9 / chunk["eval_duration"]
            if run:
                warm_times.append((first_token, elapsed, speed))
            print(f"Run {run}: first {first_token:.2f}s, total {elapsed:.2f}s, "
                  f"load {chunk['load_duration']/1e9:.2f}s, {chunk['eval_count']} tokens, "
                  f"{speed:.2f} tokens/s, finish {chunk.get('done_reason')}", flush=True)

        loaded, = client.get("/api/ps").raise_for_status().json()["models"]
        print(f"Model {loaded['size']/GIB:.2f} GiB, VRAM {loaded['size_vram']/GIB:.2f} GiB, "
              f"minimum system RAM available {min(free_samples):.2f} GiB")
        first, total, rate = map(median, zip(*warm_times))
        print(f"Warm medians: first {first:.2f}s, total {total:.2f}s, {rate:.2f} tokens/s")
    finally:
        stop.set()
        sampler.join()
        client.post("/api/generate", json={"model": model, "keep_alive": 0}).raise_for_status()


if __name__ == "__main__":
    if not __package__:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from backend.app.config import OLLAMA_URL

    with httpx.Client(base_url=OLLAMA_URL, trust_env=False, timeout=120) as client:
        print("Ollama", client.get("/api/version").raise_for_status().json()["version"])
        installed = {item["name"] for item in client.get("/api/tags").raise_for_status().json()["models"]}
        for model in MODELS:
            if model not in installed:
                raise SystemExit(f"Download {model} before benchmarking.")
            if client.get("/api/ps").raise_for_status().json()["models"]:
                raise SystemExit("Unload active models before benchmarking.")
            benchmark(client, model)
            sleep(2)
            if client.get("/api/ps").raise_for_status().json()["models"]:
                raise SystemExit(f"{model} is still loaded.")

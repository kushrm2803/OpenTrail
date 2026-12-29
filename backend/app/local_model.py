import ctypes
import json
import sys
from threading import Lock

from langchain_ollama import ChatOllama
from langsmith import tracing_context

from .config import OLLAMA_MODEL, OLLAMA_URL

GENERATION_LOCK = Lock()


def generate_json(system: str, payload: dict, schema: dict, max_tokens: int = 160) -> str:
    if sys.platform == "win32":
        status = (ctypes.c_uint64 * 8)()
        status[0] = ctypes.sizeof(status)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            available = status[2] / 2**30
            if available < 4.5:
                raise MemoryError(f"{available:.2f} GiB available. Free {4.5 - available:.2f} GiB more and retry.")
    model = ChatOllama(
        model=OLLAMA_MODEL, base_url=OLLAMA_URL, temperature=0, num_ctx=2048, num_gpu=0,
        num_predict=max_tokens, keep_alive=0, format=schema,
        client_kwargs={"timeout": 100, "trust_env": False},
    )
    with tracing_context(enabled=False):
        result = model.invoke([("system", system), ("human", json.dumps(payload, ensure_ascii=False))])
    return result.content

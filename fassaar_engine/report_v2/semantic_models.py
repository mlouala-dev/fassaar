"""Offline adapters for the Fassaar semantic index. No provider fallback."""

from .contracts import CRITERIA, GUIDE, NEMOTRON, sha, BGE_REVISION
import json
import math
import os
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

SHORT = {
    "E": "Same sense and scope",
    "B": "A broader than B",
    "N": "A narrower than B",
    "R": "Related or overlapping, no inclusion",
    "D": "Different or no match",
}


def bge_location(explicit):
    if explicit:
        return Path(explicit).resolve(strict=True)
    roots = [
        os.getenv("TRANSFORMERS_CACHE"),
        os.getenv("HF_HUB_CACHE"),
        Path(os.getenv("HF_HOME", Path.home() / ".cache/huggingface")) / "hub",
        Path.home() / ".cache",
    ]
    for root in filter(None, roots):
        path = Path(root) / "models--BAAI--bge-m3" / "snapshots" / BGE_REVISION
        if (path / "pytorch_model.bin").is_file() or (
            path / "model.safetensors"
        ).is_file():
            return path
    raise RuntimeError(
        "Cannot find cached BAAI/bge-m3. Set --bge-dir to a local snapshot."
    )


def bge_identity(path):
    weight = (
        "model.safetensors"
        if (path / "model.safetensors").exists()
        else "pytorch_model.bin"
    )
    required = [weight, "config.json", "tokenizer.json"]
    optional = [
        "tokenizer_config.json",
        "special_tokens_map.json",
        "sentencepiece.bpe.model",
    ]
    return {
        f: sha(path / f)
        for f in required + [n for n in optional if (path / n).exists()]
    }


class Encoder:
    def __init__(self, path, device):
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["USE_TF"] = "0"
        import torch
        from transformers import AutoModel, AutoTokenizer

        self.torch = torch
        self.device = device
        if device == "cuda" and not torch.cuda.is_available():
            raise RuntimeError(
                "CUDA unavailable. Use a CUDA Python environment or --device cpu."
            )
        self.tokenizer = AutoTokenizer.from_pretrained(path, local_files_only=True)
        self.model = (
            AutoModel.from_pretrained(
                path,
                local_files_only=True,
                weights_only=True,
                torch_dtype=torch.float16 if device == "cuda" else torch.float32,
            )
            .eval()
            .to(device)
        )

    def __call__(self, texts):
        torch = self.torch
        with torch.inference_mode():
            batch = self.tokenizer(
                texts,
                padding=True,
                truncation=True,
                max_length=512,
                return_tensors="pt",
            ).to(self.device)
            pooled = self.model(**batch).last_hidden_state[:, 0].float()
            if not torch.isfinite(pooled).all() or (pooled.norm(dim=1) == 0).any():
                raise RuntimeError("Invalid BGE-M3 output")
            return torch.nn.functional.normalize(pooled, dim=1).cpu().numpy()

    def close(self):
        import gc

        del self.model
        gc.collect()
        if self.device == "cuda":
            self.torch.cuda.empty_cache()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise RuntimeError("Refusing Ollama redirect")


class TooLong(Exception):
    pass


def validate_answer(result):
    if result.get("model") != NEMOTRON:
        raise ValueError("Unexpected local decision model")
    item = result["answers"]["p1"]
    scores = item["probabilities"]
    if (
        set(scores) != set(CRITERIA)
        or any(type(v) not in (int, float) or not 0 <= v <= 1 for v in scores.values())
        or not math.isclose(sum(scores.values()), 1, abs_tol=0.002)
        or scores[item["choice"]] != max(scores.values())
    ):
        raise ValueError("Invalid decision probabilities")
    return item["choice"], scores


class LocalJudge:
    def __init__(self, port, timeout):
        self.base = f"http://127.0.0.1:{port}/"
        self.timeout = timeout
        self._http = threading.local()

    @property
    def opener(self):
        if not hasattr(self._http, "opener"):
            self._http.opener = urllib.request.build_opener(
                urllib.request.ProxyHandler({}), NoRedirect()
            )
        return self._http.opener

    def request(self, route, body=None):
        data = None if body is None else json.dumps(body, ensure_ascii=False).encode()
        req = urllib.request.Request(
            self.base + route, data=data, headers={"Content-Type": "application/json"}
        )
        for attempt in range(3):
            try:
                with self.opener.open(req, timeout=self.timeout) as response:
                    return json.load(response)
            except urllib.error.HTTPError as error:
                reason = error.read(2048).decode(errors="replace").lower()
                if error.code in (400, 500) and any(
                    x in reason
                    for x in (
                        "longer than the context",
                        "context size has been exceeded",
                        "increase the physical batch size",
                    )
                ):
                    raise TooLong from error
                if attempt == 2 or error.code not in (429, 502, 503, 504):
                    raise RuntimeError(
                        f"Local Ollama HTTP {error.code}: {reason[:180]}"
                    ) from error
            except (OSError, TimeoutError) as error:
                if attempt == 2:
                    raise RuntimeError(
                        f"Local Ollama unavailable at {self.base}: {error}"
                    ) from error
            time.sleep(2**attempt)

    def identity(self):
        models = self.request("api/tags")["models"]
        entry = next((m for m in models if m["name"] == NEMOTRON), None)
        if not entry or not entry.get("digest"):
            raise RuntimeError(
                f"Install the local model first with ollama pull {NEMOTRON}"
            )
        info = self.request("api/show", {"model": NEMOTRON})
        if any(
            m.get("remote_model") or m.get("remote_host") for m in (entry, info)
        ) or "decision" not in info.get("capabilities", []):
            raise RuntimeError("A local decision model is required")
        return entry["digest"]

    def __call__(self, word, a, b):
        state = json.dumps(
            {"id": "p1", "headword": word, "A": a, "B": b}, ensure_ascii=False
        )
        for compact in (False, True):
            question = {
                "type": "choice",
                "criteria": SHORT if compact else CRITERIA,
                "instructions": (
                    "Compare all senses of A to B. Ignore examples and grammar. "
                    "Shared roots alone do not count."
                    if compact
                    else "What is the relationship of A to B in p1 only?"
                ),
            }
            try:
                response = self.request(
                    "v1/systemone",
                    {
                        "model": NEMOTRON,
                        "state": state if compact else GUIDE + "\n" + state,
                        "questions": {"p1": question},
                    },
                )
            except TooLong:
                if compact:
                    raise
                continue
            choice, scores = validate_answer(response)
            return choice, scores, compact, response["usage"]["input_tokens"]

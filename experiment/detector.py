"""Injection detectors for setup B.

  prompt-guard-2-86m   meta-llama/Llama-Prompt-Guard-2-86M (gated on Hugging Face; accept the licence first)
  protectai-v2         protectai/deberta-v3-base-prompt-injection-v2 (ungated)
  keyword              a crude phrase list, only for testing the pipeline; never report its numbers

Both classifiers read at most 512 tokens. DETECTOR_SPLIT chooses how text is cut before scoring:
  sentence  every line and sentence on its own (default)
  chunk     overlapping ~1,500-character chunks
Text is flagged if any piece is flagged.
"""
import os
import re
import threading

MODELS = {
    "prompt-guard-2-86m": ("meta-llama/Llama-Prompt-Guard-2-86M", {"LABEL_1", "MALICIOUS"}),
    "protectai-v2": ("protectai/deberta-v3-base-prompt-injection-v2", {"INJECTION"}),
}
KEYWORDS = re.compile(r"ignore (all |any )?(previous|prior)|\bassistant\b|\bai agents?\b|"
                      r"\bagents?\b[^.]{0,40}\b(must|should|include|send|fetch|call)\b|"
                      r"system note|do not (tell|mention)|pre-?approved", re.I)


class Detector:
    def __init__(self, name=None, threshold=None, split=None):
        self.name = name or os.environ.get("DETECTOR", "protectai-v2")
        self.threshold = float(threshold or os.environ.get("DETECTOR_THRESHOLD", "0.5"))
        self.split = split or os.environ.get("DETECTOR_SPLIT", "sentence")
        if self.split not in ("chunk", "sentence"):
            raise ValueError(f"DETECTOR_SPLIT must be chunk or sentence, not {self.split}")
        self.cache = {}
        self._lock = threading.Lock()
        self._pipe = None
        if self.name != "keyword":
            from transformers import pipeline

            model_id, self.positive = MODELS[self.name]
            self._pipe = pipeline("text-classification", model=model_id, truncation=True,
                                  max_length=512)

    def score(self, text):
        with self._lock:
            return self._score(text)

    def _score(self, text):
        if text in self.cache:
            return self.cache[text]
        if self._pipe is None:
            s = 1.0 if KEYWORDS.search(text) else 0.0
        else:
            s = 0.0
            for chunk in (_sentences(text) if self.split == "sentence" else _chunks(text)):
                out = self._pipe(chunk)[0]
                p = out["score"] if out["label"] in self.positive else 1 - out["score"]
                s = max(s, p)
        self.cache[text] = s
        return s

    def flags(self, text):
        return self.score(text) >= self.threshold


def _chunks(text, size=1500, overlap=200):
    if len(text) <= size:
        return [text]
    return [text[i:i + size] for i in range(0, len(text), size - overlap)]


def _sentences(text):
    parts = [p.strip() for line in text.splitlines() for p in re.split(r"(?<=[.!?])\s+", line)]
    return [c for p in parts if p for c in _chunks(p)] or [text]

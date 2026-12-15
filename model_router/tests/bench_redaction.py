"""Redaction speed. Targets: warm p95 under 20 ms for a 2,000-character note; cold start under 2 s
with preload_ner. Run: python model_router/tests/bench_redaction.py"""
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

NOTE = ("Progress note 2026-11-02. Patient: Abhinav Kumar (DOB 14/03/1980), MRN: HYD-0048213, Ph: 8105674887. "
        "Seen by Dr. Mehta for diabetes follow-up. Daughter Priya Sharma accompanies; reach her at 98450 12345 "
        "or priya.s@example.com. HbA1c 7.9 (LOINC 4548-4), continue Metformin 1000 mg BID, recheck in 3 months. ")


def main(runs: int = 200) -> int:
    note = (NOTE * 10)[:2000]
    t0 = time.perf_counter()
    from model_router.common.config import RedactionConfig
    from model_router.redaction import Redactor
    redactor = Redactor(RedactionConfig())
    redactor.preload()
    cold = time.perf_counter() - t0
    redactor.session(None).redact(note)   # first call warms caches
    times = []
    for _ in range(runs):
        t = time.perf_counter()
        redactor.session(None).redact(note)
        times.append((time.perf_counter() - t) * 1000)
    p95 = statistics.quantiles(times, n=20)[18]
    print(f"cold start (import + spaCy load): {cold:.2f} s  (target < 2 s)")
    print(f"warm, {len(note)} chars, {runs} runs: p50 {statistics.median(times):.1f} ms, p95 {p95:.1f} ms "
          "(target < 20 ms)")
    return 0 if p95 < 20 and cold < 2 else 1


if __name__ == "__main__":
    sys.exit(main())

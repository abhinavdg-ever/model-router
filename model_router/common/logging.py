"""Logger 'model_router' and result.summary(). Never logs request bodies or the vault."""
from __future__ import annotations

import logging
from typing import Any

log = logging.getLogger("model_router")
_warned: set[str] = set()


def warn_once(key: str, message: str, *args: Any) -> None:
    if key not in _warned:
        _warned.add(key)
        log.warning(message, *args)


def _cost(result: Any) -> str:
    return f"${result.cost.usd:.6f}" if result.cost.usd is not None else (result.cost.note or "no price")


def format_summary(result: Any) -> str:
    """model, redaction counts, redacted text sent, answer, tokens, cost, latency."""
    r = result
    status = "ok" if r.ok else f"FAILED {r.error.kind}: {r.error.message}" if r.error else "FAILED"
    counts = ", ".join(f"{k}={v}" for k, v in sorted(r.redaction.counts.items())) or "none"
    lines = [
        f"model     {r.model} ({r.provider}) - {status}",
        f"redaction {'on' if r.redaction.enabled else 'off'}; removed: {counts}",
    ]
    for m in r.redaction.sent:
        if m.get("role") != "system":
            lines.append(f"sent      [{m['role']}] {m['content']}")
    answer = "<restored PHI hidden>" if getattr(r, "_restored", False) else r.text
    lines += [
        f"answer    {answer}" + ("  (truncated)" if r.truncated else ""),
        f"tokens    in {r.usage.input_tokens} (cached {r.usage.cached_tokens}, cache write "
        f"{r.usage.cache_write_tokens}), out {r.usage.output_tokens}, total {r.usage.total_tokens}",
        f"cost      {_cost(r)}",
        f"latency   {r.latency_ms} ms, {r.attempts} attempt(s)",
    ]
    return "\n".join(lines)


def log_result(result: Any, verbose: bool, restored: bool) -> None:
    if result.error is not None:
        log.warning("model_router %s failed: kind=%s http_status=%s attempts=%s", result.model,
                    result.error.kind, result.error.http_status, result.attempts)
    if restored:   # text holds real PHI: log only redaction, usage, cost and error
        log.log(logging.INFO if verbose else logging.DEBUG,
                "model_router %s: redaction=%s usage=%s cost=%s error=%s", result.model,
                result.redaction.counts, result.usage.model_dump(), _cost(result),
                result.error.kind if result.error else None)
    elif verbose:
        log.info("%s", format_summary(result))
    else:
        log.debug("model_router %s ok=%s tokens=%s cost=%s latency_ms=%s", result.model, result.ok,
                  result.usage.total_tokens, _cost(result), result.latency_ms)

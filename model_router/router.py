"""ModelRouter: one call = build the prompt, redact, call the provider, validate. Never raises."""
from __future__ import annotations

import json
import time
from collections.abc import Callable
from typing import Any

import httpx
from pydantic import BaseModel

from model_router.common.auth import Auth, AuthConfigError, AuthError
from model_router.common.config import RouterConfig
from model_router.common.http import Http
from model_router.common.logging import log, log_result, warn_once
from model_router.common.pricing import compute_cost
from model_router.common.schemas import (ConnectionStatus, DeploymentStatus, Detection, Doc, ErrorInfo, Image, KnownPHI,
                                         LLMResult, Message, RedactionReport)
from model_router.prompt import PromptParts, assemble
from model_router.providers import ProviderRequest, provider_for
from model_router.redaction import RedactionError, Redactor
from model_router.structured import (repair_message, schema_description, schema_name, strict_schema, tool_schema,
                                     validate)


class _Unset:
    def __repr__(self) -> str:
        return "UNSET"


UNSET: Any = _Unset()


class _Stop(Exception):
    """Ends a call early with an error already set on the result."""


class ModelRouter:
    def __init__(self, config: RouterConfig | None = None, *, transport: httpx.BaseTransport | None = None,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.config = config.with_env() if config is not None else RouterConfig.load()
        self.http = Http(self.config, transport=transport, sleep=sleep)
        self.auth = Auth(self.config)
        self.redactor: Redactor | None = None
        self._redactor_error: str | None = None
        try:
            self.redactor = Redactor(self.config.redaction)
        except Exception as e:   # a bad regex in extra_patterns: every call reports a config error
            self._redactor_error = f"redaction config: {e}"
        rc = self.config.redaction
        if self.redactor and rc.enabled and rc.preload_ner and rc.name_engine == "spacy_sm":
            try:
                self.redactor.preload()
            except Exception as e:   # calls then fail closed as redaction errors
                log.warning("spaCy model not loaded at startup: %s", e)

    def close(self) -> None:
        self.http.close()

    def run(self, model: str, system: str, user: str, *, documents: list[Doc] | None = None,
            attachments: list[Doc] | None = None, images: list[Image] | None = None, reasoning_effort: Any = UNSET,
            response_model: type[BaseModel] | None = None,
            phi: KnownPHI | None = None, history: list[Message] | None = None, temperature: float | None = UNSET,
            max_tokens: int | None = None, timeout_s: float | None = None, restore_phi: bool = False,
            redact_system: bool = False, redact: bool | None = None) -> LLMResult[Any]:
        start = time.perf_counter()
        provider = provider_for(model)
        result = (LLMResult[response_model] if response_model else LLMResult)(model=model, provider=provider.name)
        try:
            self._run(result, provider, model, system, user, documents, attachments, response_model, phi, history,
                      temperature, max_tokens, timeout_s, restore_phi, redact_system, redact, images or [],
                      reasoning_effort)
        except _Stop:
            pass
        except Exception as e:   # never raise: the exception type only, no text
            result.ok = False
            result.error = ErrorInfo(kind="error", message=type(e).__name__)
        result.latency_ms = int((time.perf_counter() - start) * 1000)
        log_result(result, self.config.verbose, restored=result._restored)
        return result

    def detect(self, text: str, phi: KnownPHI | None = None) -> Detection:
        """Local only, no model call. Raises RedactionError if redaction itself fails."""
        if self.redactor is None:
            raise RedactionError(self._redactor_error or "redaction unavailable")
        return self.redactor.detect(text, phi)

    def check_deployment(self, model: str) -> DeploymentStatus:
        """Whether the deployment answers, from one 1-token probe. Never raises."""
        from model_router.deployments import check_deployment
        try:
            return check_deployment(self, model)
        except Exception as e:
            return DeploymentStatus(model=model, provider=provider_for(model).name, kind="error",
                                    detail=type(e).__name__)

    def check_deployments(self, models: list[str]) -> list[DeploymentStatus]:
        """Several models in parallel, duplicates dropped, in the order given."""
        from model_router.deployments import check_deployments
        return check_deployments(self, models)

    def check_connection(self) -> ConnectionStatus:
        if not self.config.azure_endpoint:
            return ConnectionStatus(connected=False, detail="azure_endpoint is not set")
        try:
            headers = self.auth.headers("api-key")
        except (AuthConfigError, AuthError) as e:
            return ConnectionStatus(connected=False, detail=str(e))
        return self.http.check_connection(headers)

    @staticmethod
    def _fail(result: LLMResult[Any], kind: str, message: str, status: int | None = None,
              details: dict[str, Any] | None = None) -> None:
        result.ok = False
        result.error = ErrorInfo(kind=kind, message=message, http_status=status, details=details or {})
        raise _Stop

    def _auth_headers(self, result: LLMResult[Any], key_header: str) -> dict[str, str]:
        try:
            return self.auth.headers(key_header)
        except AuthConfigError as e:
            self._fail(result, "config", str(e))
        except AuthError as e:
            self._fail(result, "auth_error", str(e))
        raise AssertionError("unreachable")

    def _prompt(self, result, system, user, documents, attachments, phi, history, redact_system, do_redact,
                schema_text) -> PromptParts:
        rc = self.config.redaction
        result.redaction = RedactionReport(enabled=do_redact)
        if not do_redact:
            return assemble(system, user, documents=documents, attachments=attachments, history=history)
        if self.redactor is None:
            self._fail(result, "config", self._redactor_error or "redaction unavailable")
        session = self.redactor.session(phi)
        result._vault = session.vault
        try:
            parts = assemble(system, user, documents=documents, attachments=attachments, history=history,
                             session=session, redact_system=redact_system, placeholder_notice=rc.placeholder_notice)
            unredacted = [("documents", "\n".join(d.title + "\n" + d.content for d in documents or [])),
                          ("schema", schema_text)]
            if not redact_system:
                unredacted.insert(0, ("system", system))
            for part, text in unredacted:   # rule 4: these are not redacted, so say so once
                if phi is not None and session.known_in(text):
                    warn_once(f"known-in-{part}", "model_router: a known PHI value appears in %s, which is not "
                              "redacted", part)
        except RedactionError as e:
            result.redaction.error = str(e)
            self._fail(result, "redaction", f"{e}; nothing was sent", details={"kinds": e.kinds})
        except Exception as e:
            result.redaction.error = f"redaction failed ({type(e).__name__})"
            self._fail(result, "redaction", f"{result.redaction.error}; nothing was sent")
        result.redaction.counts = dict(session.counts)
        result.redaction.total = session.total
        return parts

    def _run(self, result, provider, model, system, user, documents, attachments, response_model, phi, history,
             temperature, max_tokens, timeout_s, restore_phi, redact_system, redact, images,
             reasoning_effort=UNSET) -> None:
        cfg = self.config
        if not cfg.azure_endpoint:
            self._fail(result, "config", "azure_endpoint is not set (router_config.json or AZURE_AI_ENDPOINT)")
        do_redact = cfg.redaction.enabled if redact is None else redact
        if not do_redact and attachments and not cfg.allow_unredacted:
            self._fail(result, "config", "attachments need redaction: redact=False is refused while "
                                         "allow_unredacted is false")
        headers = self._auth_headers(result, provider.key_header)

        schema = None
        if response_model is not None:
            body_schema = tool_schema(response_model) if provider.name == "azure-claude" else strict_schema(
                response_model)
            schema = (schema_name(response_model), body_schema, schema_description(response_model))
        parts = self._prompt(result, system, user, documents, attachments, phi, history, redact_system, do_redact,
                             json.dumps(schema[1]) if schema else "")
        result.redaction.sent = parts.sent()

        req = ProviderRequest(model=model, system=parts.system, documents_block=parts.documents_block,
                              messages=list(parts.messages), schema=schema,
                              temperature=cfg.temperature if temperature is UNSET else temperature,
                              max_tokens=max_tokens or cfg.max_tokens,
                              images=list(images), image_turn=len(parts.messages) - 1 if images else -1,
                              reasoning_effort=cfg.reasoning_for(model) if reasoning_effort is UNSET else reasoning_effort)
        if images:
            result.redaction.sent[-1]["images"] = ", ".join(i.title for i in images)
        seen: dict[str, str | None] = {"model": None}   # per call: the singleton is shared across threads
        try:
            self._call(result, provider, req, response_model, headers, timeout_s, seen)
        finally:
            result.cost = compute_cost(result.usage, cfg, model, seen["model"])

        if restore_phi and result._vault is not None and result.ok:   # local only, after the reply
            result.text = result._vault.restore(result.text)
            if result.parsed is not None:
                result.parsed = type(result.parsed).model_validate(_restore(result.parsed.model_dump(), result._vault))
            result._restored = True

    def _call(self, result, provider, req: ProviderRequest, response_model, headers, timeout_s,
              seen: dict[str, str | None]) -> None:
        repairs_left = self.config.repair_retries
        while True:
            url, wire_headers, body = provider.build(req, self.config)
            out = self.http.post_json(url, {**wire_headers, **headers}, body, timeout_s)
            result.attempts += out.attempts
            if not out.ok:
                param = _fallback_param(out.status, out.text, req, provider.name)
                if param:
                    req.dropped_params.append(param)
                    log.info("model_router %s: resending without %s", req.model, param)
                    continue
                details = dict(out.details, **({"dropped_params": req.dropped_params} if req.dropped_params else {}))
                self._fail(result, out.kind or "error", out.message, out.status, details)

            resp = provider.parse(out.body or {})
            result.usage = result.usage + resp.usage
            seen["model"] = resp.reported_model or seen["model"]
            result.text, result.finish_reason, result.truncated = resp.text, resp.finish_reason, resp.truncated
            if resp.refusal:
                self._fail(result, "format", "the model refused", details={"refusal": resp.refusal})
            if response_model is None:
                result.ok = True
                return
            parsed, errors = validate(response_model, resp.text, resp.data)
            if not errors:
                result.parsed, result.ok = parsed, True
                return
            if resp.truncated:
                self._fail(result, "format", "reply hit max_tokens before the object was complete",
                           details={"truncated": True, "errors": errors})
            if repairs_left <= 0:
                self._fail(result, "format", "reply did not match response_model", details={"errors": errors})
            repairs_left -= 1
            req.messages = req.messages + [Message(role="assistant", content=resp.text or "{}"),
                                           Message(role="user", content=repair_message(errors))]


def _fallback_param(status: int | None, text: str, req: ProviderRequest, provider: str) -> str | None:
    """On a 400 naming temperature or max_completion_tokens, resend once without it."""
    if status != 400:
        return None
    blob = (text or "").lower()
    if ("reasoning_effort" in blob and req.reasoning_effort and provider == "azure-openai"
            and "reasoning_effort" not in req.dropped_params):
        return "reasoning_effort"
    if "temperature" in blob and req.temperature is not None and "temperature" not in req.dropped_params:
        return "temperature"
    if (provider == "azure-openai" and "max_completion_tokens" in blob
            and "max_completion_tokens" not in req.dropped_params):
        return "max_completion_tokens"
    return None


def _restore(value: Any, vault: Any) -> Any:
    if isinstance(value, str):
        return vault.restore(value)
    if isinstance(value, list):
        return [_restore(v, vault) for v in value]
    if isinstance(value, dict):
        return {k: _restore(v, vault) for k, v in value.items()}
    return value

"""Prompt assembly: which part goes where, and which parts are redacted.

| Part         | Placed in                                    | Redacted                    | Cached |
| system       | system, first                                | only with redact_system     | yes    |
| documents    | system, after the instructions               | no                          | yes    |
| notice       | system, last; only when something was removed | -                           | no     |
| history      | messages before the final user turn          | yes                         | no     |
| attachments  | final user turn, before the question         | always                      | no     |
| user         | final user turn, last                        | yes                         | no     |
"""
from __future__ import annotations

from dataclasses import dataclass, field
from html import escape
from typing import Protocol

from model_router.common.schemas import Doc, Message

NOTICE = ("Identifiers were replaced with typed placeholders such as [NAME_1], [DOB_1], [PHONE_1], [MRN_1]. "
          "Treat each as the value it stands for, copy placeholders unchanged when you refer to them, "
          "and never guess the original.")


class Redacts(Protocol):
    total: int

    def redact(self, text: str) -> str: ...


@dataclass
class PromptParts:
    system: str                      # instructions, plus the notice when something was redacted
    documents_block: str | None      # <documents>...</documents>, cacheable
    messages: list[Message] = field(default_factory=list)
    notice: bool = False

    @property
    def instructions(self) -> str:
        return self.system[:-len(NOTICE)].rstrip() if self.notice else self.system

    def sent(self) -> list[dict[str, str]]:
        """The messages as they go out, for RedactionReport.sent."""
        system = "\n\n".join(p for p in (self.instructions, self.documents_block or "",
                                          NOTICE if self.notice else "") if p)
        return [{"role": "system", "content": system}] + [m.model_dump() for m in self.messages]


def _tag(name: str, index: int, title: str, content: str) -> str:
    return f'<{name} index="{index}" title="{escape(title, quote=True)}">\n{content}\n</{name}>'


def documents_block(documents: list[Doc] | None) -> str | None:
    if not documents:
        return None
    inner = "\n".join(_tag("document", i, d.title, d.content) for i, d in enumerate(documents, 1))
    return f"<documents>\n{inner}\n</documents>"


def assemble(system: str, user: str, *, documents: list[Doc] | None = None, attachments: list[Doc] | None = None,
             history: list[Message] | None = None, session: Redacts | None = None, redact_system: bool = False,
             placeholder_notice: bool = True) -> PromptParts:
    """Build the parts in prompt order, redacting with session (None = redaction off).
    Redaction runs in reading order so placeholders are numbered by first appearance."""
    if session is not None and hasattr(session, "prime"):
        session.prime(([system] if redact_system else []) + [m.content for m in history or []]
                      + [x for a in attachments or [] for x in (a.title, a.content)] + [user])

    def r(text: str) -> str:
        return session.redact(text) if session is not None and text else text

    instructions = r(system) if redact_system else system
    turns = [Message(role=m.role, content=r(m.content)) for m in history or []]
    blocks = [_tag("attachment", i, r(a.title), r(a.content)) for i, a in enumerate(attachments or [], 1)]
    final = "\n\n".join(blocks + [r(user)])
    turns.append(Message(role="user", content=final))

    notice = bool(session is not None and placeholder_notice and session.total > 0)
    if notice:
        instructions = f"{instructions}\n\n{NOTICE}" if instructions else NOTICE
    return PromptParts(system=instructions, documents_block=documents_block(documents), messages=turns,
                       notice=notice)

"""Strict wire contracts; model replies are untrusted structured data."""
import hashlib
import json
import re
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator


def encoded(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()


def reject_secrets(value):
    raw=encoded(value).decode()
    if re.search(r"(?:sk-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|-----BEGIN [A-Z ]*PRIVATE KEY-----|Bearer [A-Za-z0-9._-]{24,})",raw):
        raise ValueError("SECRET_MATERIAL_REJECTED")


def digest(value):
    return hashlib.sha256(encoded(value)).hexdigest()


class Wire(BaseModel):
    model_config = ConfigDict(extra='forbid', str_max_length=32000)


class Source(Wire):
    ref: str = Field(pattern=r'^[A-Za-z0-9._:/ -]{1,250}$')
    revision: str = Field(min_length=1, max_length=80)
    observed_at: str
    classification: Literal['synthetic', 'private', 'public']
    text: str
    sha256: str = Field(pattern=r'^[a-f0-9]{64}$')

    @model_validator(mode='after')
    def checksum(self):
        if hashlib.sha256(self.text.encode()).hexdigest() != self.sha256:
            raise ValueError('source checksum mismatch')
        return self


class Origin(Wire):
    client: Literal['cli', 'panel', 'codex', 'claude', 'chatgpt']
    conversation_ref: str = Field(min_length=1, max_length=250)
    delivery_capability: Literal['pull', 'unavailable'] = 'pull'


class Intake(Wire):
    request_id: str = Field(min_length=1, max_length=100)
    prompt: str = Field(min_length=1)
    goal: str = Field(min_length=1)
    scope: str = Field(min_length=1)
    exclusions: str = Field(min_length=1)
    deliverables: str = Field(min_length=1)
    constraints: str = Field(min_length=1)
    criteria: str = Field(min_length=1)
    profile: Literal['general', 'crm', 'ui', 'integration', 'architecture', 'process'] = 'general'
    mode: Literal['full', 'review', 'research', 'specification'] = 'full'
    origin: Origin
    sources: list[Source] = Field(default_factory=list, max_length=30)
    parent_run: str | None = None
    contamination: str | None = None
    deadline_seconds: int = Field(default=3600, ge=60, le=14400)
    max_calls: int = Field(default=24, ge=14, le=40)
    max_debate_rounds: int = Field(default=2, ge=0, le=2)

    @model_validator(mode="after")
    def no_secrets(self):
        reject_secrets(self.model_dump())
        return self


class Question(Wire):
    code: str = Field(pattern=r'^Q[1-9][0-9]{0,2}$')
    text: str = Field(min_length=1)
    preliminary_answer: str = Field(min_length=1)


class Proposal(Wire):
    summary: str = Field(min_length=1)
    questions: list[Question] = Field(min_length=1, max_length=50)

    @model_validator(mode='after')
    def unique(self):
        if len({q.code for q in self.questions}) != len(self.questions):
            raise ValueError('duplicate question codes')
        return self


class Merge(Wire):
    origins: list[str] = Field(min_length=1, max_length=100)
    rationale: str = Field(min_length=1)


class Crosswalk(Wire):
    groups: list[Merge] = Field(min_length=1, max_length=100)
    coverage_confirmed: Literal[True]


class Coverage(Wire):
    covered_ids: list[str]
    coverage_confirmed: Literal[True]
    objections: list[str]


class Answer(Wire):
    final_id: str = Field(pattern=r'^F[0-9]{3}$')
    tag: Literal['FACT', 'RECORDED_DECISION', 'PROPOSAL', 'VERIFY', 'OPEN', 'NONE']
    text: str = Field(min_length=1)
    refs: list[str]
    assumptions: list[str]
    verification_state: Literal['source_supported', 'proposed', 'unverified', 'open']


class Answers(Wire):
    answers: list[Answer] = Field(min_length=1, max_length=100)


class Review(Wire):
    final_id: str = Field(pattern=r'^F[0-9]{3}$')
    target_hash: str = Field(pattern=r'^[a-f0-9]{64}$')
    verdict: Literal['MERGED_OK', 'COMPLEMENTARY', 'DISCUSS', 'VERIFY']
    reason: str = Field(min_length=1)
    amendment: str


class Reviews(Wire):
    reviews: list[Review] = Field(min_length=1, max_length=100)


class FinalVerdict(Wire):
    candidate_hash: str = Field(pattern=r'^[a-f0-9]{64}$')
    verdict: Literal['ACCEPT_CANDIDATE', 'DISSENT', 'VERIFY']
    reason: str = Field(min_length=1)
    integration_plan: str = Field(min_length=1)
    acceptance: str = Field(min_length=1)
    rollback: str = Field(min_length=1)
    decisions_needed: list[str]


class Reply(Wire):
    provider: Literal['codex', 'claude']
    cli_version: str = Field(min_length=1)
    model: str = Field(min_length=1)
    identity_evidence: Literal['provider_reported','cli_runtime_reported','requested_unverified','synthetic_fixture']
    payload: dict
    duration_ms: int = Field(ge=0)
    usage: dict = Field(default_factory=dict)
    session_fresh: Literal[True] = True

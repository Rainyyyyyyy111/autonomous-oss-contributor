"""Read-only admission rules for a bounded source repair."""

from __future__ import annotations

import re
from collections.abc import Iterator

from .errors import PublicationConflict
from .models import Issue
from .safety import (
    MAINTAINERS,
    PROTECTED,
    SOURCE_SUFFIXES,
    is_test,
    restricts_automated_contributions,
    security_repair_reason,
)


def maintainer_notes(issue: Issue) -> Iterator[str]:
    if issue.author_association in MAINTAINERS:
        yield issue.body
    for comment in issue.comments:
        if comment.get("authorAssociation") in MAINTAINERS:
            yield comment.get("body") or ""


def prose(text: str) -> Iterator[str]:
    """Quoted replies and code examples do not issue instructions."""
    fence = ""
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith(("```", "~~~")):
            if not fence:
                fence = line[:3]
            elif line.startswith(fence):
                fence = ""
        elif line and not fence and not line.startswith(">") and not raw.startswith(("    ", "\t")):
            yield line.removeprefix("- ").strip()


PR = r"(?:pull requests?|PRs?|patch(?:es)?|fix(?:es)?)"
REF = r"[A-Za-z0-9_][A-Za-z0-9_./-]*"
# Only a complete, unconditional directive can select a ref. Mixed or conditional
# guidance is a reason to pass over the issue, never to take the first branch name.
TARGET_PREFIX = (
    rf"(?:please\s+)?(?:target\s+(?:(?:all|your|this|the)\s+)?(?:{PR}\s+(?:at|to|against)\s+)?|"
    rf"(?:base|open|submit|send)\s+(?:(?:a|all|your|this|the)\s+)?{PR}\s+(?:against|on|to)\s+|"
    rf"push your branch and open\s+(?:a\s+)?{PR}\s+against\s+|"
    rf"(?:all\s+)?{PR}\s+(?:(?:must|should)\s+target|go\s+(?:to|against))\s+|"
    rf"(?:the\s+)?(?:active|development|base|target)\s+branch(?:\s+is\s+|:\s*))"
)
BRANCH_NAME = rf"(?:the\s+)?(?:branch\s+)?[`'\"]?(?P<ref>{REF})[`'\"]?(?:\s+branch)?"
ALTERNATIVE = rf"(?:,?\s+(?:not|instead of)\s+(?:the\s+)?[`'\"]?{REF}[`'\"]?(?:\s+branch)?)?"
TARGET = re.compile(TARGET_PREFIX + BRANCH_NAME + ALTERNATIVE + r"[.!]?", re.I)
USE_BRANCH = re.compile(rf"(?:please\s+)?use\s+{BRANCH_NAME}\s+for\s+(?:all\s+)?{PR}[.!]?", re.I)
CHINESE_TARGET = re.compile(
    rf"(?:请)?(?:向|往|针对)\s*[`'\"]?(?P<ref>{REF})[`'\"]?\s*分支提交(?:修复|补丁|\s*PR)[。！]?",
    re.I,
)
BRANCH_GUIDANCE = re.compile(
    rf"\b(?:active|development|target|wrong|correct|maintained) branch\b|"
    rf"\b(?:use|aim for|work (?:on|against))\b[^.!?\n]{{0,55}}\bbranch\b|"
    rf"\b{PR}\b[^.!?\n]{{0,40}}\b(?:go into|based on|merge into|targeting)\b|"
    r"\bbranch\b.{0,50}\b(?:outdated|obsolete|inactive|unmaintained|not (?:active|maintained))\b|"
    rf"\b(?:do not|don't|never)\s+(?:target|use .*branch)|"
    rf"\b(?:target|base|open|submit|send)\b[^.!?\n]{{0,65}}\b{PR}\b[^.!?\n]{{0,30}}\b(?:on|to|against|at)\b|"
    rf"\b{PR}\b[^.!?\n]{{0,50}}\b(?:target|against|branch)\b|"
    rf"\buse\s+\S+\s+(?:branch\s+)?for\s+(?:all\s+)?{PR}\b|"
    r"\b(?:instead of|not|avoid) (?:the )?default branch\b|^(?:please\s+)?target\s+|"
    r"\b(?:default|release) branch\b.{0,45}\b(?:inactive|unmaintained|not (?:active|maintained)|wrong)\b|"
    r"\b(?:branch|PRs?)\b.{0,60}\binstead of\b|(?:目标|开发|默认)分支|向.{1,50}分支提交",
    re.I,
)

# Neither a CLI option nor the verb in "fix a threshold" names a contribution ref.
NON_BRANCH_TERMS = re.compile(
    r"--delete-branch\b|\bfix (?:a|the) threshold\b|"
    r"\b(?:PR|pull request) description\b|\bfix your code\b", re.I,
)
FEATURE_BRANCH_ADVICE = re.compile(
    r"work on a (?:new )?branch"
    r"(?: and keep the installed (?:application|app|tool) separate from the source checkout)?[.!]?",
    re.I,
)


def requested_branch(issue: Issue) -> str | None:
    targets = set()
    for source in (issue.policy, *maintainer_notes(issue)):
        for line in prose(source):
            line = re.sub(r"^\d+[.)]\s+", "", line)
            if re.fullmatch(r"#{1,6}\s+(?:target|base|development) branch", line, re.I):
                continue
            for sentence in re.split(r"(?<=[.!?])\s+", line):
                if FEATURE_BRANCH_ADVICE.fullmatch(sentence):
                    continue
                match = (
                    TARGET.fullmatch(sentence)
                    or USE_BRANCH.fullmatch(sentence)
                    or CHINESE_TARGET.fullmatch(sentence)
                )
                if match:
                    ref = match["ref"].removesuffix(".")
                    if ref.lower() == "default" and "default branch" in sentence.lower():
                        ref = issue.default_branch
                    if not ref or ref.lower() in {"it", "this", "that", "here", "not", "elsewhere"}:
                        raise PublicationConflict(
                            "unclear contribution branch in maintainer guidance"
                        )
                    targets.add(ref)
                elif BRANCH_GUIDANCE.search(NON_BRANCH_TERMS.sub("", sentence)):
                    raise PublicationConflict("unclear contribution branch in maintainer guidance")
    if len(targets) > 1:
        raise PublicationConflict("conflicting contribution branch guidance")
    return next(iter(targets), None)


# Match the requested deliverable, rather than incidental mentions in reproducers.
NON_SOURCE_TITLE = re.compile(
    r"^(?:\[(?:docs?|documentation|question|feature request)\]|(?:feature request|docs only|question)\s*:|"
    r"(?:please\s+)?(?:document\b|(?:add|update|write|improve) (?:the )?(?:docs?|documentation)\b|"
    r"(?:publish|release) (?:to|on) pypi\b|package\b.*\b(?:tarball|sdist|wheel)\b)|"
    r"(?:mypy|typing|type) stubs?\b|(?:add|provide) (?:type |typing )?stubs?\b|"
    r"(?:available )?(?:package (?:in|on) )?pypi (?:package |version )?is (?:out of date|outdated)\b)",
    re.I,
)
RELEASE_REQUEST = re.compile(
    r"(?:(?:please|(?:could|can) you)\s+)?(?:publish|release|cut)\s+"
    r"(?:(?:a|the|new|next|version|release)\b\s*)*(?:v?\d[\w.-]*)?"
    r"(?:\s+(?:on|to) PyPI)?[?!.]?",
    re.I,
)
USAGE_QUESTION = re.compile(r"^(?:how (?:do|can|should) (?:i|we)|does .+ support)\b", re.I)
SOURCE_FAILURE = re.compile(
    r"\b(?:regression|regressed|crash(?:es)?|expected|used to work)\b", re.I
)
DECLINED_PR = re.compile(
    r"\b(?:do not|don't|please don't) (?:open|submit|send) (?:a |any )?(?:PRs?|pull requests?|patch(?:es)?)\b|"
    r"\b(?:not accepting|won't accept|not planning to accept) (?:new |any )?(?:PRs?|pull requests?|patches)\b|"
    r"\bno (?:code|source) (?:change|fix)(?:s|es)? (?:is |are )?(?:needed|required)\b",
    re.I,
)
MAINTAINER_DECLINES = re.compile(
    r"^(?:(?:this|it|this behavior|this behaviour) (?:is|works) |this is )?"
    r"(?:working as intended|as intended|by design|not a bug|a feature request|docs?[- ]only|documentation[- ]only|"
    r"(?:we )?(?:won't|will not) fix|please (?:do not|don't) (?:fix|submit a (?:PR|patch)))\b",
    re.I,
)
REQUIRED_EDIT = re.compile(
    r"(?:^(?:please )?(?:change|edit|update|modify|add|remove)\s+|"
    r"\b(?:requires?|must|needs? to)\s+(?:(?:changes?|edits?) to|chang(?:e|ing)|edit(?:ing)?|updat(?:e|ing)|modif(?:y|ying))\s+)"
    r"[`'\"]?((?:[\w.-]+/)*(?:[\w.-]+\.[\w-]+|Dockerfile|Makefile|BUILD|WORKSPACE|LICENSE))\b",
    re.I,
)


MISSING_PROVIDER_CONDITION = re.compile(
    r"\b(?:if|when) no (?:viable|available|configured) (?:LLM|AI)"
    r"(?: or TTS)? providers? (?:exists?|is available|are available)\b", re.I,
)


def maintainer_reason(issue: Issue) -> str | None:
    for note in maintainer_notes(issue):
        for line in prose(note):
            # A missing runtime provider is a diagnostic condition, not contributor guidance.
            authorship = MISSING_PROVIDER_CONDITION.sub("if the provider is unavailable", line)
            if restricts_automated_contributions(authorship) or DECLINED_PR.search(line) or MAINTAINER_DECLINES.search(line):
                return "maintainer indicates no automated source fix is wanted"
    return None


def scope_reason(issue: Issue) -> str | None:
    if reason := security_repair_reason(issue):
        return reason
    labels = {label.lower() for label in issue.labels}
    bug = bool(labels & {"bug", "type: bug", "kind/bug"})
    non_source_labels = {
        "question",
        "documentation",
        "docs",
        "feature request",
        "type: question",
        "type: documentation",
    }
    if labels & {"wontfix", "won't fix", "invalid", "duplicate"} or (
        not bug and labels & non_source_labels
    ):
        return "issue label indicates work outside a bounded source repair"
    title = issue.title.strip()
    if NON_SOURCE_TITLE.search(title) or RELEASE_REQUEST.fullmatch(title):
        return "requested deliverable is outside a bounded source repair"
    if USAGE_QUESTION.search(title) and not (bug or SOURCE_FAILURE.search(issue.body)):
        return "usage or support question without a stated source regression"
    for source in (issue.title, issue.body, *maintainer_notes(issue)):
        for line in prose(source):
            for match in REQUIRED_EDIT.finditer(line):
                if re.search(r"\b(?:not|never|hardly)\s+$", line[: match.start()], re.I):
                    continue
                path = match[1].rstrip(".")
                if PROTECTED.search(path) or is_test(path) or not path.endswith(SOURCE_SUFFIXES):
                    return f"requested change requires a file outside the repair scope: {path}"
    return None

"""Verify Node's structured test events without trusting the test process's stdout."""

import base64
import json

from .errors import EnvironmentFailure, ValidationFailure
from .models import CommandResult

# The runner loads this reporter in its parent process. Ignore console output
# and emit only test events, so printed TAP or JSON cannot stand in for a result.
NODE_REPORTER = """
import {resolve} from 'node:path';

export default async function* (stream) {
    for await (const {type, data} of stream) {
        if (type === 'test:summary' && !data.file) {
            yield JSON.stringify({summary: data.counts}) + '\\n';
        }
        if (type !== 'test:pass' && type !== 'test:fail') continue;
        const error = data.details?.error;
        if (data.details?.type === 'suite' &&
            (!error || error.failureType === 'subtestsFailed')) continue;
        yield JSON.stringify({
            name: data.name,
            test: data.details?.type === 'test' && !!data.file &&
                resolve(data.name) !== resolve(data.file),
            passed: type === 'test:pass',
            subtestsFailed: error?.failureType === 'subtestsFailed',
            assertion: error?.failureType === 'testCodeFailure' &&
                error.cause?.name === 'AssertionError' && error.cause.code === 'ERR_ASSERTION',
        }) + '\\n';
    }
}
"""


def javascript_regression_argv(path: str) -> list[str]:
    reporter = base64.b64encode(NODE_REPORTER.encode()).decode()
    return ["node", "--test", f"--test-reporter=data:text/javascript;base64,{reporter}", f"./{path}"]


def check_javascript_report(result: CommandResult, *, expect_failure: bool) -> None:
    if result.code in {126, 127}:
        raise EnvironmentFailure("the configured runner could not start Node.js")
    if result.code != int(expect_failure):
        raise ValidationFailure(
            "Node.js regression must fail on original source" if expect_failure
            else "Node.js regression did not pass after the fix"
        )
    try:
        *cases, final = [json.loads(line) for line in result.output.splitlines()]
        summary = final["summary"]
        valid = (
            bool(cases) and all(case["test"] for case in cases)
            and summary["tests"] == len(cases)
            and not any(summary[field] for field in ("skipped", "todo", "cancelled"))
        )
        failures = [case for case in cases if not case["passed"]]
        counts_match = summary["failed"] == len(failures) and summary["passed"] == len(cases) - len(failures)
    except (ValueError, KeyError, TypeError):
        raise ValidationFailure("regression did not produce valid Node.js test evidence") from None
    if not valid:
        raise ValidationFailure("Node.js regression has errors, skipped tests or no collected tests")
    if not counts_match:
        raise ValidationFailure("Node.js test evidence disagrees with its summary")
    if expect_failure and (
        not any(case.get("assertion") for case in failures)
        or not all(case.get("assertion") or case.get("subtestsFailed") for case in failures)
    ):
        raise ValidationFailure("original-code Node.js regression must fail on a real assertion")
    if not expect_failure and failures:
        raise ValidationFailure("Node.js regression assertions still fail")

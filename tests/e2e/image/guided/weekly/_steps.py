import re

STEP = re.compile(r"\[(?:INFO\]: (?=.+\.\.\.$)|QUESTION\]: )(.+)$", re.MULTILINE)
COMMAND = re.compile(r"^ {2}Running: (.+)$", re.MULTILINE)
STOPPED = re.compile(r"\A(lim (?:never printed|did not) .+):$", re.MULTILINE)
REASON = re.compile(r"\[ERROR\]: (.+)$", re.MULTILINE)
CLEAN_UP = "[INFO]: Cleaning up..."
ONLY_THE_CLEAN_UP_FAILED = "The work is done"


def named_failure(report: str) -> str:
    reason = ["it printed no error", *STOPPED.findall(report), *REASON.findall(report)][-1]
    work = report.partition(CLEAN_UP)[0]
    cleaned = reason.startswith(ONLY_THE_CLEAN_UP_FAILED)
    steps, commands = (CLEAN_UP, report) if cleaned else (work, work)
    step = ["none", *STEP.findall(steps)][-1].removesuffix("...")
    command = ["none", *COMMAND.findall(commands)][-1]
    return f"lim failed in the step {step!r}, its last command was {command!r}: {reason}"

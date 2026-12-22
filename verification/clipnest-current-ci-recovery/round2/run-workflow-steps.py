#!/usr/bin/env python3
"""Run and record every shell command declared by the current CI workflow."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml


WORKFLOW = Path(".github/workflows/ci.yml")
REPORT = Path("verification/clipnest-current-ci-recovery/round2/workflow-steps.json")
RUNNER_TEMP = Path("/tmp/clipnest-ci-runner-temp")


def main() -> int:
    workflow = yaml.safe_load(WORKFLOW.read_text())
    head_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    actions = []
    commands = []
    for job_name, job in workflow["jobs"].items():
        for step in job["steps"]:
            if "uses" in step:
                actions.append({"job": job_name, "name": step.get("name", step["uses"]), "uses": step["uses"]})
                continue
            command = step.get("run")
            if command is not None:
                commands.append(
                    {
                        "job": job_name,
                        "name": step.get("name", command.splitlines()[0]),
                        "command": command,
                        "env": step.get("env", {}),
                    }
                )

    RUNNER_TEMP.mkdir(parents=True, exist_ok=True)
    report = {
        "workflow": str(WORKFLOW),
        "head_sha": head_sha,
        "started_at_utc": datetime.now(timezone.utc).isoformat(),
        "python": sys.version.split()[0],
        "scope": "all workflow run commands; GitHub Actions uses steps are not executed locally",
        "actions_not_executed_locally": actions,
        "steps": [],
    }
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(
        f"CI_LOCAL_START head_sha={head_sha} workflow_run_steps={len(commands)} "
        f"actions_not_executed={len(actions)}",
        flush=True,
    )

    for index, step in enumerate(commands, start=1):
        environment = os.environ.copy()
        for key, value in step["env"].items():
            environment[key] = value.replace("${{ runner.temp }}", str(RUNNER_TEMP))
        print(
            f"\nCI_STEP_START {index}/{len(commands)} {step['name']}\n"
            f"$ {step['command']}",
            flush=True,
        )
        result = subprocess.run(
            ["bash", "--noprofile", "--norc", "-e", "-o", "pipefail", "-c", step["command"]],
            env=environment,
            check=False,
        )
        report["steps"].append(
            {
                "index": index,
                "job": step["job"],
                "name": step["name"],
                "command": step["command"],
                "exit_code": result.returncode,
            }
        )
        print(
            f"CI_STEP_RESULT head_sha={head_sha} index={index} "
            f"exit_code={result.returncode}",
            flush=True,
        )
        report["finished_at_utc"] = datetime.now(timezone.utc).isoformat()
        report["exit_code"] = result.returncode
        REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        if result.returncode:
            return result.returncode

    if head_sha != subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip():
        raise RuntimeError("HEAD changed while local CI commands were running")
    report["finished_at_utc"] = datetime.now(timezone.utc).isoformat()
    report["exit_code"] = 0
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(
        f"CI_ALL_RUN_COMMANDS_GREEN head_sha={head_sha} "
        f"run_steps={len(commands)}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

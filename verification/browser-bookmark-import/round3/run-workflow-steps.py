import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    output = parser.parse_args().output
    head_sha = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], text=True
    ).strip()
    changed_paths = subprocess.check_output(
        ["git", "diff", "--name-only", "HEAD"], text=True
    ).splitlines()
    assert all(
        path.startswith(".github/workflows/")
        or path.startswith("verification/browser-bookmark-import/")
        for path in changed_paths
    ), changed_paths
    run_steps = []
    actions = []
    for workflow in sorted(Path(".github/workflows").glob("*.yml")):
        config = yaml.load(workflow.read_text(), Loader=yaml.BaseLoader)
        triggers = config.get("on", {})
        assert triggers.get("pull_request", {}).get("branches") == ["main"], workflow
        assert "ai/**" in triggers.get("push", {}).get("branches", []), workflow
        assert "workflow_dispatch" in triggers, workflow
        for job_name, job in config["jobs"].items():
            assert int(job.get("timeout-minutes", 0)) == 6, (workflow, job_name)
            for step in job["steps"]:
                if "uses" in step:
                    actions.append(step["uses"])
                    continue
                assert "if" not in step, "Conditional run steps need explicit handling"
                run_steps.append(
                    {
                        "workflow": str(workflow),
                        "job": job_name,
                        "name": step.get("name", step["run"]),
                        "command": step["run"],
                    }
                )
    runner = Path("verification/browser-bookmark-import/round2/run-ci-exact.sh")
    prefix = "#!/usr/bin/env bash\nset -euo pipefail\n\n"
    remaining = runner.read_text()
    assert remaining.startswith(prefix)
    remaining = remaining[len(prefix) :]
    for step in run_steps:
        command = step["command"].rstrip("\n")
        assert remaining.startswith(command), step["name"]
        remaining = remaining[len(command) :].lstrip("\n")
    assert not remaining
    smoke_steps = sum("python scripts/smoke_" in step["command"] for step in run_steps)
    expected_step_count = len(run_steps)
    report = {
        "head_sha": head_sha,
        "started_at_utc": datetime.now(timezone.utc).isoformat(),
        "python": sys.version.split()[0],
        "TMPDIR": os.environ.get("TMPDIR"),
        "PIP_CONSTRAINT": os.environ.get("PIP_CONSTRAINT"),
        "runner_matches_workflow_run_steps": True,
        "evidence_only_tracked_changes": changed_paths,
        "scope": "local run commands only; GitHub actions and checks not verified",
        "actions_not_executed_locally": actions,
        "steps": [],
    }
    print(json.dumps(report, ensure_ascii=False), flush=True)
    for index, step in enumerate(run_steps, start=1):
        print(
            f"\nCI_STEP_START {index}/{expected_step_count} {step['name']}",
            flush=True,
        )
        print(step["command"], flush=True)
        result = subprocess.run(
            ["bash", "-e", "-o", "pipefail", "-c", step["command"]],
            check=False,
        )
        report["steps"].append(
            {"index": index, **step, "exit_code": result.returncode}
        )
        print(
            f"CI_STEP_RESULT head_sha={head_sha} index={index} "
            f"exit_code={result.returncode}",
            flush=True,
        )
        report["finished_at_utc"] = datetime.now(timezone.utc).isoformat()
        report["exit_code"] = result.returncode
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        if result.returncode:
            return result.returncode
    assert head_sha == subprocess.check_output(
        ["git", "rev-parse", "HEAD"], text=True
    ).strip()
    print(
        f"CI_ALL_RUN_STEPS_GREEN head_sha={head_sha} "
        f"steps={expected_step_count} smoke={smoke_steps}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

import re
from pathlib import Path

import yaml

BUILD = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "build-exe.yml"


def test_the_windows_pane_test_reports_the_engines_connections_after_each_mode_before_it_can_fail():
    """AH-348: Edge's ERR_NO_BUFFER_SPACE needs numbers from the real runner before anyone picks a fix."""
    jobs = yaml.safe_load(BUILD.read_text(encoding="utf-8"))["jobs"]
    run = next(s["run"] for s in jobs["new-user"]["steps"] if "node run.mjs flow" in s.get("run", ""))
    lines = [ln.strip() for ln in run.splitlines()]
    for mode in ("flow", "flow2", "flow3"):
        start = next(i for i, ln in enumerate(lines) if ln.startswith(f"node run.mjs {mode}"))
        end = next(i for i in range(start, len(lines)) if "throw" in lines[i])
        assert any(re.fullmatch(rf"& \$net {mode}", ln) for ln in lines[start + 1:end]), mode
    report = run[run.index("$net = {"):run.index("node run.mjs flow")]
    assert "Get-NetTCPConnection -LocalPort 5055" in report
    assert "DynamicPortRangeStartPort" in report and "DynamicPortRangeNumberOfPorts" in report

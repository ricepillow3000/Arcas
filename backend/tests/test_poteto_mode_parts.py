import json
import os
import subprocess
from pathlib import Path

HOOK = Path(__file__).resolve().parents[2] / ".claude/hooks/poteto-mode-on.sh"
LIMIT = 9000


def _parts(tmp_path, text):
    skill = tmp_path / "cfg/plugins/cache/cursor-plugins/pstack/9.9.9/skills/poteto-mode/SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text(text)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "claude"
    fake.write_text("#!/bin/sh\necho pstack@cursor-plugins\n")
    fake.chmod(0o755)
    env = {**os.environ, "HOME": str(tmp_path), "CLAUDE_CONFIG_DIR": str(tmp_path / "cfg"),
           "PATH": f"{bin_dir}:{os.environ['PATH']}"}
    out = []
    for n in (1, 2, 3):
        res = subprocess.run([str(HOOK), str(n)], env=env, capture_output=True, text=True, check=True)
        if res.stdout.strip():
            out.append(json.loads(res.stdout)["hookSpecificOutput"]["additionalContext"])
    return skill, out


def test_every_part_says_its_number_and_where_the_official_file_is(tmp_path):
    skill, parts = _parts(tmp_path, "line\n" * 3000)
    assert len(parts) == 2
    for n, part in enumerate(parts, 1):
        head = part.split("\n\n", 1)[0]
        assert f"part {n} of 2" in head and str(skill) in head and "any order" in head


def test_parts_glue_back_into_the_official_file_and_none_gets_cut(tmp_path):
    text = "short\n" * 500 + "x" * 15000 + "\nend\n"
    _, parts = _parts(tmp_path, text)
    assert all(len(p) <= LIMIT for p in parts)
    assert "".join(p.split("\n\n", 1)[1] for p in parts) == text

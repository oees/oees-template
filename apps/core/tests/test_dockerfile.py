"""The Dockerfile builds on the App Platform builder, not only on Docker BuildKit."""

import re
from pathlib import Path

from django.conf import settings


def _instructions() -> list[str]:
    """Each instruction of the Dockerfile as one string, without comments."""
    dockerfile = Path(settings.BASE_DIR) / "Dockerfile"
    lines = [
        line
        for line in dockerfile.read_text(encoding="utf-8").splitlines()
        if not line.lstrip().startswith("#")
    ]
    # A line that ends with a backslash continues on the next line.
    steps = re.split(r"(?<!\\)\n", "\n".join(lines))
    return [step.strip() for step in steps if step.strip()]


def _is(step: str, keyword: str) -> bool:
    return step.upper().startswith(f"{keyword} ")


def test_no_run_step_depends_on_a_buildkit_mount() -> None:
    """App Platform ignores RUN --mount, so a bind-mounted file is missing in its build.

    Then `uv sync` finds no pyproject.toml, and the build fails. The image job of CI
    still passes, because Docker Buildx supports the mounts.
    """
    run_steps = [step for step in _instructions() if _is(step, "RUN")]

    assert run_steps
    assert [step for step in run_steps if "--mount" in step] == []


def test_each_dependency_step_has_the_lock_and_the_project_file_of_its_stage() -> None:
    steps = _instructions()
    syncs = [index for index, step in enumerate(steps) if "uv sync" in step]

    assert syncs
    for index in syncs:
        stage_start = max(i for i in range(index) if _is(steps[i], "FROM"))
        stage = steps[stage_start:index]
        copied = " ".join(step for step in stage if _is(step, "COPY"))
        assert "pyproject.toml" in copied, steps[index]
        assert "uv.lock" in copied, steps[index]

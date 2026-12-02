"""The image builds on the App Platform builder and holds only what the app needs."""

import re
from fnmatch import fnmatch
from pathlib import Path

from django.conf import settings

# The build reads these paths: uv sync, compilemessages, collectstatic and the runtime.
BUILD_INPUTS = (
    "pyproject.toml",
    "uv.lock",
    "manage.py",
    "config",
    "apps",
    "templates",
    "static",
    "locale",
)


def _dockerignore_patterns() -> list[str]:
    """Each pattern of .dockerignore, without comments and blank lines."""
    dockerignore = Path(settings.BASE_DIR) / ".dockerignore"
    lines = (
        line.strip() for line in dockerignore.read_text(encoding="utf-8").splitlines()
    )
    return [line for line in lines if line and not line.startswith("#")]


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


def test_the_build_context_leaves_out_agent_files_notes_docs_and_tests() -> None:
    """COPY . . copies the whole build context into the production image.

    HANDOFF.md can name staff. The app does not use the agent files, docs, dev scripts
    and tests at runtime.
    """
    patterns = _dockerignore_patterns()

    for pattern in (
        ".claude",
        ".oees-agents.*",
        "AGENTS.md",
        "HANDOFF.md",
        "docs",
        "scripts",
        "**/tests",
        ".coverage.*",
        "coverage.xml",
    ):
        assert pattern in patterns


def test_the_build_context_keeps_the_inputs_of_the_build() -> None:
    excluded = [
        pattern for pattern in _dockerignore_patterns() if not pattern.startswith("!")
    ]

    assert [
        (path, pattern)
        for path in BUILD_INPUTS
        for pattern in excluded
        if fnmatch(path, pattern)
    ] == []

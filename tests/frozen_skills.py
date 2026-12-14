"""Replay registered probes with their original skills, leaving live skills intact."""
from contextlib import contextmanager
import json
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

from score_parts import skill_library
from score_parts.agent_tools import sha


@contextmanager
def frozen_skills(probe):
    base = Path("docs/baselines") / f"{probe}-runtime"
    manifest = json.loads(base.with_suffix(".json").read_text(encoding="utf-8"))
    archive = base.with_suffix(".zip")
    if sha(archive) != manifest["archive_sha256"]:
        raise ValueError("Historical runtime archive changed")

    with TemporaryDirectory() as directory:
        root = Path(directory)
        with ZipFile(archive) as bundle:
            for skill in skill_library.NAMES:
                for relative in ("SKILL.md", "references/rules.md"):
                    path = root / skill / relative
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(bundle.read(f"score_parts/skills/{skill}/{relative}"))

        # The frozen manifests contain Windows paths. Redirect only the probe's
        # file lookup and the library reader. Keep both digest checks active.
        def skill_path(name):
            return root / PureWindowsPath(name).relative_to("src/score_parts/skills")

        with patch(f"{probe}_specs.Path", skill_path), patch.object(skill_library, "root", lambda: root):
            yield root

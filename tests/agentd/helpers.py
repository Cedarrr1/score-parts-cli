"""Shared fixtures for the agentd test suite (offline only)."""

from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path
from typing import ClassVar

from score_parts import batch


def score_xml(measures: int = 80, *, title: str = "Agentd Fixture") -> str:
    """A deterministic single-part 4/4 score that Verovio can engrave."""

    body = []
    for index in range(1, measures + 1):
        attrs = ""
        if index == 1:
            attrs = (
                "<attributes><divisions>480</divisions><key><fifths>0</fifths></key>"
                "<time><beats>4</beats><beat-type>4</beat-type></time>"
                "<clef><sign>G</sign><line>2</line></clef></attributes>"
            )
        notes = "".join(
            "<note><pitch><step>C</step><octave>5</octave></pitch>"
            "<duration>480</duration><type>quarter</type></note>"
            for _ in range(4)
        )
        body.append(f'<measure number="{index}">{attrs}{notes}</measure>')
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE score-partwise PUBLIC "-//Recordare//DTD MusicXML 4.0 Partwise//EN" '
        '"http://www.musicxml.org/dtds/partwise.dtd">\n'
        '<score-partwise version="4.0"><work><work-title>'
        + title
        + "</work-title></work><part-list><score-part id=\"P1\">"
        "<part-name>Violin 1</part-name></score-part></part-list>"
        '<part id="P1">' + "".join(body) + "</part></score-partwise>"
    )


class TempFixture(unittest.TestCase):
    """Builds one source file + one rendered batch per test class."""

    source: ClassVar[Path]
    batch_dir: ClassVar[Path]
    root: ClassVar[Path]
    _tempdir: ClassVar[tempfile.TemporaryDirectory] | None = None

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls._tempdir = tempfile.TemporaryDirectory(prefix="agentd-test-")
        cls.root = Path(cls._tempdir.name)
        cls.source = cls.root / "fixture.musicxml"
        cls.source.write_text(score_xml(), encoding="utf-8")
        cls.batch_dir = batch.run_batch([cls.source], cls.root / "out", scale=70)

    @classmethod
    def tearDownClass(cls) -> None:
        super().tearDownClass()
        if cls._tempdir is not None:
            cls._tempdir.cleanup()
            cls._tempdir = None

    def make_session_dir(self, name: str = "session") -> Path:
        return self.root / name

    def part_ref(self) -> str:
        manifest = batch.read_manifest(self.batch_dir)
        return str(manifest["scores"][0]["outputs"][0]["id"])


def copy_tree(src: Path, dst: Path) -> Path:
    shutil.copytree(src, dst)
    return dst

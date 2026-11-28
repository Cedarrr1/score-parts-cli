import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET

from score_parts.ai_client import request_page, save_review
from score_parts.batch import read_manifest, save_manifest
from score_parts.investigation import _boundary_music, page_binding, region


class ReviewTests(unittest.TestCase):
    def test_boundary_counts_explicit_rests_at_encoded_tempo(self):
        measures = list(ET.fromstring("""<part>
          <measure number="1"><attributes><divisions>2</divisions></attributes>
            <direction><sound tempo="120"/></direction></measure>
          <measure number="2"><note><pitch/></note><note><rest/><duration>4</duration></note></measure>
          <measure number="3"><note><rest/><duration>2</duration></note><note><pitch/></note></measure>
        </part>"""))
        self.assertEqual(_boundary_music(measures, 2, 3)["rest_seconds"], 1.5)
        ET.SubElement(measures[1].find("note"), "tie", type="start")
        self.assertIsNone(_boundary_music(measures, 2, 3)["rest_seconds"])

    def test_invalid_rectangles(self):
        for bounds in ([0,0,1,1.1], [0,0,0,1], [0,0,float("nan"),1], [False,0,1,1], "page"):
            self.assertIsNone(region(bounds))
        self.assertEqual(region([.1,.2,.3,.4]), [.1,.2,.3,.4])

    def test_late_page_review_during_layout_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            batch = Path(tmp)
            old = dict(file="old.pdf", id="P2", name="Piano", findings=[], pages=2, expected_measures=10)
            score = dict(outputs=[old], title="Test", status="completed", source="test.xml", source_sha256="abc")
            manifest = dict(scores=[score], created_at="test", ai_findings=[])
            (batch / "old.pdf").write_bytes(b"original")
            save_manifest(batch,manifest)
            binding = page_binding(batch,score,old,2)
            with patch("score_parts.ai_client.urllib.request.urlopen", return_value=io.BytesIO(
                    json.dumps(dict(findings=[dict(region=[.1,.2,.3,.4],check="verify spacing")])).encode())):
                review = request_page(batch,old["file"],2, endpoint="https://example.com",trial_token="token",
                                      consent=True,expected_binding=binding,preview_png=b"selected page")
            new = dict(old,file="new.pdf",template="formal",previous_layout=old,findings=[])
            (batch/"new.pdf").write_bytes(b"formal")
            score["outputs"] = [new]
            save_manifest(batch,manifest)
            save_review(batch,review)
            chosen = read_manifest(batch)["scores"][0]["outputs"][0]
            self.assertEqual(chosen["findings"], [])
            issue = chosen["previous_layout"]["findings"][0]
            self.assertEqual(issue["binding"], binding)
            self.assertEqual(issue["region"], [.1,.2,.3,.4])
            self.assertEqual(issue["page"], 2)


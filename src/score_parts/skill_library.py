"""Versioned project skills. The none arm exposes no names or load operation."""
from pathlib import Path
import hashlib

NAMES = ("score-extract", "qa-triage", "layout-repair")
DESCRIPTIONS = {
 "D1": {
  "score-extract": "Use when selecting a declared score part and extracting it. Produces verified part MusicXML.",
  "qa-triage": "Use when verification findings require diagnosis. Produces an evidence-based repair or escalation decision.",
  "layout-repair": "Use when a structurally valid part exceeds its page target or has geometric layout findings. Produces a re-rendered verified candidate."},
 "D2": {"score-extract": "score part extract split instrument MusicXML",
        "qa-triage": "QA diagnose error findings investigate evidence",
        "layout-repair": "layout scale margin sparse page density repair"},
 "D3": {
  "score-extract": "Extract a declared independent part to MusicXML. Use for part-ID selection; OMR and shared-staff splitting require escalation.",
  "qa-triage": "Diagnose verifier findings and select repair or escalation. Use for uncertain failures; it does not authorize musical edits.",
  "layout-repair": "Repair geometric layout of structurally valid parts. Use for scale, margins or page limits; musical page-turn safety remains unchecked."}}


def root():
    return Path(__file__).parent / "skills"


def body(name):
    if name not in NAMES:
        raise ValueError("Unknown skill")
    return (root() / name / "SKILL.md").read_text(encoding="utf-8").split("---", 2)[2].strip()


def reference(name):
    if name not in NAMES:
        raise ValueError("Unknown skill")
    return (root() / name / "references" / "rules.md").read_text(encoding="utf-8")


def index(variant="D1", names=NAMES):
    return [{"name": n, "description": DESCRIPTIONS[variant][n]} for n in names]


def fingerprint():
    return hashlib.sha256("".join(n + body(n) + reference(n) for n in NAMES).encode()).hexdigest()


def context(mode, variant="D1", names=NAMES):
    if mode == "none":
        return ""
    result = "Skill index: " + str(index(variant, names))
    if mode == "full":
        result += "\n" + "\n".join(n + ": " + body(n) + "\n" + reference(n) for n in names)
    elif mode == "hybrid":
        result += "\nAfter every mutation inspect the verification evidence; unresolved structural failures require escalation."
    return result

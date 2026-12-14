"""Generate two A4 proofs of one part using matching music layout parameters."""
import argparse
from pathlib import Path

from score_parts.engine import convert


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("part", help="MusicXML part ID")
    parser.add_argument("output", type=Path)
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args()
    for name in ("rehearsal", "formal"):
        convert(args.source, args.output, chosen_parts=[args.part],
                scale=70, margin_mm=12, fit_music=True, formal=name == "formal",
                filename_pattern=name, overwrite=args.overwrite)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Read fidelity-score result JSON, compare overall score against threshold, write verdict.

Used by the verify command node in d2c-figma-to-arkui pipeline.
"""
import argparse
import json
import sys
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, help="fidelity-score result.json path")
    parser.add_argument("--output", required=True, help="verify result.json output path")
    parser.add_argument("--threshold", type=float, default=80.0, help="pass threshold")
    parser.add_argument("--score-field", default="overall", help="field name for score")
    args = parser.parse_args()

    input_path = Path(args.input)
    if not input_path.exists():
        result = {"verdict": "FAILED", "error": f"input not found: {input_path}"}
    else:
        with input_path.open(encoding="utf-8") as f:
            data = json.load(f)
        run_success = bool(data.get("run_success", False))
        screenshot_success = bool(data.get("screenshot_success", False))
        error = data.get("error")
        if not run_success:
            result = {"verdict": "FAILED", "error": error or "fidelity-score run failed"}
        elif not screenshot_success:
            result = {"verdict": "BLOCKED", "error": error or "screenshot capture failed"}
        else:
            score = float(data.get(args.score_field, 0) or 0)
            issues = data.get("issues", [])
            if score >= args.threshold:
                verdict = "PASSED"
            elif issues:
                verdict = "NEEDS_FIX"
            else:
                verdict = "BLOCKED"
            result = {
                "verdict": verdict,
                "score": score,
                "threshold": args.threshold,
                "issues_count": len(issues),
            }

    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())

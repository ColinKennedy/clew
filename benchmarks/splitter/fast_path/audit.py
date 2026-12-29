"""Join fresh QML results to the saved baseline by case name for diagnosis only."""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

from .study import DIR


def main() -> None:
    """Join new results to the saved control results by case and write them."""
    # Only the archived control column is used to compare against the older system.
    controls = {
        row["case"]: row
        for row in map(json.loads, (DIR / "audit.jsonl").read_text(encoding="utf-8").splitlines())
        if row["group"] == "original"
    }
    changes: Counter[tuple[str, str]] = Counter()

    with Path(sys.argv[2]).open("w", encoding="utf-8") as stream:
        for line in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            name = r["case"]
            method = "edits" if "edits" in r["decisions"] else "fallback"
            result = {k: r[k] for k in ("group", "case", "request", "supported", "expected")}

            if r["group"] == "original":
                row = controls[name]

                if row["request"] != r["request"]:
                    raise ValueError(
                        f"The baseline request does not match the result's request for {name!r}."
                    )

                result["baseline"] = row["baseline"]

                if r["supported"]:
                    changes[result["baseline"], r["decisions"][method]["stage"]] += 1

            for key, d in r["decisions"].items():
                if not d["plans"]:
                    result[key] = d["stage"]

                    continue

                run = d["runs"][0]

                if not r["supported"]:
                    result[key] = "unsafe"
                elif run["issues"] or not run["done"]:
                    result[key] = "execution"
                elif run["skipped"]:
                    result[key] = "skipped"
                elif run["actual"] != r["expected"]:
                    result[key] = "path"
                else:
                    result[key] = "exact"

                if key == method:
                    result["actions"] = run["actual"]
                    result["skips"] = run["skipped"]
                    result["issues"] = run["issues"]
                    result["note"] = d["plans"][0][2]

            print(json.dumps(result, ensure_ascii=False), file=stream)

    print(changes)


if __name__ == "__main__":
    main()

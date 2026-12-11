#!/usr/bin/env python3
"""Conservative, offline text comparison. A clean result is NOT semantic approval."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import sys

NUMBER_CORE = r"(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+)(?:[eE][+\-−]?\d+)?"
NUMBER_BASE = r"(?:(?:[<>≤≥]=?\s*)|(?<![A-Za-z0-9_.]))[+\-−]?" + NUMBER_CORE
NUMBERS = re.compile(NUMBER_BASE + r"(?:\s*[%％])?(?!\d|\.\d)")
STATISTICS = re.compile(
    r"(?<![A-Za-z0-9_])(?:[pP]|[rRtTF]|β|α)\s*(?:<=|>=|<|>|=|≤|≥)\s*[+\-−]?" + NUMBER_CORE
)
UNIT_ATOM = r"(?:mmol|mol|mg|μg|µg|kg|mL|ml|mm|cm|km|min|day|g|L|m|h|s)"
UNITS = re.compile(
    NUMBER_BASE + r"\s*(?:°\s*[CF]|mg/mL|μg/mL|µg/mL|mmol/L|mol/L|"
    r"mmHg|MHz|kHz|Hz|rpm|mm|cm|km|mg|μg|µg|kg|mL|ml|L|g|m|h|min|ms|s|"
    r"个百分点|百分点|小时|分钟|秒|天|周|个月|年|毫克|克|千克|厘米|毫米|米)"
    r"(?:\s*/\s*" + UNIT_ATOM + r")*(?=$|[^A-Za-z])"
)
CITATIONS = re.compile(
    r"\[\s*\d+[a-z]?(?:\s*[,;–—-]\s*\d+[a-z]?)*\s*\]"
    r"|\([^()\n]{0,160}(?:18|19|20)\d{2}[a-z]?[^()\n]{0,50}\)"
    r"|（[^（）\n]{0,160}(?:18|19|20)\d{2}[a-z]?[^（）\n]{0,50}）"
    r"|\\cite[a-zA-Z*]*\{[^{}\n]+\}"
)


def canonical(value):
    # Whitespace and fullwidth percent only; do not normalize minus signs or units.
    return re.sub(r"\s+", "", value).replace("％", "%")


def tokens(pattern, text):
    return Counter(canonical(m.group(0)) for m in pattern.finditer(text))


def difference(before, after):
    return {"missing": dict(before - after), "added": dict(after - before)}


def term_present(term, text):
    left = r"(?<![A-Za-z0-9_])" if re.match(r"[A-Za-z0-9_]", term) else ""
    right = r"(?![A-Za-z0-9_])" if re.search(r"[A-Za-z0-9_]$", term) else ""
    return re.search(left + re.escape(term) + right, text) is not None


def validate_manifest(manifest, source):
    if not isinstance(manifest, dict):
        raise ValueError("manifest must be an object")
    unknown = set(manifest) - {"terms", "protected_spans"}
    if unknown:
        raise ValueError("unknown manifest fields: " + ", ".join(sorted(unknown)))
    for key in ("terms", "protected_spans"):
        if not isinstance(manifest.get(key, []), list):
            raise ValueError(key + " must be an array")
    for term in manifest.get("terms", []):
        if not isinstance(term, str) or not term.strip():
            raise ValueError("each term must be a non-empty string")
        if not term_present(term, source):
            raise ValueError("protected term not present in source: " + term)
    for span in manifest.get("protected_spans", []):
        if not isinstance(span, dict) or set(span) - {"text", "kind"}:
            raise ValueError("each protected span needs text and optional kind")
        value = span.get("text")
        if not isinstance(value, str) or not value.strip():
            raise ValueError("protected span text must be non-empty")
        if value not in source:
            raise ValueError("protected span not present in source: " + value)
        if "kind" in span and not isinstance(span["kind"], str):
            raise ValueError("protected span kind must be a string")


def compare(source, candidate, manifest=None):
    if not isinstance(source, str) or not source.strip():
        raise ValueError("source must be non-empty text")
    if not isinstance(candidate, str) or not candidate.strip():
        raise ValueError("candidate must be non-empty text")
    manifest = {} if manifest is None else manifest
    validate_manifest(manifest, source)
    issues = []
    for name, pattern in (("numeric_tokens", NUMBERS), ("statistical_relations", STATISTICS),
                          ("number_unit_pairs", UNITS), ("citation_markers", CITATIONS)):
        delta = difference(tokens(pattern, source), tokens(pattern, candidate))
        if delta["missing"] or delta["added"]:
            issues.append({"kind": name, **delta, "action": "review_in_context"})
    for term in dict.fromkeys(manifest.get("terms", [])):
        if not term_present(term, candidate):
            issues.append({"kind": "protected_term_missing", "text": term, "action": "review_in_context"})
    for span in manifest.get("protected_spans", []):
        value = span["text"]
        before, after = source.count(value), candidate.count(value)
        if before != after:
            issues.append({"kind": "protected_span_count_changed", "text": value,
                           "span_kind": span.get("kind", "unspecified"),
                           "source_count": before, "candidate_count": after,
                           "action": "review_in_context"})
    digest = lambda value: hashlib.sha256(value.encode("utf-8")).hexdigest()
    return {
        "tool_version": "1.1.0",
        "status": "needs_review" if issues else "no_mechanical_discrepancy",
        "semantic_review": "required",
        "ai_detection": {"status": "not_run", "score": None},
        "source_text_sha256": digest(source),
        "candidate_text_sha256": digest(candidate),
        "issues": issues,
        "coverage": ["Arabic numeric tokens", "common statistical comparisons", "supported number-unit pairs including slash denominators", "common citation markers", "explicit terms with ASCII token boundaries", "explicit exact spans"],
        "limitations": [
            "A clean result is not a fidelity pass or an AI detection result.",
            "Group assignments, causality, negation, claim scope and citation support need semantic review.",
            "Chinese number words, all units and all citation styles are not covered.",
            "Legitimate de-duplication or formatting may require contextual review.",
            "Explicit terms use ASCII token boundaries; exact spans use substring counts. Specialized notation needs contextual review.",
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        inputs = [args.source.resolve(), args.candidate.resolve()]
        if args.manifest:
            inputs.append(args.manifest.resolve())
        if args.output and args.output.resolve() in inputs:
            raise ValueError("output must not overwrite an input file")
        # Preserve CRLF when hashing the decoded input; UTF-8 BOM is ignored.
        source = args.source.read_bytes().decode("utf-8-sig")
        candidate = args.candidate.read_bytes().decode("utf-8-sig")
        manifest = json.loads(args.manifest.read_bytes().decode("utf-8-sig")) if args.manifest else {}
        result = compare(source, candidate, manifest)
        encoded = json.dumps(result, ensure_ascii=False, indent=2)
        if args.output:
            args.output.write_text(encoded + "\n", encoding="utf-8")
        print(encoded)
        return 1 if result["issues"] else 0
    except (OSError, ValueError, UnicodeError) as error:
        print(json.dumps({"status": "input_error", "message": str(error), "semantic_review": "not_run"}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    sys.exit(main())

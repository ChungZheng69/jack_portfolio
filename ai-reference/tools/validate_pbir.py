"""Check the Power BI project without Power BI Desktop.

Three layers of checks:
  1. JSON schema: every PBIR / PBIP file against Microsoft's published schemas
     (github.com/microsoft/json-schemas). Needs a local copy of that repo and the
     `jsonschema` package; skipped with a note if either is missing.
  2. Model references: every field a visual or filter uses must exist in the
     TMDL model, as the right kind (measure vs column).
  3. DAX references: every [Measure] and table[column] inside a measure must
     exist, and TMDL files must be tab-indented.

What it cannot check: whether DAX is semantically valid, or how Desktop renders a
visual. Opening the project in Desktop is the final test (see HOW_TO_OPEN.md).

Usage:
  python ai-reference/tools/validate_pbir.py [--schemas PATH/TO/json-schemas]
Exit code 0 = all checks passed.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
PBI = HERE / "powerbi"
MODEL = PBI / "KitaPayFraudOps.SemanticModel" / "definition"
REPORT = PBI / "KitaPayFraudOps.Report"
MS_PREFIX = "https://developer.microsoft.com/json-schemas/"

errors: list[str] = []


def err(msg: str) -> None:
    errors.append(msg)


# --------------------------------------------------------------------------
# 1. Model inventory from TMDL
# --------------------------------------------------------------------------
NAME = r"('(?:[^']|'')+'|[^\s=']+)"


def unquote(s: str) -> str:
    return s[1:-1].replace("''", "'") if s.startswith("'") else s


def read_model() -> tuple[dict[str, set], dict[str, set], dict[str, str]]:
    columns: dict[str, set] = {}
    measures: dict[str, set] = {}
    dax: dict[str, str] = {}
    for f in sorted((MODEL / "tables").glob("*.tmdl")):
        text = f.read_text(encoding="utf-8")
        for i, line in enumerate(text.splitlines(), 1):
            if line.startswith(" "):
                err(f"{f.name}:{i}: TMDL line starts with spaces (use tabs)")
        m = re.search(rf"^table {NAME}", text, re.M)
        if not m:
            err(f"{f.name}: no table declaration")
            continue
        table = unquote(m.group(1))
        columns[table] = {unquote(c) for c in re.findall(rf"^\tcolumn {NAME}", text, re.M)}
        measures[table] = set()
        # measure body = everything until the next line indented at <= 1 tab
        for mm in re.finditer(rf"^\tmeasure {NAME}\s*=(.*?)(?=^\t?\S|\Z)", text, re.M | re.S):
            name = unquote(mm.group(1))
            measures[table].add(name)
            body = mm.group(2)
            body = "\n".join(l for l in body.splitlines()
                             if not re.match(r"^\t\t(formatString|displayFolder|isHidden|lineageTag|annotation|dataCategory)\b", l))
            dax[f"{table}.{name}"] = body
    return columns, measures, dax


def check_dax(columns, measures, dax) -> int:
    all_measures = {m for ms in measures.values() for m in ms}
    tables = set(columns)
    n = 0
    for key, body in dax.items():
        clean = re.sub(r'"(?:[^"]|"")*"', '""', body)          # drop string literals
        for tq, col in re.findall(r"('(?:[^']|'')+'|\b[A-Za-z_][\w]*)\[([^\]]+)\]", clean):
            t = unquote(tq)
            n += 1
            if t not in tables:
                err(f"DAX {key}: unknown table {t!r}")
            elif col not in columns[t] and col not in measures.get(t, set()):
                err(f"DAX {key}: unknown column {t}[{col}]")
        for col in re.findall(r"(?<![\w'\]])\[([^\]]+)\]", clean):
            n += 1
            if col not in all_measures and col not in {"Value"}:
                err(f"DAX {key}: unknown measure [{col}]")
    return n


# --------------------------------------------------------------------------
# 2. Report field references
# --------------------------------------------------------------------------
def walk_fields(node, out):
    if isinstance(node, dict):
        for kind in ("Measure", "Column"):
            body = node.get(kind)
            if isinstance(body, dict) and "Property" in body and "Expression" in body:
                src = body["Expression"].get("SourceRef", {})
                if "Entity" in src:
                    out.append((kind, src["Entity"], body["Property"]))
        for v in node.values():
            walk_fields(v, out)
    elif isinstance(node, list):
        for v in node:
            walk_fields(v, out)


def check_report(columns, measures) -> tuple[int, int]:
    files = sorted((REPORT / "definition").rglob("*.json"))
    pages_meta = json.loads((REPORT / "definition" / "pages" / "pages.json").read_text(encoding="utf-8"))
    page_names = set(pages_meta["pageOrder"])
    on_disk = {p.parent.name for p in (REPORT / "definition" / "pages").glob("*/page.json")}
    if page_names != on_disk:
        err(f"pages.json pageOrder {sorted(page_names)} != page folders {sorted(on_disk)}")
    n_fields = 0
    for f in files:
        doc = json.loads(f.read_text(encoding="utf-8"))
        refs: list = []
        walk_fields(doc, refs)
        for kind, table, prop in refs:
            n_fields += 1
            if table not in columns:
                err(f"{f.relative_to(REPORT)}: unknown table {table!r}")
            elif kind == "Measure" and prop not in measures[table]:
                err(f"{f.relative_to(REPORT)}: unknown measure {table}[{prop}]")
            elif kind == "Column" and prop not in columns[table]:
                err(f"{f.relative_to(REPORT)}: unknown column {table}[{prop}]")
        if f.name == "visual.json":
            pos = doc["position"]
            if pos["x"] + pos["width"] > 1280 or pos["y"] + pos["height"] > 720:
                err(f"{f.relative_to(REPORT)}: visual falls off the 1280x720 canvas")
            if doc["name"] != f.parent.name:
                err(f"{f.relative_to(REPORT)}: visual name does not match its folder")
            link = doc["visual"].get("visualContainerObjects", {}).get("visualLink")
            if link:
                target = link[0]["properties"].get("navigationSection")
                if target:
                    val = target["expr"]["Literal"]["Value"].strip("'")
                    if val not in page_names:
                        err(f"{f.relative_to(REPORT)}: navigation to unknown page {val}")
        if f.name == "page.json" and doc["name"] != f.parent.name:
            err(f"{f.relative_to(REPORT)}: page name does not match its folder")
    return len(files), n_fields


# --------------------------------------------------------------------------
# 3. JSON schema validation against a local copy of microsoft/json-schemas
# --------------------------------------------------------------------------
def check_schemas(schema_root: Path | None) -> str:
    if schema_root is None or not schema_root.exists():
        return "skipped (pass --schemas PATH to a clone of github.com/microsoft/json-schemas)"
    try:
        from jsonschema import Draft7Validator
        from referencing import Registry, Resource
    except ImportError:
        return "skipped (pip install jsonschema to enable)"

    def retrieve(uri: str):
        if not uri.startswith(MS_PREFIX):
            raise LookupError(uri)
        path = schema_root / uri[len(MS_PREFIX):].split("#")[0]
        return Resource.from_contents(json.loads(path.read_text(encoding="utf-8")))

    registry = Registry(retrieve=retrieve)
    targets = [PBI / "KitaPayFraudOps.pbip",
               PBI / "KitaPayFraudOps.SemanticModel" / "definition.pbism",
               REPORT / "definition.pbir"] + sorted((REPORT / "definition").rglob("*.json"))
    n = 0
    for f in targets:
        doc = json.loads(f.read_text(encoding="utf-8"))
        uri = doc.get("$schema")
        if not uri:
            err(f"{f.relative_to(PBI)}: no $schema")
            continue
        schema = retrieve(uri).contents
        validator = Draft7Validator(schema, registry=registry)
        for e in sorted(validator.iter_errors(doc), key=lambda e: list(e.path)):
            loc = "/".join(str(p) for p in e.path)
            err(f"{f.relative_to(PBI)} [{loc}]: {e.message[:200]}")
        n += 1
    return f"{n} files checked"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--schemas", type=Path, help="local clone of github.com/microsoft/json-schemas (its json-schemas/ folder)")
    args = ap.parse_args()

    columns, measures, dax = read_model()
    n_dax = check_dax(columns, measures, dax)
    n_files, n_fields = check_report(columns, measures)
    schema_note = check_schemas(args.schemas)

    n_cols = sum(len(c) for c in columns.values())
    n_meas = sum(len(m) for m in measures.values())
    print(f"Model:   {len(columns)} tables, {n_cols} columns, {n_meas} measures; {n_dax} DAX references checked")
    print(f"Report:  {n_files} JSON files, {n_fields} field references checked")
    print(f"Schemas: {schema_note}")
    if errors:
        print(f"\n{len(errors)} problem(s):")
        for e in errors:
            print("  -", e)
        return 1
    print("\nAll checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

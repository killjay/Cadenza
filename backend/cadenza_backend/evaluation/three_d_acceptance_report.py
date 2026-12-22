"""Portable, escaped evidence for the offline 3D lifecycle pack."""
import html
import json
from pathlib import Path, PurePosixPath


def local_link(value: str) -> str:
    path = PurePosixPath(value)
    if not value or path.is_absolute() or ".." in path.parts or any(c in value for c in (":", "\\")):
        raise ValueError("Evidence links must be relative files inside the report")
    return html.escape(value, quote=True)


def write_report(output: Path, result: dict) -> None:
    """Write partial results too; an automated pass never supplies a human verdict."""
    (output / "results.json").write_text(json.dumps(result, indent=2, allow_nan=False), encoding="utf-8")
    escape = html.escape
    mode = result.get("mode", "offline")
    mode_description = ("Scripted interpretation; no provider calls or inference charges. These results test implementation behavior, not live AI accuracy."
        if mode == "offline" else "Mocked provider transport; no paid calls. This verifies the live evaluator, not actual model accuracy."
        if mode == "mocked-live" else "Live provider evaluation. Reservations are estimates, not provider billing proof; missing usage stays unknown.")
    sections = []
    for case in result.get("cases", []):
        rows = []
        seed_links = ' · '.join(f'<a href="{local_link(path)}">{escape(label)}</a>' for label,path in case.get('seed_assets',{}).items() if (output/path).is_file())
        for action in case.get("actions", []):
            links = []
            for label, value in action.get("assets", {}).items():
                href = local_link(value)
                exists = (output / value).is_file()
                links.append(f'<a href="{href}">{escape(label)}</a>' if exists else f'{escape(label)}: missing evidence')
                if exists and value.lower().endswith(".png"):
                    links.append(f'<img src="{href}" alt="{escape(label, quote=True)}" style="max-width:100%;height:auto">')
            authored = action.get("input", {})
            prompt = authored.get("request", {}).get("prompt", "")
            description = f'<p>{escape(prompt)}</p>' if prompt else f'<p>{escape(authored.get("kind", "Action"))}</p>'
            attempts = action.get("attempts", [])
            if attempts:
                description += f'<details><summary>Interpretation attempts</summary><pre>{escape(json.dumps(attempts, indent=2))}</pre></details>'
            rows.append(f'<tr><td>{escape(str(action.get("index", "")))}</td>'
                f'<td>{description}<details><summary>Exact recorded action</summary><pre>{escape(json.dumps(authored, indent=2))}</pre></details></td>'
                f'<td>{escape(action.get("status", "interrupted"))}<pre>{escape(action.get("error", ""))}</pre>'
                f'{" · ".join(links)}</td></tr>')
        sections.append(f'<section><h2>{escape(case["id"])} / {escape(case["variant"])}</h2>'
            f'<p>{escape(case.get("status", "interrupted"))} — {escape(case["split"])}; repeat {case["repeat"]}</p>'
            f'<p>{escape(case.get("stage", ""))}</p><pre>{escape(case.get("error", ""))}</pre>'
            f'<p>Accepted seed: {seed_links or "See recorded starting context"}. Unattempted actions: {escape(str(case.get("unattempted", [])))}</p>'
            f'<table><thead><tr><th>Step</th><th>Prompt or action</th><th>Evidence / result</th></tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></section>')
    document = f'''<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>CADenza 3D acceptance</title>
<style>body{{font:16px/1.5 system-ui;margin:2rem auto;max-width:1150px;padding:0 1rem;color:#182434}}
table{{border-collapse:collapse;width:100%;table-layout:fixed}}th,td{{border:1px solid #c8d0da;padding:.6rem;text-align:left;vertical-align:top}}
th:first-child{{width:3rem}}pre{{white-space:pre-wrap;overflow-wrap:anywhere;font:13px/1.4 monospace}}a{{color:#0759a4}}
section{{margin:2rem 0}}@media print{{body{{max-width:none;margin:0}}tr{{break-inside:avoid}}}}</style>
<h1>CADenza: {escape(mode)} 3D acceptance</h1><p>Status: <strong>{escape(result["status"])}</strong>.</p>
<p>Unattempted cases: {escape(', '.join(result.get('unattempted_cases', []))) or 'None recorded'}.</p>
<p>{escape(mode_description)} Static placement does not establish gear engagement or motion.</p>
<details><summary>Accounting and provider attempts</summary><pre>{escape(json.dumps(dict(budget=result.get("budget"),attempts=result.get("attempts",[])),indent=2))}</pre></details>
<p><a href="results.json">Machine-readable results, provenance and timings</a></p>
<h2>Human review — pending</h2><p>Review intended dimensions, before/preview/accepted models, naming, sharing,
selection and explicit Apply/Cancel. Browser rehearsal, live inference and a second environment have separate
gates; absent evidence is not a pass. Print this document to PDF if needed.</p>{"".join(sections)}</html>'''
    (output / "report.html").write_text(document, encoding="utf-8")

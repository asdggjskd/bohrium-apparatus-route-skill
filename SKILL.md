---
name: apparatus-route-source-renderer
description: Use when asked to create or edit an editable experimental apparatus, process-flow, technical-route figure, or source-data chart from provided scientific sources. Reads case.json, preserves source evidence, and writes SVG/PDF/PNG plus result.json.
---

## Workflow
1. Read `/input/case.json`, `/input/task.md`, and every referenced source. Use actual PDFs/artifacts, never labels alone. Inventory `output_contract`; do not invent hidden content.
2. Run `python3 /skills/weekly-skill/run.py --case /input/case.json --out /app/output` once if no graph exists: it saves `probe.json` and an honest blocked skeleton early.
3. Create `/app/work/graph.json` using `schema/graph.schema.json`. Extract only supported parts, explicit interfaces, pipes, steps, and route phases. For a chart task, instead use `charts`: each chart declares `type` (`line`/`scatter`/`bar`), an actual CSV/TSV/JSON `data_file`, `x: {column,label}`, `series: [{column,label}]`, axis labels and evidence. Never invent or inline observations. The synthetic example shows syntax, not case content.
4. Give every scientific object an `evidence_id`. Each evidence item needs `{claim,file,page|line|field|row,quote}`; copy the quote exactly from the extracted source. Put unknowns in `missing_information`.
5. Set each directed pipe's `direction_reviewed: true` only after comparing its endpoints and arrow with the source. Declare dedicated recycle/waste outlets; never add a connection for visual completeness.
6. Put phase goal, methods, outputs, and milestone in `route.phases`; dependencies use declared phase/item ids. Step text goes in `steps`; input step numbers are replaced by continuous generated numbers.
7. Mirror each `output_contract` key in `graph.contract_values` when its meaning is not a standard artifact/evidence/status field. Preserve exact key spelling.
8. For source-preserving edits, set `source_svg` and id-addressed `edits` (`set_text`, `set_attribute`, `move`, `remove`). Do not rebuild unrelated source elements. Set `geometry_reviewed: true` for geometry-affecting edits after inspecting the preview.
9. Run `python3 /skills/weekly-skill/run.py --case /input/case.json --out /app/output --graph /app/work/graph.json` from any directory. No network or package installation is needed.
10. Inspect `figure.png`, `result.json`, `verification_summary.json`, and `export_report.json`. Correct source interpretation in graph.json and rerun if a critical check fails; never overwrite status manually.

## Validation
- `result.json` contains `case_id` and every original `output_contract` key at the root.
- Every pipe starts/ends at an explicitly named absolute interface, is orthogonal, avoids part interiors and unshared pipe crossings/overlaps, and has no dangling arrow.
- Recycle/waste use dedicated declared outlets; unconnected parts are explicitly `standalone`.
- `steps.json`, `steps.md`, and SVG share continuous numbering; route uses goal/method/output/milestone swimlanes.
- Charts use only declared source columns; `data_mapping.json` retains every selected source row, raw/parsed values and file SHA-256, with no dropped or non-finite values.
- Every evidence quote must pass exact source/locator matching. Missing or conflicting evidence remains `missing_information`/`uncertainty`.
- `figure.svg` retains editable `<text>` and layers; `figure.pdf` and a real nonblank `figure.png` must exist for `complete`.
- Check font substitution, PDF embedding when `pdffonts` exists, canvas overflow, and output hashes.

## Failure modes
| Symptom | Action |
|---|---|
| Required case field or graph absent | Keep `blocked`; state the exact field and reason |
| Missing parameter or ambiguous direction | Do not guess; record uncertainty or omit unsupported geometry |
| Font lacks CJK | Use a discovered CJK font or source-faithful English labels; record substitution |
| SVG renderer unavailable | Try the recorded CairoSVG/rsvg/LibreOffice/PyMuPDF chain; keep SVG and `incomplete` |
| Budget nearly exhausted | Preserve the current result and intermediates; improve only verified items |

## Budget
One case per invocation; 900 seconds and 64 model requests. Save partial deliverables before refinement.

---
name: apparatus-route-source-renderer
description: Use when asked to create or edit an editable experimental apparatus, instrument-chain, process-flow, or technical-route figure from provided scientific sources, or to apply localized edits to a supplied SVG. Reads case.json, preserves source evidence, and writes layered SVG/PDF/PNG plus result.json. Not for statistical charts or free illustration without an apparatus/flow claim.
---

## Workflow
1. Read `/input/case.json`, `/input/task.md`, and every referenced source (actual PDFs/figures/tables, never filenames alone). Inventory `output_contract`; do not invent hidden content. Select mode: new apparatus/process (`parts`+`pipes`), technical route (`route.phases`), combined, or localized SVG edit (`source_svg`+`edits`).
2. If no graph exists, run `python3 /skills/weekly-skill/run.py --case /input/case.json --out /app/output` once: it saves `probe.json`, `source_inventory.json`, and an honest blocked skeleton early.
3. Create `/app/work/graph.json` using `schema/graph.schema.json` (details in `references/scientific-model.md`). Extract only source-supported parts, explicit interfaces, pipes, steps, and route phases. The synthetic example shows syntax, not case content.
4. Give every scientific object an `evidence_id`. Each evidence item needs `{claim,file,page|line|field|row,quote}`; copy the quote exactly at that locator. Put unknowns in `missing_information`/`uncertainty`.
5. Use explicit endpoints `part_id.interface_id` (each interface: `id`,`side`,optional `offset`,`direction`,`cardinality`). Set each directed pipe's `direction_reviewed:true` only after comparing endpoints and arrow with the source. Declare dedicated recycle/waste outlets; waste ends at a declared destination; mark disconnected parts `standalone:true`. Never add a connection or infer a junction from crossing pixels for visual completeness.
6. Optional richness when supported: part `symbol` (`pump/valve/vessel/sensor/controller/sample/waste/filter/decision/junction`), `subsystem`; pipe `channel`, `flow`, `condition`, `label` preserving source units. Prefer generic `unit` over an unsupported pictogram. Shared interfaces use `cardinality:many` or an explicit junction.
7. Put phase `goal`, nonempty `methods`/`outputs`, and `milestone` in `route.phases`; dependencies reference declared phase/item ids with sourced conditions. Step text goes in `steps`; input step numbers are replaced by continuous generated numbers shared by SVG/JSON/Markdown.
8. Mirror each `output_contract` key in `graph.contract_values` when its meaning is not a standard artifact/evidence/status field. Preserve exact key spelling.
9. For source-preserving edits, set `source_svg` and id-addressed `edits` (`set_text`, `set_attribute`, `move`, `remove`), each with `reason`+`evidence_id`; optional `expected`/`expected_xml` guards stale sources. `inspect_svg.py SOURCE.svg --out OUT.json` inventories native IDs first. Do not rebuild unrelated elements. Set `geometry_reviewed:true` for geometry edits after inspecting the preview.
10. Run `python3 /skills/weekly-skill/run.py --case /input/case.json --out /app/output --graph /app/work/graph.json` from any directory. No network or package installation is needed. One run produces a complete result when all critical checks pass.
11. Inspect `figure.png`, `result.json`, `verification_summary.json`, and `export_report.json`. Correct source interpretation in graph.json and rerun if a critical check fails; never overwrite status manually.

## Optional visual refinement (only if budget allows)
- You may open `figure.png` and check source consistency, direction, labels, and layout against `references/visual-review.md`; fix real defects in graph.json and rerun.
- If you record a review, set `visual_review.reviewed:true` and copy the current `files["figure.png"]["sha256"]` from `manifest.json` into `visual_review.png_sha256` with observations. A claimed review is then verified strictly. Without `reviewed:true` it stays `not_checked` and does NOT block completion. Never claim a review that did not happen. This step is optional; a single run is a valid delivery.

## Validation
- `result.json` contains `case_id` and every original `output_contract` key at the root; `case_status` is truthful.
- Every pipe starts/ends at an explicitly named absolute interface, is orthogonal, avoids part interiors and unshared pipe crossings/overlaps, and has no dangling arrow or short corner segment. Failed routes keep `points=[]`.
- Recycle/waste use dedicated declared outlets; unconnected parts are explicitly `standalone`.
- `steps.json`, `steps.md`, and SVG share continuous numbering; route uses goal/method/output/milestone swimlanes; inapplicable panels are omitted.
- Every evidence quote must pass exact source/locator matching. Missing or conflicting evidence remains `missing_information`/`uncertainty`.
- `figure.svg` retains editable `<text>`, layers, unique IDs, and native symbols; real nonblank `figure.pdf`/`figure.png` must exist for `complete`.
- Check font substitution/CJK coverage, PDF embedding when `pdffonts` exists, canvas overflow, and output hashes.

## Failure modes
| Symptom | Action |
|---|---|
| Required case field or graph absent | Keep `blocked`; state the exact field and reason |
| Missing parameter or ambiguous direction | Do not guess; record uncertainty or omit unsupported geometry |
| Font lacks CJK | Use a discovered CJK font or source-faithful English labels; record substitution |
| SVG renderer unavailable | Try the recorded CairoSVG/rsvg/LibreOffice/PyMuPDF chain; keep SVG and `incomplete` |
| Budget nearly exhausted | Preserve the current single-run result and intermediates; skip optional refinement |

## Budget
One case per invocation; 900 seconds and 64 model requests. Save the graph and a complete single-run result before any optional refinement.

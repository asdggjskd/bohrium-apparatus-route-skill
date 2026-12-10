# Scientific model and review rules

This reference contains no official-case facts. It defines how to translate actual material into the
`graph.json` intermediate representation without confusing physical, informational, and temporal claims.

## Source inventory and evidence

Read the source itself, not only captions, filenames, OCR summaries, or a neighboring paragraph. For each
object record the exact source wording, the locator, and the claim that the visual element carries. A
single evidence record may support several objects only when its text supports each of them; otherwise
create a more specific record. Keep a source hash from `source_inventory.json`/`evidence_report.json` and
do not modify `/input`.

Distinguish three states in notes and result fields:

- **Supported:** directly asserted by the cited material and drawn without qualification.
- **Unresolved:** absent, ambiguous, or conflicting; recorded in `missing_information`/`uncertainty`.
- **Not applicable:** deliberately outside the work order; do not draw an empty placeholder panel.

A visual convention such as a dashed line can disclose uncertainty, but it cannot turn an inferred
connection into a supported one. Do not add a manufacturer symbol, exact port, or operating value that
the source does not establish. A generic `unit` with the source's own name is preferable.

## Physical apparatus versus workflow

Physical entities include vessels, pumps, valves, sensors, instruments, samples, waste destinations,
explicit junctions, control/acquisition units, and environment modules. Workflow objects include
operations, decisions, branches, milestones, and phase outputs. Keep their IDs distinct even when one
operation uses one apparatus part; link them with `steps[].part_ids` and `steps[].pipe_ids`.

A physical connection and a directed flow are related but not interchangeable. `from`/`to` identify the
named interfaces; `arrow` states the direction of the depicted medium or information. A pipe can be
structurally present with `arrow:none` when the source does not support a direction. A bidirectional
arrow requires explicit evidence. A temporal sequence belongs in steps or route dependencies, not in a
physical pipe merely because two operations are consecutive.

## Ports, splits, and special outlets

Use the smallest interface set supported by the source. `side` and `offset` are layout declarations in
absolute SVG coordinates after rendering; they do not prove a physical fitting exists. Optional
`direction` is a semantic constraint: a source endpoint cannot use an explicitly `in` port and a target
cannot use an explicitly `out` port. `unknown` is allowed only with the uncertainty recorded elsewhere.

Use an explicit junction/splitter/combiner with separate interfaces when the material describes a branch
or merge. Multiple pipes at one interface require `cardinality:many`; recycle/waste source outlets remain
exclusive even then. Do not infer a junction from crossing pixels, a nearby vessel, or a T-shaped raster
artifact. Route recycle on a visibly separate return path and waste to a declared destination.

## Media, channels, values, and conditions

`role` conveys process function; `channel` conveys transport or information type. Keep both when the
source supports both. Typical channels are bulk/liquid, gas, pressure, signal, data, power, beam,
mechanical, and temporal. Use a label to name the actual medium and preserve reported flow, temperature,
pressure, voltage, wavelength, and other conditions with units. Do not place a pressure-reading line in
the bulk-material role merely because it touches a pipe.

Route dependencies must resolve to declared phase, method, or output IDs. Put branch conditions and
failure criteria in visible labels only when sourced. Generated continuous step numbers are layout
metadata, not quotations from the protocol. Do not silently convert a failure/recovery path into an
ordinary next step.

## Contract and reproducibility

Read all original `output_contract` keys before choosing filenames. Standard artifacts are emitted only
when current and validated; custom scientific fields come from `contract_values`. The normalized
`graph.json`, `element_map.json`, `edit_report.json`, and `visual_review.json` are part of the audit trail.
A hash proves byte identity, not scientific correctness. Source comparison, direction review, and actual
preview inspection remain Agent responsibilities.

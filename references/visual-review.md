# Native symbols and visual review

All symbols are native SVG primitives with stable IDs and the owning part's evidence. They communicate
an already declared object type; they do not add manufacturer, scale, or geometric fidelity. Use `unit`
when no supported pictogram fits. If automatic kind mapping is too specific, set `symbol` explicitly.

| Symbol | Intended declared kind | Visual cue |
|---|---|---|
| `pump` | pump, compressor, blower | circular driver and impeller |
| `valve` | valve | opposed triangles, stem and handle |
| `vessel` | tank, reservoir, collector, column, reactor | rounded vessel and internal level |
| `sensor` | sensor, detector, meter, transmitter | gauge, needle and stem |
| `controller` | computer, controller, acquisition unit | screen, trace and stand |
| `sample` | source sample or feed container | flask and fill line |
| `waste` | waste, drain, effluent destination | collection container and inlet |
| `filter` | filter, membrane, separator | housing and dashed membranes |
| `decision` | source-supported decision/branch | diamond and question mark |
| `junction` | explicit junction/splitter/combiner | connected hub |

The renderer moves a pictogram away from declared bottom ports when necessary, but the Agent must still
inspect the actual result. Do not interpret a generic collection outlet as waste unless the source says so.

## What to inspect in `figure.png`

1. **Source consistency:** compare names, counts, kinds, parameters, and units with the cited passages.
   Confirm that unsupported details were omitted and that each uncertainty remains visible in the result.
2. **Direction and topology:** trace every medium from source to destination and back. Check endpoint
   ownership, arrow direction, recycle return, waste destination, signal/data direction, and branches.
   A crossing without a shared declared interface is not a junction.
3. **Labels:** check actual font rendering, CJK coverage, small interface labels, units, line labels,
   step numbering, milestone text, and any clipping or overlap. Inspect at the expected final display
   size rather than only an enlarged screenshot.
4. **Layout:** check part separation, port visibility, long detours, empty panels, phase order, route
   dependencies, legend membership, and whether color plus dash/shape survives grayscale reading.
5. **Exports:** confirm the PNG belongs to the current SVG and the PDF opens as a real document. A
   successful converter exit alone does not establish visual fidelity.

If a defect is found, correct the source model or geometry and rerun. Then open the new PNG and replace
the review hash. Do not describe an old preview as the current figure. Record any remaining defect with
its impact and whether it blocks completion; never hide it to obtain `complete`.

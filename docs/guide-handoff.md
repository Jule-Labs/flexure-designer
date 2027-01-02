# Hand off a verified Studio guide

Start with the [6061-T6 example](../examples/guide-6061-laser.flexure.json). From the repository root, choose a new directory and run both commands.

```sh
uv run python -m flexure_designer_gen3.builder.guide_handoff export examples/guide-6061-laser.flexure.json guide-review
uv run python -m flexure_designer_gen3.builder.guide_handoff check examples/guide-6061-laser.flexure.json guide-review
```

**Export** runs full Studio verification against the selected guide and its saved limits. It reads the resulting nominal DXF back and compares every cutout and the outline with the verified plate before writing the files. A failed or incomplete verification produces no handoff.

If Studio reports a mounting hole in discarded material, move that hole
onto the retained frame and verify again. A hole can clear every slot yet
lie inside a loose cutout between the inner blades of a compound guide.
Studio checks that the full rim remains on the plate after removing cutouts.

The reader rejects a nonzero DXF insertion base (`$INSBASE`) on any axis. CAD programs that use this point when inserting a drawing can shift the plate even when its model-space outline matches. The exporter writes (0, 0, 0). The reader treats an omitted base as the origin.

Keep `guide.dxf` and `manifest.json` together. The manifest includes the normalized selection, material, process, stock thickness, mounting holes, coordinate frame and verification scope. Its revision identifies the selection, including the requirements. A separate SHA-256 checksum identifies the exact DXF file. These identifiers help detect mix-ups. They do not authenticate the sender.

**Check** takes the original Studio project as an independent reference. It checks the metadata and file checksum, repeats verification and compares the imported polygon with the freshly verified plate. It rejects missing units, a different revision or a changed drawing. Keep the original pair unchanged and edit a copy in CAD.

Both commands also compare the mounting holes directly with the design. Each specified hole (or each default corner hole when the list is empty) must match a distinct DXF opening at the expected center and diameter. The reader compares the complete nominal polygon, with 32 straight segments per quadrant, so opening order and winding do not matter. If the plate and drawing share a misplaced hole, the check reports the expected center and diameter in millimetres. This comparison checks digital geometry only. It sets no machining tolerance.

Each field must occur only once within its JSON object, including nested
objects in the Studio project and manifest. Readers can disagree about which
value to use when a field repeats. If a check reports a duplicate, confirm
the intended values in Studio, save a fresh project and export a new pair.
The project version must be the number `1`. A JSON boolean is invalid.

## Import the example

1. Import the model space of `guide.dxf` as a 1:1 sketch in millimetres. Keep the lower-left origin, with X right and Y up.
2. On the `CUT` layer, check for a 150 × 90 mm outer loop, three internal cutouts and four 3.2 mm diameter mounting holes. Hole centers in mm are (4, 4), (146, 4), (146, 86) and (4, 86).
3. Select the plate region with all seven openings excluded. Extrude it 3 mm along +Z using the manifest thickness. Compare the cut profiles and hole centers before applying any CAD simplification.
4. The example specifies laser cutting. The DXF contains nominal finished geometry. Apply kerf compensation once in downstream CAM.

Both export and check reject a DXF if the `CUT` layer is off or frozen, or if an individual cut contour is marked invisible. A locked layer can still be visible. Check that your CAD import also shows every opening, since the reader cannot see the receiving application's display settings.

The nominal DXF closes each contour with the polyline’s closed flag. Repeating the first vertex at the end adds a zero-length closing segment. The reader rejects this and any consecutive identical vertices, even when the plate area and outline are unchanged. This check compares coordinates exactly and sets no minimum segment length.

The reader accepts one planar guide with straight, closed DXF lightweight polylines, exterior first. Circles and curved slots are represented by polygonal contours. It does not import arbitrary CAD edits, arcs, blocks, assemblies or toolpaths. The numerical checks cover the saved positive stroke and model assumptions. Reverse travel, physical performance, fatigue life and machine setup remain outside that scope.

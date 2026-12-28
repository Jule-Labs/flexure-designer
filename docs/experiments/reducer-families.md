# Which S6 candidates belong to the same family?

Run the two controls for the [Evolve experiment](https://github.com/Jule-Labs/flexure-designer/issues/88)
from the repository root.

```sh
uv run python -m flexure_designer_gen3.builder.reducer_families
```

The JSON output has two groups. Both designs have two levers, six
fixed-guided blades and two rigid islands. The platform drive connects
the second coupler to the output platform. The intermediate drive
connects it to the floating bar instead. That change separates the groups
even though the inventory is identical.

Append paths to Builder composition JSON files to compare candidates with
both controls and one another. Each file should contain the object written
by `composition_to_json`. Extract the composition first if you saved an
entire Freeform project. The command always includes the controls. Group
order follows first appearance. In Python, call `same_family(a, b)` on two
compositions directly.

## Grouping rule

1. Use Builder's connectivity graph with its 0.05 mm contact tolerance.
   Keep one node per module and anchor, labelled by module type or anchor role.
2. Preserve the port on a lever. Grounding its output and using the pivot
   to drive a coupler changes the family. For other modules, including
   blade ends, ignore port names. Collapse repeated links and ignore
   contacts inside a module.
3. Require a one-to-one match preserving labels and every link. Renaming
   instances, reordering them and changing dimensions all preserve the
   family if connectivity stays the same.

For example, widening the four guide blades from 0.35 to 0.38 mm preserves
the platform-drive family. Widening the platform without moving its readout
can break contact and change the group. The CLI keeps all candidates in the groups
and lists Builder connectivity issues by name in `connectivity_issues`.
For example, shifting the second coupler by 0.06 mm in x leaves it
unreachable from the input. A detached mount and an unattached end of a fixed-guided blade also appear
here even if the rest of the design remains connected. For example, shortening
`in_in_cB` to 13.94 mm leaves its `guided_end` 0.06 mm from the platform. The
CLI reports that loose end. An explicit connection across a gap still contributes a graph edge, but
the CLI records the gap against that candidate and continues the batch.
The Python helper `same_family` raises on explicit connection warnings
because it has no separate diagnostics output. Exclude broken layouts
from success counts. Grouping alone says nothing about validity,
motion direction, payload performance or manufacturing yield.

This comparison is intended for small reducer candidates. Exact matching
can be slow for large graphs with many interchangeable modules.

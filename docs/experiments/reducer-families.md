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
2. Count each pair of touching owners once. Ignore contacts within an owner,
   port names and repeated links between the same two owners.
3. Require a one-to-one match preserving labels and every link. Renaming
   instances, reordering them and changing dimensions all preserve the
   family if connectivity stays the same.

For example, widening the four guide blades from 0.35 to 0.38 mm preserves
the platform-drive family. Widening the platform without moving its readout
can break contact and change the group. Check disconnected candidates before
counting successful families. Grouping alone says nothing about validity,
motion direction, payload performance or manufacturing yield.

This comparison is intended for small reducer candidates. Exact matching
can be slow for large graphs with many interchangeable modules.

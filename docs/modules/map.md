# Map

Maps columns between a **feature table** and the event-level files it was
built from — in either direction. A per-class value can be copied back onto
every event (gating, plots and export then see it), or an event-level channel
can be copied into a feature table.

![Map](../assets/screenshots/map.png)

## Settings

| Setting | Description |
|---|---|
| From Files | The files whose channels are mapped across. |
| To Files | The files that receive the mapped channels. |
| Key in From Files | The column that identifies a class in the From files. |
| Key in To Files | The column that matches that key in the To files. |
| Match | How keys are matched (exact value, renamed pairs, …). |
| Channels to map | The From channels that should be copied to the To files. |

## Matching files

**Match** pairs each From file with a To file by their visible names. A name
pairs with another when one is the other plus a suffix at a separator — so
`cells` pairs with `cells_Mask` — **in either direction**. That means the same
rule works when the feature table is the From side (mapping values back to
events) and when it is the To side (mapping an event file's channels into a
feature table). The closest name wins, and a genuinely different sample
(`cells2`) is not paired with `cells`.

Every pairing can be changed in the Match table, which also shows how many
key values the two files share.

## Output

New columns on each **To** file: every event receives the value of its class.
The output is registered as a generated data file for downstream modules.

## Notes

- Typical use: aggregate a marker per cluster with [Aggregation](aggregation.md),
  then map the cluster mean back to every cell for plotting or gating.
- Unmatched keys leave the new column empty; the module warns when this
  happens.

## Related

[Aggregation](aggregation.md) · [Gate2Col](gate2col.md) · [Figure](figure.md)

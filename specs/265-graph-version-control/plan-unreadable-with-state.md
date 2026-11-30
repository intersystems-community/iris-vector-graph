# Plan: a node that is unreadable and also holds state (spec 265, edge case)

The spec's edge case: "A node marked unreadable, then a property set on it: the property set is recorded; the node's
unreadable state covers what is not otherwise known and ends when a changeset resolves it. The plan states the exact
rule; the spec requires only that a state with both is representable and hashes deterministically." This is the rule.

## The state

A node is `(unreadable, labels, props)`. `unreadable` is the whole-node flag. `labels` is a set, or the label set
could not be read (spec story 2). A property value is a string or unreadable. Before this rule `unreadable` excluded
the other two: the flag meant "nothing is known". Now the flag means "not everything is known": what is known is kept.

## The rules

1. **Marking the whole node unreadable** discards what was known (as before: the server removes the rows, the replay
   empties the node) and sets the flag. Marking a node that is already unreadable changes nothing and records nothing
   (FR-037).
2. **A property set, a label add, or a relationship created with the node as an endpoint**, on an unreadable node, is
   recorded and kept. The flag stays. The server makes the node's row when the write needs one (the tables cannot hold
   a property, a label or a relationship without it); no `create_node` record is written for that row. Removing a label
   or a property the node holds is allowed the same way. Marking the node's labels or one of its properties unreadable
   while the whole node is unreadable is still refused (`node_unreadable`): the flag already covers them.
3. **Resolving the node** ends the flag and keeps what is known. `upsert_node` (a `create_node` record flagged
   `prior_unreadable`) clears the flag and leaves the labels and properties recorded while it was unreadable; the
   labels and properties the upsert names are applied after it, so a value it sets overwrites a recorded one, and one
   it does not name stays. `delete_node` (flagged `prior_unreadable`) makes the node absent.
4. **The replay and the server apply these rules to every record, including one the server would refuse**, so a
   replay of a ledger is the same function of its records everywhere (`GraphState.apply`, `Graph.KG.LedgerState`).
5. **The state root.** A node that is unreadable and holds no labels and no properties hashes to the `unreadable` leaf,
   exactly as before. A node that is unreadable and holds a label or a property is the interior node of a readable
   node with a third child, `"u"`, whose value is the `unreadable` leaf: `interior({"l": labels, "p": props, "u":
unreadable})`. A readable node has no `"u"`. The two shapes cannot collide: one is a leaf, the other an interior
   node, and `"u"` is a name no readable node has. Every root of a state without the combination is unchanged.
6. **Reads.** The live tables hold the node row and the known labels and properties (a plain read shows them: it
   shows an unreadable item as absent and a known one as it is, Open question 2). `ledger.unreadable_items()`, an as-of
   read's dependency check, `reconstruct` and the diff still report the node as unreadable, so a read whose answer
   depends on the node still fails naming it. An as-of read that asked for the marker gets the marker for the node and
   its known properties are not served (the scratch tables hold no property rows for an unreadable node). The export
   carries them: the node's line has `"unreadable":true` and its known `labels` and `props` (a line with nothing known
   is unchanged), so a root can be computed from the file.
7. **`verify()`.** For a node the ledger holds as unreadable with known state, the tables must hold that state: the
   known labels and properties are compared as for any node (a missing or different one is a difference). For one
   with nothing known: no row is equal (as before), a bare row is a difference (as before) unless it is the endpoint of
   a live relationship, which the tables need a row for. A bare endpoint row of an unreadable node is removed with the
   last relationship that needs it.

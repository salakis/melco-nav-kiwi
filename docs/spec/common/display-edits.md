# Display chain edits

See the [link-chain layout](../mmm-plus-hdd/parcels.md#link-chain) and
[route cost records](routing.md#cost-records-and-link-ids) for the
records on each side of a display-to-route reference.

## Link IDs

The attribute word sits at +12 in the narrow runtime header and +14
in the wide header. Bit 11 signals a following four-byte first link
number and a two-byte difference to the last link number. A zero
difference names a single number. Middle nodes can carry individual
differences in their node-additional records (JIS D 0810:2004
§11.2.7 and §11.2.10).

The authored display parcel writer emits one chain per input road.
The runtime chain encoder can write a single ID with a zero
difference. Stock chains may span several IDs. Road export reports
the base ID and difference of the containing chain when present.

## Moving a chain

`code` The connector does not re-derive. Its
`route_connector.append_connector_chain` encodes one chain, inserts it at the
end of a display class block and moves every chain behind it, so each moved
chain's road-frame-relative pointers are rewritten where they lie by
`route_connector._rebase_chain`.

`code` The rule it applies is the order of the node's own change-flags word:
bits 15–11 select the optional words that precede the regulation pointer, and
bit 10 says that pointer is present at all. The connector implements that
order; it does not infer it from the payload it is moving.

`code` A short word (SW) counts two bytes, every base below is the road frame
start, and the shift is the inserted chain's byte length halved.

| Field | Base | Unit | Operation | Refusal |
| --- | --- | --- | --- | --- |
| Chain size, bits 27–16 of the leading word | The chain start | SW | Read to bound the chain; a move changes no size, so it is not written | `RecordFormatError` when the blocks it declares run past the chain's span |
| Header size, bits 7–0 of the leading word | The chain start | SW | Read to find the shape block; not written | None |
| Shape, node-additional, elevation and regulation size words | The chain start | SW | Read to bound each block; not written | `RecordFormatError` when the blocks run past the span |
| Node-connection record at +6 | The road frame | SW | Read, then written back at the new address as value + shift | `UnsupportedRecord` when the word leaves the node-additional block or does not point back at its own shape record |
| Node-additional first word | The road frame | SW | The same value + shift, checked from the shape side | The same two checks, read from the other end |
| Regulation pointer, one word plus the words bits 15–11 select | The road frame | SW | Read, then written back as value + shift | `RecordFormatError` when it lands past the block; `UnsupportedRecord` when it names a word outside the regulation block |
| Any rebased value | The road frame | SW | Compared with 65,535 before the write | `UnsupportedRecord` when value + shift would exceed 16 bits |
| Frame-record displacement at or after the road frame | The parcel frame | SW | Grown by half the block-rounded insert, not by the chain's own length | None in this function |

`code` The chain moves by the insert's own length, so the pointer shift is that
length halved; the frame records behind the road frame move by whole 32-byte
blocks instead, which is why the padding sits outside the road frame.

`code` The two attachment words are written at the addresses they hold before
the insert, because the destination node record lies behind it and moves.

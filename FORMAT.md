# HCCLog archive format 3

Written by HCCLog 3.0. All integers are little-endian. Archives written by HCCLog 2.0.x (format 2) are
described at the end; HCCLog 3.0 reads both.

## File

A file is one or more **members**, one after the other. Each member restores a run of whole lines; the
restored log is the concatenation of what the members restore, so `cat a.hcc b.hcc > ab.hcc` is a valid archive.

    member  = "HCCv3"  length:uint64  body[length]
    body    = a Zstandard frame, or an xz stream (recognised by its first bytes FD 37 7A 58 5A 00)

Decompressing `body` gives the **payload**.

## Payload

The payload is one value of type *map*. Five value types, each starting with a one-byte tag:

| tag | layout                          | meaning                         |
|-----|---------------------------------|---------------------------------|
| 01  | int64                           | integer                         |
| 02  | uint64 n, then n bytes          | byte string                     |
| 03  | uint64 n, then n bytes of UTF-8 | text (used for names only)      |
| 04  | uint32 n, then n values         | tuple                           |
| 05  | uint32 n, then n (key, value)   | map (keys are text)             |

Two conventions are built from these:

* **array** = tuple (type code, bytes): type code `b` = int8, `i` = int32, `q` = int64, packed back to back.
* **string list** = byte string + integer: the items joined by LF (0A), and how many there are
  (the count is what tells an empty list from a list holding one empty string).

## Fields of the payload

| field | value |
|---|---|
| `v` | 3 |
| `tool`, `enc` | text: version of the writer and its encoder settings (informational) |
| `n_lines` | number of lines in this member |
| `n_bytes`, `crc32` | length and CRC-32 (zlib) of the original bytes of this member; the reader must reproduce both |
| `fallback` | tuple (array `q` of line numbers, array `q` of lengths, byte string): the lines kept verbatim, including their line endings, concatenated |
| `schema` | array `b`, one entry per parsed line: 3, 2 or 0 (below) |
| `eol` | array `b`, one entry per parsed line: 0 = LF, 1 = CR LF, 2 = no line ending (last line of the file) |
| `host`, `ident`, `user`, `status`, `size` | columns with one value per parsed line |
| `ts` (and `tz`) | timestamps, one per parsed line |
| `req0` | one value per schema-0 line: the whole request |
| `method`, `url`, `proto`, `ref`, `ua` | one value per schema-2 or schema-3 line |
| `extra` | one value per schema-3 line |

A line is *parsed* when it has one of these three shapes (and its timestamp is canonical, see below); every
other line is kept verbatim in `fallback`:

    schema 0   host ident user [timestamp] "request" status size
    schema 2   host ident user [timestamp] "method url proto" status size "ref" "ua"
    schema 3   host ident user [timestamp] "method url proto" status size "ref" "ua" "extra"

To restore, go through line numbers 0 .. n_lines-1: a number listed in `fallback` emits the stored bytes;
any other number takes the next entry of every per-line column (and the next entry of the per-schema columns
of its schema), fills the shape above and appends the line ending given by `eol`.

## Column encodings

A column is a tuple whose first item names the encoding.

| encoding | layout after the name | decoding |
|---|---|---|
| `text` | string list | the values, one per line |
| `dict` | array `i` of indices, string list | value = list[index] |
| `smart` | array `i` of indices, string list D, string list R | index >= 0: D[index]; index -1: the next unused item of R (values that occur once are stored once, in order) |
| `bytes` (status) | byte string, string list | value = list[byte] |
| `rle` (status) | array `q` values, array `q` run lengths, string list | expand the runs, then as `dict` |
| `mtf` (host) | byte string of ranks, array `i` E, string list | keep a list L of recently seen dictionary indices, most recent first. Rank 255: take the next index from E, put it at the front of L and drop the last item if L now has more than 255. Rank r < 255: take L[r] and move it to the front. Value = list[index] |
| `delta8` (ts) | byte string, array `q` E | running sum starting at 0; byte 255 means "add the next item of E", any other byte is added as is. The sum is seconds since 1970-01-01 00:00:00 UTC |
| `delta64` (ts) | array `q` | running sum of the items |
| `pred` (size) | byte string of flags, string list | for each line, key = (request, status) on schema 0 and (method, url, status) otherwise. Flag 1: the value last seen with this key. Flag 0: the next item of the list, which also becomes the value last seen with this key |
| `pred` (ua, ref) | byte string of flags, one more column (`text`/`dict`/`smart`) | the same with key = host; the inner column supplies the values for flag 0 |
| `int` (size) | array `q` numbers, byte string of flags, array `q` positions, string list | flag 1: `-`; a position listed: the corresponding item of the list; otherwise the number in decimal |

With the default settings the writer uses `mtf` for the host, `delta8` for timestamps, `pred` for sizes,
`pred` (with a `smart` inner column) for `ua` and `ref`, `bytes` for the status (`dict` if there are more than
256 different values), `smart` for `url`, `req0`, `extra` and `dict` for `ident`, `user`, `method`, `proto`,
`tz`. The other encodings are selectable for ablation studies (`--enc`).

## Timestamps

A timestamp is stored as seconds since the epoch in UTC plus the zone text (`tz` column, e.g. `+0330`).
It is rendered as `DD/Mon/YYYY:HH:MM:SS ±HHMM`, where the date and time are the UTC time plus the zone offset,
`Mon` is one of Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec, and the zone text is copied as stored.
The writer parses a line only if this rendering reproduces the original bytes exactly; otherwise the line is
kept verbatim. With the `text` encoding (`--enc ts=text`) the timestamps are stored as they were and there is
no `tz` column.

## Format 2 (HCCLog 2.0.x)

    file = "HCCv2"  body          body = one Zstandard frame holding a Python pickle (protocol 5)

The pickle holds only built-in types; HCCLog 3.0 loads it with an unpickler that refuses every class.
Fields: `host`, `ident`, `user`, `tz`, `method`, `proto` as (array `i`, joined items); `url`, `req0`, `ref`,
`ua`, `extra` as (array `i`, joined items, joined once-only items); `deltas` (array `q`, running sum);
`status_rle`, `status_dict`; `sizes` (array `q`), `size_miss_rle`, `size_anom` (line number -> original text);
`schema`, `eol`, `fallback`, `n_lines` as above. Format 2 stores no item counts: where an index refers to an
empty joined string, the list is one empty string (HCCLog 2.0.1 read it as an empty list and failed).

# HCCLog archive format 3

Written by HCCLog 3.0 and 3.1. All integers are little-endian. Archives written by HCCLog 2.0.x (format 2)
are described at the end; HCCLog 3.x reads both.

HCCLog 3.1 added two things, each chosen member by member:

* the timestamp encoding `sdelta8`, used when it needs fewer escapes than `delta8` (in practice: when the
  lines of the member are not in time order);
* the `runs` layout of the verbatim lines, used when more than 1% of the lines of the member are verbatim.

HCCLog 3.0 reads every 3.1 archive that contains neither and refuses the others with an error
(`damaged or unsupported archive`); it never restores them wrongly.

HCCLog 3.1 also numbers the members of a log that it cuts into pieces (`piece` and `pieces` below). HCCLog 3.0 ignores
the two fields.

## File

A file is one or more **members**, one after the other. Each member restores a run of whole lines; the
restored log is the concatenation of what the members restore, so `cat a.hcc b.hcc > ab.hcc` is a valid archive.

    member  = "HCCv3"  length:uint64  body[length]
    body    = a Zstandard frame, or an xz stream (recognised by its first bytes FD 37 7A 58 5A 00)

Decompressing `body` gives the **payload**.

If a log was cut into pieces, its members carry the number of the piece, k, and the number of pieces, n. A member with
k < n must be followed by the member k + 1 of n; at the beginning of the file, and after a member with k = n or without
numbers, only a member with k = 1 or without numbers may follow. A reader must refuse any other sequence, because a
piece is missing or out of place. The numbers do not tell which archive a member comes from. The archives of HCCLog 3.0
have no numbers: one that has lost whole members is still valid.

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
| `piece`, `pieces` | only if the log was cut into pieces: the number of this member, from 1, and the number of members |
| `fallback` | the lines kept verbatim, in one of the two layouts described below |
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

A writer may store any line verbatim. HCCLog does this also for lines of 256 KiB and more that hold at least 65,536
backslashes, because its parser would need several hundred bytes of memory for each of them.

## Verbatim lines

The verbatim lines of a member, each with its line ending, are concatenated in line order into one byte
string T. `fallback` is a tuple in one of two layouts, told apart by the type of the first item:

| layout | items | meaning |
|---|---|---|
| per line | array `q` N, array `q` L, T | line number N[k] is the next L[k] bytes of T |
| `runs` | the text `runs`, array `q` S, array `q` C, T | the verbatim lines are the line numbers S[k] .. S[k]+C[k]-1 for every k; cut T after every LF to get them in order (if T does not end with LF, what follows its last LF is the last verbatim line: the unterminated last line of the file) |

A reader must refuse a `runs` tuple in which S and C differ in length, a count is below 1, or the counts do
not add up to the number of lines in T. The writer uses the per-line layout while at most 1% of the lines of
the member are verbatim, which is the case for every log in a supported format with occasional damaged lines,
and `runs` beyond that. The per-line layout costs sixteen bytes per verbatim line before the final compression
and the `runs` layout sixteen bytes per run. The payload of a file in which no line is parsed is therefore its
text plus a fixed part of less than 2 kB (the field names and the empty columns), and its archive is about as
large as what the back-end makes of the file alone.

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
| `sdelta8` (ts) | byte string, array `q` E | as `delta8`, but a byte b other than 255 stands for a signed difference: b/2 if b is even, -(b+1)/2 if b is odd (so 0, 1, 2, 3, 4, ... 253, 254 mean 0, -1, 1, -2, 2, ... -127, 127) |
| `delta64` (ts) | array `q` | running sum of the items |
| `pred` (size) | byte string of flags, string list | for each line, key = (request, status) on schema 0 and (method, url, status) otherwise. Flag 1: the value last seen with this key. Flag 0: the next item of the list, which also becomes the value last seen with this key |
| `pred` (ua, ref) | byte string of flags, one more column (`text`/`dict`/`smart`) | the same with key = host; the inner column supplies the values for flag 0 |
| `int` (size) | array `q` numbers, byte string of flags, array `q` positions, string list | flag 1: `-`; a position listed: the corresponding item of the list; otherwise the number in decimal |

With the default settings the writer uses `mtf` for the host, `delta8` or `sdelta8` for timestamps
(`sdelta8` if it needs fewer escapes, that is, fewer bytes equal to 255, than `delta8` for this member;
otherwise `delta8`, which is therefore what every member whose lines are in time order gets), `pred` for sizes,
`pred` (with a `smart` inner column) for `ua` and `ref`, `bytes` for the status (`dict` if there are more than
256 different values), `smart` for `url`, `req0`, `extra` and `dict` for `ident`, `user`, `method`, `proto`,
`tz`. The other encodings are selectable for ablation studies (`--enc`).

## Timestamps

A timestamp is stored as seconds since the epoch in UTC plus the zone text (`tz` column, e.g. `+0330`).
It is rendered as `DD/Mon/YYYY:HH:MM:SS ±HHMM`, where the date and time are the UTC time plus the zone offset,
`Mon` is one of Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec, and the zone text is copied as stored.
The writer parses a line only if this rendering reproduces the original bytes exactly; otherwise the line is
kept verbatim. Archives of HCCLog 3.0 can also hold a zone in which a blank or a sign takes the place of a digit, such
as `+ 3-5`; HH and MM are then each read as a signed integer. With the `text` encoding (`--enc ts=text`) the timestamps
are stored as they were and there is no `tz` column.

## Format 2 (HCCLog 2.0.x)

    file = "HCCv2"  body          body = one Zstandard frame holding a Python pickle (protocol 5)

The body runs to the end of the file, so archives of this format cannot be joined.
The pickle holds only built-in types; HCCLog 3.x loads it with an unpickler that refuses every class.
Fields: `v` = 2; `host`, `ident`, `user`, `tz`, `method`, `proto` as (array `i`, joined items); `url`, `req0`,
`ref`, `ua`, `extra` as (array `i`, joined items, joined once-only items); `deltas` (array `q`, running sum);
`status_rle` (array `q` values, array `q` run lengths) and `status_dict`; `sizes` (array `q`), `size_miss_rle`
(runs as in `status_rle`; 1 = the size was `-`) and `size_anom` (parsed line number -> original text); `schema`,
`eol`, `n_lines` as above; `fallback` in the per-line layout, with the lengths as array `i`. Format 2 stores no
item counts: where an index refers to an empty joined string, the list is one empty string (HCCLog 2.0.1 read it
as an empty list and failed).

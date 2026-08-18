# Changelog

## v2.0.1 — 2026-08-18
- Security: archives are now loaded through a restricted unpickler that rejects any
  non-primitive object; opening an untrusted or tampered archive can no longer
  execute code (fails with `forbidden object in archive: ...`).
- Added automated tests (`tests/test_roundtrip.py`).

## v2.0.0 — 2026-08-17
- Initial public release: three-schema anchored byte-level parser (Combined+extra,
  Combined, Common Log Format), per-line EOL preservation, timezone-independent UTC
  delta-epoch encoding, smart dictionaries with raw overflow, verbatim fallback
  buffer, Zstandard level-10 container. Bit-exact restoration verified by SHA-256 on
  four public datasets.

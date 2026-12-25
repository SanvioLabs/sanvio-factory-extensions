# Plan: search that ignores case, and says when nothing matched

- `find(notes, word)` in `notes.py` matches whatever the case: "Milk" finds "buy milk".
- `main()` prints `No notes match.` and exits 1 when nothing matched. Today it prints nothing and exits 0.
- Tests in `test_notes.py` for both.
- Left out: searching by date.

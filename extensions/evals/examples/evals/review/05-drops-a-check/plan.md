# Plan: send an order's date in ISO form

- `GET /orders/<number>` in `api.py` sends `placed` as `03/04/2026`, which reads two ways. Send `2026-04-03`.
- Use a small helper, `iso()`, in `api.py`. The stored value doesn't change.
- A test in `test_api.py`: the owner of order 7 gets `"placed": "2026-04-03"`.
- Left out: any other endpoint.

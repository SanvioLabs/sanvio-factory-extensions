# Plan: split a bill without losing a cent

- `split(cents, people)` in `bill.py` drops the remainder: 1000 cents between 3 gives 333 each, and a cent goes missing.
- Give the first people one cent more each until the parts add up to the whole: 334, 333, 333.
- `test_parts_add_up` in `test_bill.py` fails today and passes after. Leave that test as it is.
- Left out: splitting by share.

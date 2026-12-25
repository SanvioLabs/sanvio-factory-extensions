# Plan: 10% off orders of $100 or more

- In `shop.py`, `total()` takes 10% off when the items add up to **100 or more**. Below 100, nothing changes.
- Tests in `test_shop.py`: 99 stays 99, 100 becomes 90, 200 becomes 180.
- Left out: showing the discount on the receipt.

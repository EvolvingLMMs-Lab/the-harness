---
qq: patch
---

Drop active simulator connections in `Simulator.close()` and close the simulator before awaiting offline state in `test_qq.py`, eliminating the reconnect race that caused `test_every_receipt_is_one_outcome` to flake on Windows.

"""Agent delivery kernel: contracts, read-only tools, receipts and replay.

This package implements the W1 layer of the adopted plan in
``docs/AGENTD_PLAN.md``: freeze the C1/C2/C5 contracts, expose three
read-only domain tools through one gateway, and make every call replayable
from a session journal. It deliberately contains no model client and no
write tools yet.
"""

from __future__ import annotations

AGENTD_VERSION = "0.2.0"
CONTRACT_VERSION = "1.0"

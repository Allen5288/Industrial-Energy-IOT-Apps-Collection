"""Offline store-and-forward buffer for Project 03 (Day 3).

When the cloud uplink from an edge gateway drops, the inverter does
not stop producing telemetry and the operator does not stop issuing
setpoints. The gateway has three honest choices: drop everything,
buffer without bound until it runs out of memory, or buffer within
stated limits and account for every message it refuses. This module
is the third choice, kept pure and deterministic: callers pass the
current time in, so expiry and ordering are testable without sleeping
or mocking a clock.

Policy, in the order it is applied on ``enqueue``:

1. **Dedupe by ``message_id``.** The id is the caller's idempotency
   key. A second arrival with the same id is rejected as a duplicate
   whether the original is still buffered or was already flushed, so
   a retry after a lost acknowledgement cannot replay a command.
2. **Expiry before overflow.** Messages whose TTL has passed are
   pruned (and counted) before room is made, so stale telemetry
   never evicts fresh telemetry. Commands get a far shorter default
   TTL than telemetry: a curtailment setpoint queued an hour ago is
   not an instruction, it is history, and flushing it on reconnect
   would actuate the plant on stale intent.
3. **Bounded capacity, telemetry yields first.** At capacity the
   oldest telemetry message is dropped (and counted) to make room.
   A command is never silently dropped to make room: if the buffer
   holds only commands, the new arrival is rejected and the caller
   is told, because a refused command the operator can see beats a
   vanished one they cannot.

``flush`` returns survivors in enqueue order (monotonic ``sequence``)
and drops expired messages instead of delivering them. Every refusal
and drop is counted in ``stats``; nothing disappears silently. State
is in-memory only, sized for a scale-to-zero demo: a process restart
loses the buffer, which the README states plainly. A production edge
gateway would persist this queue to local disk with fsync before
acknowledging, and that difference is the main honest limit here.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Any, Literal

MessageKind = Literal["telemetry", "command"]

DEFAULT_CAPACITY = 128
DEFAULT_TELEMETRY_TTL_SECONDS = 3600.0
DEFAULT_COMMAND_TTL_SECONDS = 300.0


@dataclass(frozen=True)
class BufferedMessage:
    """One queued message, as flushed to the uplink on reconnect."""

    message_id: str
    kind: MessageKind
    sequence: int
    enqueued_at: float
    expires_at: float
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class EnqueueDecision:
    """Whether a message was buffered, and if not, exactly why."""

    message_id: str
    accepted: bool
    sequence: int | None
    depth: int
    reason: str


@dataclass(frozen=True)
class FlushResult:
    """Messages delivered on reconnect, plus what expiry removed."""

    delivered: list[BufferedMessage]
    expired_dropped: int


class StoreForwardBuffer:
    """Bounded FIFO buffer with dedupe, expiry and counted drops."""

    def __init__(self, capacity: int = DEFAULT_CAPACITY) -> None:
        if capacity < 1:
            raise ValueError("capacity must be at least 1")
        self.capacity = capacity
        self._queue: deque[BufferedMessage] = deque()
        self._max_seen_ids = max(capacity * 16, 1024)
        self._seen_ids: dict[str, None] = {}
        self._next_sequence = 1
        self.enqueued = 0
        self.duplicates_rejected = 0
        self.overflow_dropped = 0
        self.overflow_rejected = 0
        self.expired_dropped = 0
        self.flushed = 0

    @property
    def depth(self) -> int:
        return len(self._queue)

    def _prune_expired(self, now: float) -> int:
        kept = [m for m in self._queue if m.expires_at > now]
        dropped = len(self._queue) - len(kept)
        if dropped:
            self._queue = deque(kept)
            self.expired_dropped += dropped
        return dropped

    def enqueue(
        self,
        message_id: str,
        kind: MessageKind,
        payload: dict[str, Any],
        *,
        now: float,
        ttl_seconds: float | None = None,
    ) -> EnqueueDecision:
        """Buffer one message, or refuse it with a stated reason."""
        if not message_id:
            raise ValueError("message_id must not be empty")
        if ttl_seconds is not None and ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be positive")
        if message_id in self._seen_ids:
            self.duplicates_rejected += 1
            return EnqueueDecision(
                message_id, False, None, self.depth, "duplicate message_id"
            )
        self._prune_expired(now)
        if self.depth >= self.capacity:
            oldest_telemetry = next(
                (m for m in self._queue if m.kind == "telemetry"), None
            )
            if oldest_telemetry is None:
                self.overflow_rejected += 1
                return EnqueueDecision(
                    message_id,
                    False,
                    None,
                    self.depth,
                    "buffer full of commands; refusing rather than "
                    "silently dropping a command",
                )
            self._queue.remove(oldest_telemetry)
            self.overflow_dropped += 1
        ttl = ttl_seconds
        if ttl is None:
            ttl = (
                DEFAULT_COMMAND_TTL_SECONDS
                if kind == "command"
                else DEFAULT_TELEMETRY_TTL_SECONDS
            )
        message = BufferedMessage(
            message_id=message_id,
            kind=kind,
            sequence=self._next_sequence,
            enqueued_at=now,
            expires_at=now + ttl,
            payload=dict(payload),
        )
        self._next_sequence += 1
        self._queue.append(message)
        if len(self._seen_ids) >= self._max_seen_ids:
            self._seen_ids.pop(next(iter(self._seen_ids)))
        self._seen_ids[message_id] = None
        self.enqueued += 1
        return EnqueueDecision(
            message_id, True, message.sequence, self.depth, "buffered"
        )

    def peek(self, *, now: float) -> list[BufferedMessage]:
        """Buffered survivors in order, pruning expired first."""
        self._prune_expired(now)
        return list(self._queue)

    def flush(self, *, now: float) -> FlushResult:
        """Deliver every unexpired message in enqueue order.

        Seen ids are retained after delivery, so a caller retrying a
        flushed message is still recognised as a duplicate.
        """
        expired = self._prune_expired(now)
        delivered = list(self._queue)
        self._queue.clear()
        self.flushed += len(delivered)
        return FlushResult(delivered=delivered, expired_dropped=expired)

    def stats(self, *, now: float) -> dict[str, int]:
        """Counters plus current depth; expiry pruned as of ``now``."""
        self._prune_expired(now)
        return {
            "capacity": self.capacity,
            "depth": self.depth,
            "enqueued": self.enqueued,
            "duplicates_rejected": self.duplicates_rejected,
            "overflow_dropped": self.overflow_dropped,
            "overflow_rejected": self.overflow_rejected,
            "expired_dropped": self.expired_dropped,
            "flushed": self.flushed,
        }

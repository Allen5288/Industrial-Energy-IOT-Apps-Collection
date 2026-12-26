# Project 03 — SunSpec Modbus TCP Inverter Simulator & Edge Gateway

> **Status:** Complete (Day 5 of 5, closed 2026-12-27 — register
> map + codec, edge safety interlock + FastAPI router, offline
> store-and-forward buffer under `/api/v1/p03`, live register table
> + write-tester UI in `docs/`, and this architecture / benchmark /
> runbook close-out).
>
> **Standards:** SunSpec Modbus integer models 101/103 (inverter),
> 123 (immediate controls) and 124 (basic storage), holding registers.
>
> **Fit:** utilities, solar/BESS OEMs, data-centre BMS/EPMS teams —
> anywhere an edge gateway has to read an inverter it did not build
> and, later, refuse a setpoint it should not pass on.

## Why this exists

Every inverter brand speaks Modbus; SunSpec is the shared register
layout that lets one reader poll many brands the same way. Two ideas
do all the work, and both are easy to get wrong exactly once:

1. **The map is a chain, not a fixed address list.** It starts with
   the ASCII marker `SunS` (`0x5375 0x6E53`), then a sequence of
   model blocks. Each block opens with a model ID and a length `L`
   (registers following the two-register header), the next block sits
   at `address + 2 + L`, and the chain ends with ID `0xFFFF`,
   length `0`. Which models a device carries moves every later
   block, so a reader walks the chain and skips blocks it does not
   model by their stated length. Hard-coding "power is at 40083"
   breaks the day a firmware update inserts a block.
2. **Values travel as raw integers plus a scale factor.** Integer
   models store `value = raw x 10 ** SF`, where the scale factor
   (`sunssf`) is a signed exponent in its own register. The SF is
   part of the reading, never a constant to assume: 5,500 W can
   arrive as raw 5500 at SF 0 or raw 550 at SF 1, and writing raw 80
   into a `WMaxLimPct` register whose SF is -1 curtails a plant to
   8 %, not 80 %. This codec always reads the SF register beside the
   value, in the same map.

A third rule keeps the first two honest: points a device does not
implement read back as sentinels (`0xFFFF` unsigned, `0x8000`
signed). Those decode to "no value", never to a scaled number — an
unimplemented `ChaState` of `0xFFFF` at SF -2 is not a 655.35 %
state of charge, and treating it as one is how a battery with no
battery attached passes a startup check.

## Day 1 — register map and codec

`engine.py` is pure, deterministic and socket-free:

- `REGISTER_MAP` — the curated point subset below. Offsets count
  from the model's ID register, the convention vendor tables use.
- `build_register_map(snapshot)` — encodes a `DeviceSnapshot`
  (engineering units, validated in `models.py`) into an
  address-to-word holding-register map: `SunS` marker, inverter
  block (101 single-phase or 103 three-phase, `L=50`), Model 123
  controls (`L=24`), Model 124 storage (`L=24`), end marker.
  Unmodelled registers read as `0xFFFF`, as a sparse vendor map
  presents unsupported points. The wide-range power points pick the
  smallest non-negative SF that fits their register, so 55 kW
  encodes as raw 5500 at SF 1 instead of overflowing int16 `W`.
- `decode_register_map(registers)` — verifies the `SunS` marker,
  walks the chain (unknown blocks skipped by length, first block
  wins on a repeat), and decodes each modelled point using the SF
  found in the map. A missing marker, a truncated block, or a hole
  in the supplied registers raises `ValueError`; partial data is
  never decoded as if complete. A value whose SF register is
  not-implemented also decodes to no value rather than assuming
  SF 0.
- `encode_scaled` / `decode_words` — the binary layer: uint16,
  int16 (two's complement, so -1,500 W is `0xFA24`), enum16,
  sunssf and acc32 (high word first, for lifetime `WH`). Encoding
  rejects overflow, sentinel collisions, non-finite values and
  absurd scale factors. Quantisation is round-half-to-even at
  register resolution and is explicit: 230.04 V at SF -1 stores raw
  2300 and reads back as 230.0 V.
- `registers_to_bytes` / `bytes_to_registers` — Modbus wire bytes,
  big-endian per register; the default map starts `53 75 6E 53`
  ("SunS") and is 108 registers / 216 bytes.

### Modelled points

| Model | Point | Offset | Type | Unit | SF point (offset) | Access | Meaning |
| :--- | :--- | ---: | :--- | :--- | :--- | :---: | :--- |
| 101/103 | `A`, `AphA/B/C` | 2–5 | uint16 | A | `A_SF` (6) | R | AC current, total and per phase |
| 101/103 | `PhVphA/B/C` | 10–12 | uint16 | V | `V_SF` (13) | R | Phase-to-neutral voltage |
| 101/103 | `W` | 14 | int16 | W | `W_SF` (15) | R | AC active power (signed) |
| 101/103 | `Hz` | 16 | uint16 | Hz | `Hz_SF` (17) | R | Grid frequency |
| 101/103 | `PF` | 22 | int16 | % | `PF_SF` (23) | R | Power factor |
| 101/103 | `WH` | 24 | acc32 | Wh | `WH_SF` (26) | R | Lifetime AC energy |
| 101/103 | `St` | 38 | enum16 | — | — | R | Operating state (4 = MPPT/producing, 7 = fault) |
| 123 | `WMaxLimPct` | 5 | uint16 | % | `WMaxLimPct_SF` (23) | RW | Power limit, % of rated power |
| 123 | `WMaxLim_Ena` | 9 | enum16 | — | — | RW | Power limit enable (0/1) |
| 123 | `OutPFSet` | 10 | int16 | PF | `OutPFSet_SF` (24) | RW | Power factor setpoint |
| 123 | `OutPFSet_Ena` | 14 | enum16 | — | — | RW | PF setpoint enable (0/1) |
| 124 | `WChaMax` | 2 | uint16 | W | `WChaMax_SF` (18) | RW | Maximum charge power |
| 124 | `MinRsvPct` | 7 | uint16 | % | `MinRsvPct_SF` (21) | RW | Minimum reserve state of charge |
| 124 | `ChaState` | 8 | uint16 | % | `ChaState_SF` (22) | R | State of charge |
| 124 | `ChaSt` | 11 | enum16 | — | — | R | Charge state (3 charging, 4 discharging, 6 holding) |

On Model 101 the phase B/C points encode as not-implemented; a
single-phase inverter does not invent phases it does not have. On
Model 103 the simulator assumes balanced phases (B/C mirror A).

### Worked example (default snapshot, actually encoded)

A 5 kW three-phase inverter at 230 V / 50 Hz with a battery at
63 % SoC. Addresses follow from the chain in this simulated map
(base 40000); a real device with a Common Model block in front
would place every block later, which is the point of walking it.

| Point | Address | Raw | SF | Decoded |
| :--- | ---: | :--- | ---: | :--- |
| `A` | 40004 | `0x087E` | -2 | 21.74 A |
| `PhVphA` | 40012 | `0x08FC` | -1 | 230.0 V |
| `W` | 40016 | `0x1388` | 0 | 5,000 W |
| `Hz` | 40018 | `0x1388` | -2 | 50.00 Hz |
| `WH` | 40026 | `0x00BC 0x614E` | 0 | 12,345,678 Wh |
| `WMaxLimPct` | 40059 | `0x2710` | -2 | 100.00 % (disabled) |
| `OutPFSet` | 40064 | `0x2710` | -4 | 1.0000 |
| `ChaState` | 40088 | `0x189C` | -2 | 63.00 % |

Note `W` and `Hz` share raw `0x1388` and mean entirely different
things once their scale factors are applied. That is the whole
lesson of the integer-plus-SF profile in one row pair.

## Day 2 — edge safety interlock + router

`router.py` mounts the codec on the shared gateway (loaded by
`gateway/loader.py`, included in `gateway/main.py`, listed live in
the catalog), and `engine.evaluate_register_write` is the only path
from a caller to a writable register:

- `GET /api/v1/p03/status` — models, writable points, endpoints.
- `GET /api/v1/p03/registers` — decoded map (raw words, hex, scale
  factor, engineering value per point) plus the interlock policy.
- `POST /api/v1/p03/registers/write` — one write attempt, in
  engineering units: `{"point": "WMaxLimPct", "value": 80.0}`.
- `POST /api/v1/p03/registers/reset` — restore the default simulated
  device. State is one in-memory device per gateway process; a cold
  start resets it, and no write can reach real plant.

The interlock is deterministic and total — every attempt gets a
decision with reasons, in this check order:

1. **Writable points only.** Model 123/124 RW points
   (`WMaxLimPct`, `WMaxLim_Ena`, `OutPFSet`, `OutPFSet_Ena`,
   `WChaMax`, `MinRsvPct`). Telemetry (`W`, `Hz`, `ChaState`, ...)
   and scale-factor registers are read-only; an unknown point name
   is a 404, a malformed body a 422.
2. **Scale-factor agreement.** A caller may state the SF it assumed;
   if it is not the SF in the device map the write is rejected.
   Raw 80 at SF -2 is 0.80 %, not 80 % — that mismatch is the
   classic 10x/100x curtailment bug, so it is checked before value.
3. **Safe bands, tighter than the snapshot contract:**
   `WMaxLimPct` 0–100 %; `OutPFSet` magnitude 0.8–1.0, never zero;
   `WChaMax` at most the 5,000 W device rating; `MinRsvPct`
   10–90 % so the battery never discharges past its 10 % reserve
   floor; enable points accept exactly 0 or 1.
4. **Encodability.** The value must encode at the device SF without
   overflow or sentinel collision, and the whole updated snapshot
   is re-validated before it replaces the current one.

A rejected write returns HTTP 200 with `accepted: false`, every
rule that fired, and no raw words — and changes nothing, which the
tests prove by reading the map back after each rejection. An
accepted write reports the raw words actually encoded (80.00 % at
SF -2 is raw 8000, `0x1F40`) and is visible on the next read.
Rejection-as-decision rather than an exception is deliberate: the
caller asked the edge a safety question and gets a safety answer it
can log, not a transport error it might retry blindly.

## Day 3 — offline store-and-forward buffer

`buffer.py` is the queue an edge gateway needs when its cloud uplink
drops: the inverter keeps producing telemetry and setpoints keep
arriving, so the choice is drop everything, buffer without bound,
or buffer within stated limits and account for every refusal. This
is the third, pure and deterministic (callers pass the time in):

- **Bounded FIFO, capacity 128.** At capacity the oldest *telemetry*
  message is dropped and counted. A command is never silently
  dropped to make room: a buffer full of commands refuses the new
  arrival visibly, because a refused command the operator can see
  beats a vanished one they cannot.
- **Dedupe by `message_id`**, the caller's idempotency key — before
  *and after* flush, so a retry after a lost acknowledgement cannot
  replay a command.
- **TTL expiry drops, never delivers.** Telemetry defaults to
  3600 s, commands to 300 s: a curtailment setpoint queued an hour
  ago is history, not an instruction, and flushing it on reconnect
  would actuate the plant on stale intent. Expiry is pruned before
  overflow eviction, so stale messages never evict fresh ones.
- **Every drop and refusal is counted** (`GET /api/v1/p03/uplink`
  stats); nothing disappears silently.

Router wiring: `POST /api/v1/p03/uplink/toggle` with
`{"online": false}` simulates an outage and `{"online": true}`
restores it and flushes survivors in enqueue order.
`POST /api/v1/p03/uplink/messages` offers one telemetry/command
message — delivered immediately while online (still deduped on
retry), buffered while offline. An accepted register write while
offline is buffered as a command message so the outage record shows
what the edge applied locally; a rejected write buffers nothing.
Day 3 also adds invalid-write rejection tests: read-only telemetry
and scale-factor registers, scale-factor mismatch, PF floor,
charge-power rating, reserve band and enable values, each proven to
change nothing by reading the map back.

## Day 4 — live register table + write-tester UI

The showcase workbench (`docs/index.html`, `docs/app.js`,
`docs/styles.css`) gains a **P03: SunSpec Modbus Gateway** tab:

- **Live register table** — every modelled point with model,
  address, raw hex words, the scale factor read from the map, the
  decoded engineering value (`raw x 10 ** SF`) and R/RW access;
  writable Model 123/124 rows are highlighted. KPI tiles surface
  AC power `W`, the `WMaxLimPct` limit (and whether it is enabled)
  and battery `ChaState` SoC.
- **Write tester** — pick a point, enter an engineering-unit
  value and optionally the scale factor you assumed, then attempt
  the write through the interlock (`POST /api/v1/p03/registers/write`).
  Presets cover the demo story: curtail to 80 %, try 150 %
  (rejected), an SF mismatch (rejected), a 5 % reserve floor
  (rejected), a 0.95 PF setpoint, and writing read-only telemetry
  `W` (rejected). After every attempt the table is read back, so a
  rejection visibly changed nothing and an acceptance shows the
  stored, quantised value plus the raw words encoded.
- **Uplink outage toggle** — `POST /api/v1/p03/uplink/toggle`
  simulates the Day 3 outage from the UI: accepted writes while
  offline are buffered as command messages (depth/counters shown),
  restoring the uplink flushes them, and a rejected write buffers
  nothing. Reset restores the default simulated device.
- **Browser Sandbox fallback** — with no gateway connected, the
  tab mirrors the same default register map, addresses, scale
  factors and interlock bands client-side and labels itself as
  such. It is a simulation of the simulated device, in that tab
  only; no write can reach real plant. A gateway 404/422 is shown
  as-is, never replaced by a sandbox decision, and a network
  failure falls back to the sandbox with a visible notice.

## Day 5 — architecture, benchmarks, runbook & case close (2026-12-27)

### How it fits together

```text
docs/ P03 tab (live-first, Browser Sandbox fallback)
        |  GET registers / POST write / uplink toggle
gateway/ (shared FastAPI, catalog p03 live, GET /health)
        |
projects/03-sunspec-modbus-edge-gateway/router.py
        |-- engine.py  register map, SF codec, safety interlock
        |-- buffer.py  bounded store-and-forward queue
        `-- models.py  validated snapshot / request contracts
```

One in-memory simulated device per gateway process is the only
state. Reads decode the current snapshot through the same codec a
write must pass: a write is evaluated by
`engine.evaluate_register_write` (writable point, scale-factor
agreement, safe band, encodability, whole-snapshot re-validation)
and only an accepted decision replaces the snapshot. While the
uplink is toggled offline, accepted writes and offered messages go
through `buffer.py`; restoring the uplink flushes survivors in
enqueue order. The `docs/` sandbox mirrors the default map and
bands client-side and labels itself; only the live gateway answer
is authoritative, and a gateway 404/422 is shown as-is.

### Endpoints (complete surface)

- `GET /api/v1/p03/status` — models, writable points, endpoints.
- `GET /api/v1/p03/registers` — decoded map + interlock policy.
- `POST /api/v1/p03/registers/write` — one interlocked write
  attempt; rejection is HTTP 200 with `accepted: false` and reasons.
- `POST /api/v1/p03/registers/reset` — restore the default device.
- `GET /api/v1/p03/uplink` — online flag, depth and drop counters.
- `POST /api/v1/p03/uplink/toggle` — simulate outage / flush.
- `POST /api/v1/p03/uplink/messages` — offer one telemetry or
  command message (delivered online, buffered offline, deduped).
- Gateway health probing is `GET /health`.

### Benchmark notes (measured shape, no invented timings)

No latency figures are claimed for this project: the codec,
interlock and buffer are deterministic in-process arithmetic, and
the honest measurable facts are the sizes and bounds the tests
pin. The default map is 31 modelled points across Models
101/103, 123 and 124, encoded as 108 holding registers / 216 wire
bytes starting `53 75 6E 53` ("SunS"). The store-and-forward
buffer is bounded at capacity 128, with telemetry TTL 3600 s and
command TTL 300 s; overflow drops oldest telemetry first and
refuses visibly rather than dropping a command. The Project 03
suite is 42 tests across the four `tests/test_p03_*.py` files
(codec, interlock/router, store-and-forward, showcase UI), plus
the Day 5 docs guards in `tests/test_p03_docs_close.py`. Anyone
needing throughput numbers should measure on their own hardware
against a real device map; a simulator timing would not transfer.

### Demo walkthrough (local)

```bash
pip install -e ".[dev]"
uvicorn gateway.main:app --port 8080
curl localhost:8080/health
curl localhost:8080/api/v1/p03/registers
# Curtail to 80 % (accepted, raw 0x1F40 at SF -2), then try 150 %
# (rejected, map unchanged on read-back):
curl -X POST localhost:8080/api/v1/p03/registers/write \
  -H 'content-type: application/json' \
  -d '{"point": "WMaxLimPct", "value": 80.0}'
curl -X POST localhost:8080/api/v1/p03/uplink/toggle \
  -H 'content-type: application/json' -d '{"online": false}'
curl localhost:8080/api/v1/p03/uplink
```

Or open the Pages showcase P03 tab and use the presets: curtail
80 %, 150 % rejected, SF mismatch rejected, 5 % reserve rejected,
PF 0.95, telemetry write rejected, then the uplink outage toggle.

### Runbook notes

- **A write was rejected:** read the `reasons` in the decision —
  read-only point, assumed-SF mismatch, out-of-band value, or
  unencodable at the device SF — then read `GET
  /api/v1/p03/registers` back; a rejection changed nothing.
- **Values look 10x/100x out:** check the SF register beside the
  point in the register table before trusting any raw word; raw
  `0x1388` is 5,000 W at SF 0 and 50.00 Hz at SF -2.
- **Uplink counters rising:** `GET /api/v1/p03/uplink` shows depth
  and every drop/refusal count; expired commands are dropped, not
  delivered late, by design.
- **State reset unexpectedly:** the device and buffer are
  in-memory; a gateway restart or Cloud Run cold start restores
  the default snapshot. That is expected for this simulator.
- **Health check:** probe `GET /health` on the gateway, then
  `GET /api/v1/p03/status` for the project surface.

### Compliance / modelling map

| Claim | Where it is modelled | Limit |
| :--- | :--- | :--- |
| SunSpec integer Models 101/103, 123, 124 | `engine.REGISTER_MAP`, chain walk, SF codec | Curated subset; no Common Model 1, not certified |
| Scale factors read from the map, never assumed | `decode_register_map`, SF-agreement interlock check | Simulator chooses power SFs at encode time |
| Not-implemented sentinels decode to no value | `decode_words` (`0xFFFF` / `0x8000`) | Only modelled points are decoded |
| Writes refused outside safe bands | `evaluate_register_write` bands (PF, reserve, rating) | Simulator policy, not a grid code |
| Offline messages bounded, deduped, expiring | `buffer.py` capacity 128, TTLs, counters | In-memory only; no persistence or signing |
| $0/month guardrails | `LLM_PROVIDER=sample`, `AI_ALLOW_LIVE_CALLS=false` | No model or network call in this project at all |

### Latency & cost notes

Scale-to-zero gateway, static Pages showcase, in-memory state: the
project adds no always-on resource and no external call, so it
stays inside the collection's $0/month target with
`LLM_PROVIDER=sample` and `AI_ALLOW_LIVE_CALLS=false` untouched
and no cost-cap changes. Cold-start latency is the shared
gateway's, not this project's; the sandbox tab covers the demo
while the gateway wakes.

### Close-out

Project 03 is complete: Days 1–5 shipped (codec, interlock +
router, store-and-forward, register UI, this close-out), the
catalog lists p03 live, and `PROGRESS.md` moves the Active Next
Step to **Project 04 — Day 1**. Follow-on work, if ever picked
up, would be a real Modbus TCP transport (socket, unit ID,
function codes, exception responses), a Common Model identity
block, persisted buffer storage, and authentication in front of
the write endpoint — none of it claimed by this case.


## Run it

```bash
pip install -e ".[dev]"
pytest tests/test_p03_sunspec_modbus.py tests/test_p03_interlock_router.py tests/test_p03_store_forward.py tests/test_p03_showcase_ui.py tests/test_p03_docs_close.py -v
ruff check .
python -m gateway.ai.eval_suite --strict
```

Gateway health probing is `GET /health`. Cost guardrails are
unchanged and untouched by this project: `LLM_PROVIDER=sample`,
`AI_ALLOW_LIVE_CALLS=false`, no cost-cap changes, no external calls
— the codec, interlock and buffer are deterministic arithmetic
with no network or model involvement.

## 5-day plan

- [x] **Day 1:** SunSpec register map + binary/scale-factor codec
  (`models.py`, `engine.py`, unit tests).
- [x] **Day 2:** Edge safety interlock + FastAPI router
  (`GET /api/v1/p03/registers`, `POST /api/v1/p03/registers/write`
  rejecting out-of-bounds writes such as `WMaxLimPct > 100 %`),
  gateway wiring and catalog status.
- [x] **Day 3:** Offline store-and-forward buffer
  (`POST /api/v1/p03/uplink/toggle`, bounded/deduped/expiring)
  + invalid-write rejection tests.
- [x] **Day 4:** Live register table + write-tester UI in `docs/`
  with Browser Sandbox fallback.
- [x] **Day 5:** Docs, architecture, benchmarks and case close
  (this section; Project 03 complete).

## Honest limits (final)

- **Simulator subset, not a certified SunSpec device.** Only the
  points in the table are modelled; line-to-line voltages, VA/VAr,
  the DC side, temperatures, event bitfields and control timers are
  absent and read as not-implemented. There is no Common Model (1)
  identity block, so the chain starts at the inverter block where a
  real device would carry manufacturer/model/serial strings first.
  Confirm every point, type and scale factor against the target
  manufacturer's map before using any of this near real plant.
- **No Modbus TCP yet.** The codec works on register words and wire
  bytes; there is no socket, unit-ID handling, function-code
  framing, exception responses or read-size chunking. "TCP" in the
  title is where Days 2–3 take it, via the gateway API first.
- **Interlock bands are simulator policy, not a grid code.** The
  0.8 PF floor, 5,000 W rating and 10 % reserve floor are stated,
  tested choices for this device model. A real deployment takes
  its bands from the connection agreement and the manufacturer's
  map, and adds authentication/authorisation in front of the write
  endpoint — this demo gateway has neither, so it must never be
  wired to real plant.
- **Buffer is in-memory only.** A process restart (or Cloud Run
  cold start) loses buffered messages and the dedupe ledger. A
  production edge gateway persists the queue to local disk with
  fsync before acknowledging, caps payload size, and signs or
  authenticates messages; none of that is claimed here.
- **Balanced-phase assumption** on Model 103 (B/C mirror A), and
  power scale factors are chosen by the simulator at encode time.
  A real device fixes its SFs; the decoder's job, tested here, is
  to use whatever SF the map actually carries.
- **Quantisation is real.** Encoding rounds to register resolution;
  a value read back is the stored value, not the original float.
- **The sandbox is a mirror, not the engine.** The Browser Sandbox
  copy of the map and bands in `docs/app.js` is hand-maintained
  against `engine.py`; guard tests pin the points, bands and
  endpoints, but the live gateway remains the source of truth and
  the UI says which one answered.

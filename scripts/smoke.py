#!/usr/bin/env python3
"""Optional smoke test against the live API: exactly 5 requests on your key.

Not part of the test suite (pytest never collects it, CI never runs it). Run it by hand:

    TAILHEX_API_KEY=th_... python scripts/smoke.py

1. every aircraft within 10 nm of New York JFK (``near``);
2. the aircraft closest to Los Angeles LAX within 25 nm (``closest``);
3. the first aircraft of step 1 by its ICAO hex (``by_hex``), or ``squawk 7700`` if step 1
   was empty;
4. the days with a recorded track for that aircraft, or for a33eb5 if step 1 was empty
   (``trace_days``);
5. the track of the last of those days (``trace``), or of 2024-01-01 if there is none.

Every request is within the Free plan's limits (steps 4 and 5 also count against the Free
plan's daily history cap: 1,000 history requests per UTC day). Exit code 0 when all five answered.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from tailhex import Client, TailhexError  # noqa: E402


def main() -> int:
    if not os.environ.get("TAILHEX_API_KEY", "").strip():
        print("set TAILHEX_API_KEY to run the smoke test (a Free key: https://tailhex.com/api/#key)",
              file=sys.stderr)
        return 2
    client = Client(user_agent="tailhex-python-smoke", retries=1)
    try:
        near = client.near(40.6413, -73.7781, 10)
        print(f"1. near JFK, 10 nm: {len(near)} aircraft, msg={near.msg!r}, data at {near.now_datetime}")
        for a in list(near)[:3]:
            print(f"   {a.hex} {a.callsign or '-'} {a.registration or '-'} {a.icao_type or '-'} "
                  f"{a.altitude} ft, {a.distance_nm} nm")

        closest = client.closest(33.9416, -118.4085, 25)
        first = closest.first
        print("2. closest to LAX, 25 nm: " + (f"{first.hex} {first.callsign or '-'} {first.distance_nm} nm"
                                              if first else "none"))

        if near.first is not None:
            looked = client.by_hex(near.first.hex)
            print(f"3. hex {near.first.hex}: {len(looked)} aircraft")
        else:
            looked = client.by_squawk(7700)
            print(f"3. squawk 7700: {len(looked)} aircraft")

        seen = near.first
        hex_address = seen.hex if seen is not None and not seen.hex.startswith("~") else "a33eb5"
        days = client.trace_days(hex_address)
        print(f"4. trace {hex_address}: {len(days)} days with a track, {days.first} to {days.last}, "
              f"history since {days.history_since}, max_days={days.max_days}")

        day = days.last or "2024-01-01"
        track = client.trace(hex_address, day)
        legs = track.legs()
        print(f"5. trace {hex_address} {day}: {len(track)} points in {len(legs)} legs"
              + (f", first at {track[0].time}, last at {track[-1].time}" if track else ""))
    except TailhexError as e:
        print(f"failed: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    limits = client.limits
    if limits is None:
        print("no X-Tailhex-* headers in the answers", file=sys.stderr)
        return 1
    print(f"plan {limits.plan}: {limits.limit_per_min}/min, {limits.used_month} of {limits.quota_month} used this month")
    return 0


if __name__ == "__main__":
    sys.exit(main())

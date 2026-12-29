"""Run on the target hardware: `uv run python -m scripts.benchmark_password_hashing`.

Architecture: hashing must take at least 100 ms and is never weakened to meet a load target (G-13).
"""

import asyncio
import os
import secrets
import time

from app.core.security import Passwords

ROUNDS = 40


async def main() -> None:
    cores = os.cpu_count() or 1
    time_cost = int(os.environ.get("UMS_PASSWORD_TIME_COST", "3"))
    password = secrets.token_urlsafe(24)
    for workers in sorted({1, 4, cores}):
        passwords = Passwords(workers, time_cost)
        hashed = await passwords.hash(password)
        started = time.perf_counter()
        await passwords.verify(hashed, password)
        single = time.perf_counter() - started
        started = time.perf_counter()
        await asyncio.gather(*(passwords.verify(hashed, password) for _ in range(ROUNDS)))
        rate = ROUNDS / (time.perf_counter() - started)
        print(
            f"time_cost={time_cost} workers={workers} cores={cores} "
            f"single={single * 1000:.0f} ms rate={rate:.1f}/s"
        )
        passwords.close()


if __name__ == "__main__":
    asyncio.run(main())

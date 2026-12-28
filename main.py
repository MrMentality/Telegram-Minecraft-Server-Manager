"""Select exactly one management backend before importing its services."""
import asyncio
import os
from pathlib import Path

from dotenv import load_dotenv


def selected_backend() -> str:
    load_dotenv(Path(__file__).resolve().parent / ".env")
    mode = os.getenv("MANAGER_BACKEND", "standalone").strip().lower()
    if mode not in {"standalone", "mmsmanager"}:
        raise RuntimeError("MANAGER_BACKEND must be standalone or mmsmanager")
    return mode


async def main() -> None:
    if selected_backend() == "mmsmanager":
        # No legacy config, registry, SSH, process manager, RCON, file access,
        # log followers, Control API or local task schedulers in this backend.
        from mmsmanager_main import main as run
    else:
        from standalone_main import main as run
    await run()


if __name__ == "__main__":
    asyncio.run(main())

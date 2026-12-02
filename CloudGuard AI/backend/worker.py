"""Single-process monitoring worker. Run one or more replicas with a distributed lock in production."""
import asyncio, logging
from main import monitor_all, settings
logging.basicConfig(level=logging.INFO)
async def run():
    while True:
        try: await monitor_all()
        except Exception: logging.exception("Monitoring worker cycle failed")
        await asyncio.sleep(max(30, settings.probe_interval_seconds))
if __name__ == "__main__": asyncio.run(run())

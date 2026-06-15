import asyncio
import threading

from controller import main


def start_controller():
    def run():
        asyncio.run(main())

    threading.Thread(
        target=run,
        daemon=True
    ).start()
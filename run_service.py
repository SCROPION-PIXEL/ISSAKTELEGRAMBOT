"""Run the polling bot and Mini App together against the attached database."""
import os
import signal
import subprocess
import sys
import time


def main():
    children = []
    def stop(*_):
        for child in children:
            if child.poll() is None:
                child.terminate()
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        children.append(subprocess.Popen([sys.executable, "bot.py"]))
        # Wait for bot initialization to create the shared moderation tables.
        time.sleep(3)
        children.append(subprocess.Popen([sys.executable, "-m", "uvicorn", "mini_app:app", "--host", "0.0.0.0", "--port", os.getenv("PORT", "8000")]))
        while all(child.poll() is None for child in children):
            time.sleep(1)
        return 1
    finally:
        stop()
        for child in children:
            try:
                child.wait(timeout=10)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


if __name__ == "__main__":
    sys.exit(main())

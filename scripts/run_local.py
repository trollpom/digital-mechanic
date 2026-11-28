"""Start MotorMind AI and both original customer stubs for local use."""

import argparse
from os import environ, getenv
import subprocess
import sys
import time

from app.config import INPUT, ROOT, Settings


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=int(getenv("PORT", "8000")))
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--strictPort", action="store_true", help="не использовать запасной порт")
    parser.add_argument("--ml-port", type=int, default=8001)
    parser.add_argument("--toir-port", type=int, default=8002)
    options = parser.parse_args()
    settings = Settings.from_env()
    prepared = INPUT / "_prepared"

    subprocess.run([sys.executable, "-m", "scripts.prepare_inputs"], cwd=ROOT, check=True)
    subprocess.run(
        [sys.executable, "-m", "app.ingest", "--manuals-dir", str(settings.manuals_dir),
         "--index", str(settings.index_path), "--if-needed"],
        cwd=ROOT,
        check=True,
    )

    subprocess.run(
        [sys.executable, "-m", "app.research", "build", "--if-needed"],
        cwd=ROOT, check=True,
    )

    applications = [
        ("mock_ml.app:app", prepared, "127.0.0.1", options.ml_port),
        ("mock_toir.app:app", prepared, "127.0.0.1", options.toir_port),
        ("app.main:app", ROOT, options.host, options.port),
    ]
    local_urls = {
        "MOCK_ML_URL": f"http://127.0.0.1:{options.ml_port}",
        "MOCK_TOIR_URL": f"http://127.0.0.1:{options.toir_port}",
    }
    processes: list[subprocess.Popen] = []
    try:
        for application, directory, host, port in applications:
            command = [sys.executable, "-m", "uvicorn", application, "--host", host, "--port", str(port)]
            processes.append(subprocess.Popen(command, cwd=directory, env={**environ, **local_urls}))
        print(f"MotorMind AI: http://{options.host}:{options.port}", flush=True)
        while all(process.poll() is None for process in processes):
            time.sleep(0.25)
        raise SystemExit("Один из сервисов завершился. Подробности в логе выше.")
    except KeyboardInterrupt:
        pass
    finally:
        for process in processes:
            if process.poll() is None:
                process.terminate()
        for process in processes:
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


if __name__ == "__main__":
    main()

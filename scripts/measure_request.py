"""Measure model usage for a real mechanic question before filling the organizer XLSX."""

import argparse
from collections import defaultdict
from datetime import datetime, timezone
import json
import math
from statistics import median
from time import perf_counter

import httpx


QUESTION = "Когда можно измерять зазор и какой должен быть на выпуске?"
CONTEXT = {"vehicle_id": "O658MX98", "session_id": "S-0061"}


def measure(base_url: str, question: str, samples: int) -> dict:
    measured_from = datetime.now(timezone.utc)
    durations_ms = []
    calls = defaultdict(list)
    for _ in range(samples):
        with httpx.Client(base_url=base_url, timeout=45) as client:
            health = client.get("/api/health")
            health.raise_for_status()
            if not health.json()["model_configured"]:
                raise ValueError("Для замера настройте DEEPSEEK_API_KEY на сервере.")
            client.post("/api/context", json=CONTEXT).raise_for_status()
            started = perf_counter()
            response = client.post("/api/chat", json={**CONTEXT, "message": question})
            durations_ms.append(round((perf_counter() - started) * 1000))
            response.raise_for_status()
            result = response.json()
        usage = result.get("usage", [])
        if result.get("mode") != "agent" or not result.get("sources") or not usage:
            raise ValueError("Запрос не дал подтверждённый ответ модели. Проверьте её доступ и журнал сервера.")
        for call in usage:
            if "input_tokens" not in call or "output_tokens" not in call:
                raise ValueError("Ответ модели не содержит полных счётчиков токенов.")
            calls[(call["model"], call["step"])].append(call)
    summary = []
    for (model, step), items in calls.items():
        cache_counts = [item.get("cached_input_tokens") for item in items]
        summary.append({
            "model": model,
            "step": step,
            "calls_per_request": len(items) / samples,
            "input_tokens_per_call": sum(item["input_tokens"] for item in items) / len(items),
            "output_tokens_per_call": sum(item["output_tokens"] for item in items) / len(items),
            "cached_input_tokens_per_call": (
                sum(cache_counts) / len(items) if all(value is not None for value in cache_counts) else None
            ),
        })
    return {
        "question": question,
        "samples": samples,
        "measured_from_utc": measured_from.isoformat(),
        "measured_to_utc": datetime.now(timezone.utc).isoformat(),
        "duration_ms_p50": median(durations_ms),
        "duration_ms_p95": sorted(durations_ms)[math.ceil(samples * 0.95) - 1],
        "steps": summary,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--question", default=QUESTION)
    parser.add_argument("--samples", type=int, default=5)
    args = parser.parse_args()
    if not 1 <= args.samples <= 25:
        parser.error("--samples should be between 1 and 25")
    try:
        result = measure(args.base_url, args.question, args.samples)
    except (httpx.HTTPError, ValueError) as error:
        raise SystemExit(str(error)) from error
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

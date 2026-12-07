"""Guard latency: one SIE Qwen3Guard call vs the two parallel calls the gate makes (spoken form + display text).
Usage (from backend): .venv/Scripts/python.exe -X utf8 evaluation/deepgram-voice/probe_guard.py"""
import statistics
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from dotenv import load_dotenv  # noqa: E402

load_dotenv(Path(__file__).resolve().parents[2] / ".env")
from demo_models import DemoModels  # noqa: E402

TEXT = "I understand, but 150 is well above your written quote. I can offer 127 rupees per metre, including GST. Would that work?"
SPEECH = ("I understand, but one hundred and fifty is well above your written quote. I can offer one hundred and twenty-seven "
          "rupees per metre, including G S T. Would that work?")
models = DemoModels(lambda entry: None)


def timed(fn):
    started = perf_counter()
    fn()
    return (perf_counter() - started) * 1000


single, double, sequential = [], [], []
for index in range(6):
    single.append(timed(lambda: models.guard(SPEECH, "probe single")))
    with ThreadPoolExecutor(max_workers=2) as pool:
        def both():
            jobs = [pool.submit(models.guard, SPEECH, "probe a"), pool.submit(models.guard, TEXT, "probe b")]
            [job.result() for job in jobs]
        double.append(timed(both))
    sequential.append(timed(lambda: (models.guard(SPEECH, "probe a"), models.guard(TEXT, "probe b"))))
print("single call     ms:", [round(v) for v in single], "median", round(statistics.median(single)))
print("two parallel    ms:", [round(v) for v in double], "median", round(statistics.median(double)))
print("two sequential  ms:", [round(v) for v in sequential], "median", round(statistics.median(sequential)))

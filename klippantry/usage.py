"""Filament by material and month, from Moonraker's print history."""
import asyncio
import json
import math
import time

PAGE = 100
KEEP = 600      # seconds; deleted prints are not announced
# g/cm3, only for prints whose slicer did not write a weight.
DENSITY = {"PLA": 1.24, "PETG": 1.27, "PET": 1.34, "ABS": 1.04, "ASA": 1.07,
           "TPU": 1.21, "PC": 1.2, "PA": 1.14, "PP": 0.9, "HIPS": 1.04,
           "PVA": 1.23, "PCTG": 1.23}
AREA = math.pi * (1.75 / 2) ** 2


def materials(meta):
    """"PLA;PETG", '["PLA", "PETG"]' or "PLA" -> names in slicer order."""
    text = meta.get("filament_type") or ""
    if isinstance(text, str) and text.startswith("["):
        try:
            text = json.loads(text)
        except ValueError:
            pass
    names = text if isinstance(text, list) else str(text).split(";")
    return [str(n).strip(' "').upper() for n in names if str(n).strip(' "')]


def shares(meta):
    """{material: part of the print}, by weight if the slicer tells."""
    names = materials(meta) or [""]
    weights = meta.get("filament_weights") or []
    if len(set(names)) == 1:
        return {names[0]: 1.0}
    if len(weights) != len(names) or not sum(weights) > 0:
        return {" + ".join(sorted(set(names))): 1.0}
    found = {}
    for name, weight in zip(names, weights):
        if weight > 0:
            found[name] = found.get(name, 0) + weight / sum(weights)
    return found


def grams(meta, name, length):
    """(weight, whether it is only an estimate)"""
    total, weight = meta.get("filament_total"), meta.get("filament_weight_total")
    if total and weight:
        return weight * length / total, False
    known = [k for k in DENSITY if name.startswith(k)]
    density = DENSITY[max(known, key=len)] if known else DENSITY["PLA"]
    return length * AREA * density / 1000, True


def add_job(months, job):
    length = job.get("filament_used") or 0
    if job.get("status") == "in_progress" or length <= 0:
        return
    meta = job.get("metadata") or {}
    month = time.strftime("%Y-%m", time.localtime(job.get("start_time") or 0))
    for name, share in shares(meta).items():
        weight, estimated = grams(meta, name, length)
        row = months.setdefault(month, {}).setdefault(name, {
            "mm": 0, "g": 0, "lost": 0, "hours": 0, "prints": 0, "about": False})
        row["mm"] += length * share
        row["g"] += weight * share
        row["hours"] += (job.get("print_duration") or 0) * share / 3600
        row["prints"] += 1
        row["about"] = row["about"] or estimated
        if job.get("status") != "completed":
            row["lost"] += weight * share


class Usage:
    def __init__(self, moonraker):
        self.moonraker = moonraker
        self.months = None
        self.read_at = 0
        self.lock = asyncio.Lock()
        moonraker.listeners.add(self._on_event)

    def _on_event(self, kind, _):
        if kind == "history_changed":
            self.months = None

    async def get(self):
        async with self.lock:
            if self.months is None or time.monotonic() - self.read_at > KEEP:
                months, start = {}, 0
                while True:     # in pages, the metadata of old prints is large
                    jobs = (await self.moonraker.call("server.history.list", {
                        "limit": PAGE, "start": start}))["jobs"]
                    for job in jobs:
                        add_job(months, job)
                    if len(jobs) < PAGE:
                        break
                    start += PAGE
                self.months, self.read_at = months, time.monotonic()
            return self.months

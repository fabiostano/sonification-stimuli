"""Search and export the two drones' five one-at-a-time manipulation pairs."""

import argparse
from concurrent.futures import ProcessPoolExecutor
import csv
from dataclasses import asdict, dataclass, replace
import io
import itertools
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile

import soundfile as sf

from .endpoints import DEFAULT_OUTPUT, DEFAULT_SITE, PROJECT, atomic_write, encode_mp3, load_scorer, read_table, sha256
from .selectivity import LOUDNESS, PROXIES, calculate_control


ALGORITHMS = {"classic": "Classic harmonic drone", "resonant": "Resonant body drone"}
LABELS = dict(zip(PROXIES, ("Pitch", "Brightness", "Roughness", "Noisiness", "Pulse frequency")))
METRICS = (*PROXIES.values(), LOUDNESS)
CONTROL_FIELDS = {
    "pitch": "pitch_shift_semitones", "brightness": "brightness_tilt_db_oct",
    "roughness": "added_fast_am_depth", "noisiness": "added_noise_hnr_db",
    "pulsation": "slow_am_hz",
}
BOUNDS = {"pitch": (-6, 6), "brightness": (-8, 8), "roughness": (0, .95),
          "noisiness": (12, 36), "pulsation": (.4, 6)}
SPL = 60
SCORER = None


@dataclass(frozen=True)
class Recipe:
    algorithm: str
    target: str
    level: int
    values: tuple = ()
    gain_db: float = 0


def initialize_worker(site):
    global SCORER
    SCORER = load_scorer(site)


def measure(path, reference_rms):
    samples, fs = sf.read(path, dtype="float64")
    result = SCORER.score_signal(samples, fs, assumed_spl_db=SPL, reference_rms=reference_rms, fade_s=.75,
                                 f0_search_hz=(100, 400), include_series=False)
    metrics = {**result["metrics"], **result["descriptors"]}
    return {key: metrics.get(key, {}).get("value") if metrics.get(key, {}).get("status") == "ok" else None
            for key in METRICS}


def score(target, low, ref, high, scales):
    cells = [{"target": target, "metric": key, "reference": ref[key], "level_1": low[key],
              "level_5": high[key], "active_1": True, "active_5": True} for key in METRICS]
    return calculate_control({"cells": cells}, target, PROXIES, scales)


def preferred_pair(low_pool, high_pool, measurements, ref, scales):
    pairs = []
    for low, high in itertools.product(low_pool, high_pool):
        result = score(low.target, measurements[low], ref, measurements[high], scales)
        if result["available"] and result["ordered"]:
            pairs.append((result["score"], low, high))
    if pairs:
        _, low, high = max(pairs, key=lambda item: item[0])
        return low, high
    return low_pool[0], high_pool[0]


def clamp(value, limits):
    return round(min(limits[1], max(limits[0], value)), 5)


def proposals(recipe, measured, ref, standard, reference, round_index):
    if recipe.target == "roughness" and recipe.level == 1:
        return
    gain = recipe.gain_db
    if measured[LOUDNESS] and ref[LOUDNESS]:
        gain = clamp(gain + 7 * math.log2(ref[LOUDNESS] / measured[LOUDNESS]), (-4, 4))
    yield replace(recipe, gain_db=gain)

    # Explore stronger and gentler target settings. Noisiness 1 must stay noise-free.
    target = recipe.target
    values = dict(recipe.values)
    current = values.get(target, parameter(standard, target))
    middle = parameter(reference, target)
    if current is not None:
        factor = (1.25, .8)[round_index]
        values[target] = clamp(middle + factor * (current - middle), BOUNDS[target])
    if target != "brightness" and measured["sharpness_acum"] is not None and ref["sharpness_acum"] is not None:
        # Tilt against the measured sharpness error by a bounded amount.
        error = (measured["sharpness_acum"] - ref["sharpness_acum"]) / max(ref["sharpness_acum"], .01)
        neutral = parameter(reference, "brightness")
        current_tilt = values.get("brightness", neutral)
        values["brightness"] = clamp(current_tilt - 5 * error, (-2, 2))
    yield replace(recipe, gain_db=gain, values=tuple(sorted(values.items())))


def parameter(row, target):
    value = row[f"control_{CONTROL_FIELDS[target]}"]
    return float(value) if value != "" else None


def render_batch(recipes, paths, node, site, work):
    candidates = []
    for recipe in recipes:
        path = work / f"{len(paths):03}.wav"
        paths[recipe] = path
        candidates.append({**asdict(recipe), "values": dict(recipe.values), "path": str(path)})
    if candidates:
        request = work / "request.json"
        request.write_text(json.dumps({"site_directory": str(site), "candidates": candidates}), encoding="utf-8")
        subprocess.run([str(node), str(PROJECT / "scripts/endpoint_bridge.mjs"), "adaptive", str(request)], check=True)


def load_baselines(folder):
    raw = {}
    for algorithm in ALGORITHMS:
        for path in sorted(folder.glob(f"drone-{algorithm}-endpoints-*.csv"), reverse=True):
            rows = read_table(path)
            if rows[0].get("manipulation_version", "").startswith("shared-effects-"):
                break
        else:
            raise ValueError(f"No shared-settings {algorithm} baseline found in {folder}")
        for row in rows:
            if float(row["assumed_reference_spl_db"]) != SPL:
                raise ValueError(f"Expected the {SPL} dB baseline in {path}")
            recipe = Recipe(algorithm, row["target_characteristic"], int(row["condition_level"]))
            raw[recipe] = row
    return raw


def optimize(args, work):
    raw = load_baselines(args.baselines)
    paths = {}
    render_batch(raw, paths, args.node, args.site, work)
    for recipe, row in raw.items():
        if sha256(paths[recipe]) != row["wav_sha256"]:
            raise ValueError(f"Baseline render changed for {recipe}. Regenerate the baseline first.")
    measurements = {recipe: {key: float(row[key]) if row[key] else None for key in METRICS}
                    for recipe, row in raw.items()}
    scales = {key: max((values[key] for values in measurements.values() if values[key] is not None),
                       default=0) or 1 for key in METRICS}
    references = {algorithm: measurements[Recipe(algorithm, "reference", 3)] for algorithm in ALGORITHMS}
    pools = {(recipe.algorithm, recipe.target, recipe.level): [recipe] for recipe in raw if recipe.level != 3}
    winners = {key: pool[0] for key, pool in pools.items()}
    with ProcessPoolExecutor(args.workers, initializer=initialize_worker, initargs=(args.site,)) as executor:
        for index in range(2):
            candidates = []
            for key, winner in winners.items():
                original = Recipe(*key)
                reference = Recipe(winner.algorithm, "reference", 3)
                for candidate in proposals(winner, measurements[winner], references[winner.algorithm],
                                           raw[original], raw[reference], index):
                    if candidate not in pools[key]:
                        pools[key].append(candidate)
                        candidates.append(candidate)
            render_batch(candidates, paths, args.node, args.site, work)
            print(f"Round {index + 1}: scoring {len(candidates)} candidate renders", flush=True)
            results = executor.map(
                measure, (paths[r] for r in candidates),
                (float(raw[Recipe(r.algorithm, "reference", 3)]["reference_digital_rms"]) for r in candidates),
            )
            for count, (recipe, result) in enumerate(zip(candidates, results), 1):
                measurements[recipe] = result
                if count % 5 == 0:
                    print(f"Round {index + 1}: {count}/{len(candidates)} scored", flush=True)
            for algorithm in ALGORITHMS:
                for target in PROXIES:
                    low, high = (algorithm, target, 1), (algorithm, target, 5)
                    winners[low], winners[high] = preferred_pair(
                        pools[low], pools[high], measurements, references[algorithm], scales)
    export(args.output, raw, winners, measurements, scales, paths)


def export(output, baseline, winners, measurements, scales, paths):
    from .adaptive_report import write_report

    rows, comparisons = [], []
    audio = output / "audio"
    audio.mkdir(parents=True, exist_ok=True)
    for mode in ("standard", "adaptive"):
        for original in baseline:
            key = original.algorithm, original.target, original.level
            recipe = winners.get(key, original) if mode == "adaptive" else original
            prefix = "shared" if recipe.level == 3 else mode
            filename = f"{prefix}-{recipe.algorithm}-{recipe.target}-{recipe.level}.mp3"
            if mode == "standard" or recipe.level != 3:
                encode_mp3(paths[recipe], audio / filename)
            rows.append({"mode": mode, "algorithm": recipe.algorithm, "target": recipe.target,
                         "level": recipe.level, **measurements[recipe], "gain_db": recipe.gain_db,
                         "overrides": json.dumps(dict(recipe.values)), "scored_wav_sha256": sha256(paths[recipe]),
                         **{f"setting_{target}": dict(recipe.values).get(target, parameter(baseline[original], target))
                            for target in CONTROL_FIELDS},
                         "manipulation_version": baseline[original]["manipulation_version"],
                         "audio": "audio/" + filename})
        for algorithm in ALGORITHMS:
            reference = measurements[Recipe(algorithm, "reference", 3)]
            for target in PROXIES:
                recipes = [Recipe(algorithm, target, level) for level in (1, 5)]
                if mode == "adaptive":
                    recipes = [winners[(r.algorithm, r.target, r.level)] for r in recipes]
                result = score(target, measurements[recipes[0]], reference, measurements[recipes[1]], scales)
                comparisons.append({"mode": mode, "algorithm": algorithm, **result})
    for name, records in (("measurements.csv", rows), ("selectivity.csv", comparisons)):
        buffer = io.StringIO(newline="")
        columns = list(dict.fromkeys(key for row in records for key in row))
        writer = csv.DictWriter(buffer, fieldnames=columns)
        writer.writeheader()
        writer.writerows(records)
        atomic_write(output / name, buffer.getvalue().encode("utf-8-sig"))
    atomic_write(output / "normalization.json", json.dumps(scales, indent=2).encode("utf-8"))
    write_report(output, rows, comparisons)
    print(f"Analysis: {output / 'index.html'}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--node", required=True, type=Path)
    parser.add_argument("--site", type=Path, default=DEFAULT_SITE)
    parser.add_argument("--baselines", type=Path, default=DEFAULT_OUTPUT / "shared-effects-2.0.0")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT / "adaptive")
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    args.node = args.node.resolve()
    args.site = args.site.resolve()
    # Each assessment runs in its own process. Keep BLAS from oversubscribing workers.
    for name in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
        os.environ[name] = "1"
    with tempfile.TemporaryDirectory(prefix="adaptive-drones-") as temporary:
        optimize(args, Path(temporary))


if __name__ == "__main__":
    main()

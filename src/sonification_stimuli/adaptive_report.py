"""Self-contained HTML comparison with relative MP3 and CSV links."""

from html import escape

from .adaptive import ALGORITHMS, LABELS
from .endpoints import atomic_write
from .selectivity import LOUDNESS, PROXIES


UNITS = dict(zip(PROXIES, ("Hz", "acum", "asper", "ratio", "Hz")))


def value_text(value, spec=".4g"):
    return format(value, spec) if value is not None else "Unavailable"


def setting_text(row, target):
    value = row[f"setting_{target}"]
    if target == "noisiness":
        return "No added noise" if value is None else f"{value:g} dB HNR"
    unit = {"pitch": "semitones", "brightness": "dB/oct", "roughness": "depth at 70 Hz",
            "pulsation": "Hz"}[target]
    return f"{value:g} {unit}"


def player(row, label):
    url = escape(row["audio"], quote=True)
    label = escape(label, quote=True)
    return (f'<audio controls preload="none" aria-label="{label}" src="{url}"></audio>'
            f'<a href="{url}" download>MP3 <span class="sr-only">{label}</span></a>')


def write_report(output, rows, comparisons):
    lookup = {(r["algorithm"], r["target"], r["level"], r["mode"]): r for r in rows}
    scores = {(r["algorithm"], r["target"], r["mode"]): r for r in comparisons}
    sections = []
    for algorithm, name in ALGORITHMS.items():
        reference = lookup[algorithm, "reference", 3, "standard"]
        before = [scores[algorithm, t, "standard"]["score"] for t in PROXIES]
        after = [scores[algorithm, t, "adaptive"]["score"] for t in PROXIES]
        matched = [(left, right) for left, right in zip(before, after) if left is not None and right is not None]
        means = [sum(values) / len(values) for values in zip(*matched)]
        overall = " → ".join(value_text(value, ".4f") for value in means) if means else "Unavailable"
        targets = []
        for target, label in LABELS.items():
            proxy = PROXIES[target]
            target_rows = []
            changes = []
            for mode in ("standard", "adaptive"):
                low = lookup[algorithm, target, 1, mode]
                high = lookup[algorithm, target, 5, mode]
                result = scores[algorithm, target, mode]
                ordering = '<br><small>Reference outside endpoint range</small>' if result.get("ordered") is False else ""
                target_rows.append(
                    f'<tr><th scope="row">{mode.capitalize()}{ordering}</th>'
                    f'<td><b>{value_text(low[proxy])}</b> {UNITS[target]}<br><small>{setting_text(low, target)}</small>{player(low, f"{name} {label} {mode} low")}</td>'
                    f'<td><b>{value_text(high[proxy])}</b> {UNITS[target]}<br><small>{setting_text(high, target)}</small>{player(high, f"{name} {label} {mode} high")}</td>'
                    f'<td>{value_text(result["benefit"], ".4f")}</td><td>{value_text(result["coupling"], ".4f")}</td>'
                    f'<td><b>{value_text(result["score"], "+.4f")}</b></td></tr>')
            for metric, metric_label, unit in (
                *((PROXIES[key], LABELS[key], UNITS[key]) for key in PROXIES if key != target),
                (LOUDNESS, "Loudness", "sone"),
            ):
                values = [lookup[algorithm, target, level, mode][metric]
                          for mode in ("standard", "adaptive") for level in (1, 5)]
                deltas = [value - reference[metric] if value is not None and reference[metric] is not None
                          else None for value in values]
                changes.append(f'<tr><th scope="row">{metric_label} ({unit})</th>'
                               + "".join(f'<td>{value_text(delta, "+.4g")}</td>' for delta in deltas) + '</tr>')
            old, new = (scores[algorithm, target, mode]["score"] for mode in ("standard", "adaptive"))
            gain = new - old if new is not None and old is not None else None
            targets.append(
                f'<article><h3>{label}</h3><p class="meta">Reference {value_text(reference[proxy])} {UNITS[target]}'
                f' · Selectivity change {value_text(gain, "+.4f")}</p><div class="scroll"><table>'
                '<thead><tr><th>Recipe</th><th>Level 1</th><th>Level 5</th><th>Target benefit</th>'
                '<th>Off-target penalty</th><th>Score</th></tr></thead>'
                f'<tbody>{"".join(target_rows)}</tbody></table></div>'
                '<details><summary>Off-target changes from reference</summary><div class="scroll"><table>'
                '<thead><tr><th>Measurement</th><th>Standard 1</th><th>Standard 5</th>'
                '<th>Adaptive 1</th><th>Adaptive 5</th></tr></thead>'
                f'<tbody>{"".join(changes)}</tbody></table></div></details></article>')
        sections.append(
            f'<section><h2>{name}</h2><p>Mean selectivity across {len(matched)} of five comparable controls <b>{overall}</b></p>'
            f'<div class="reference"><strong>Shared reference</strong>{player(reference, name + " reference")}</div>'
            f'{"".join(targets)}</section>')
    html = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Adaptive drone manipulation</title>
<style>
:root{font:16px/1.5 system-ui,sans-serif;color:#24332f;background:#f5f6f2}
*{box-sizing:border-box}body{margin:0}main{max-width:1150px;padding:2rem 1rem 4rem;margin:auto}
h1{font-size:2.25rem;line-height:1.15}h2{font-size:1.5rem}h3{margin:0;font-size:1.1rem}
a{color:#155c4b}nav,.reference{display:flex;align-items:center;gap:1rem;flex-wrap:wrap}
section{margin-top:2rem}article{margin:1rem 0;background:#fff;border:1px solid #dbe3dd;border-radius:.7rem;padding:1rem}
.meta{font-size:.9rem;color:#4b6258;margin:.25rem 0 .6rem}.scroll{overflow:auto}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}
td,th{padding:.45rem .6rem;text-align:left;white-space:nowrap;border-top:1px solid #e2e8e2}
thead th{background:#edf4ef;font-size:.875rem}audio{display:block;width:10rem;height:2.15rem;margin:.3rem 0}
td a,.reference a{font-size:.875rem}.sr-only{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}
</style></head><body><main>
<h1>Adaptive drone manipulation</h1>
<p>Compare the Explorer’s standard shared settings with adaptive endpoints for both drones. The Explorer and Manipulation checks use the standard recipes.</p>
<p>Standard roughness depths at 70 Hz are 0, 0.2, 0.4, 0.6 and 0.8. Standard noisiness levels are no added noise, then 36, 30, 24 and 18 dB HNR.</p>
<nav aria-label="Downloads"><a href="selectivity.csv" download>Selectivity scores</a>
<a href="measurements.csv" download>Measurements and recipes</a>
<a href="normalization.json" download>Normalization scales</a></nav>
<p>Score = target benefit − off-target penalty, with penalty weight 1. Both approaches share the scales fitted to the two standard drone batches at the 60 dB SPL model assumption. The penalty includes loudness.</p>
"""
    html += "".join(sections)
    html += ("<details><summary>Optimization and experimental constraints</summary>"
             "<p>Each endpoint starts from the original recipe. Two search rounds test gain compensation and bounded changes "
             "to the target with optional spectral compensation. The best measured low/high pair is selected jointly. "
             "Eligible pairs straddle their reference and have all six measurements. If no eligible pair is found, "
             "the report carries forward the original and flags its ordering. "
             "Roughness level 1 stays identical to the reference. Pulse depth is 0.25 and Noisiness 1 adds zero white noise. "
             "Audio files are listening MP3s. The model was evaluated on the corresponding PCM renders.</p></details></main></body></html>")
    atomic_write(output / "index.html", html.encode("utf-8"))

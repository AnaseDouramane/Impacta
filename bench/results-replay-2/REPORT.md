# Replay: the second round's changes, scored by the current code

Each row compares the previous code (the second round's, plus the autouse fix it found) with the current one, on the same 152 source bugs and real fixes, with the ground truth measured in the second round. Both selected on the same machine; selection times were measured while other benchmarks shared its two cores.

Run with `python -m impacta_bench replay results-heldout-2 --out results-replay-2`; the previous code's scores are in `results-replay-old`.

| Project | Changes | Caught before | Caught now | Same selection | Tests run before | Tests run now | Selection time (median) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| boltons | 21 | 21 | 21 | 21 | 7.0% | 7.0% | 0.55 s |
| cachetools | 28 | 28 | 28 | 23 | 20.4% | 19.7% | 0.60 s |
| cookiecutter | 22 | 22 | 22 | 22 | 25.5% | 25.5% | 0.59 s |
| csvkit | 28 | 28 | 28 | 24 | 24.5% | 24.5% | 0.39 s |
| jinja | 9 | 9 | 9 | 9 | 15.7% | 15.7% | 0.40 s |
| rich | 11 | 11 | 11 | 11 | 42.1% | 42.1% | 1.13 s |
| yamllint | 33 | 33 | 33 | 33 | 48.8% | 48.8% | 0.67 s |
| **all** | **152** | **152** | **152** | **143** | **27.5%** | **27.4%** | **0.57 s** |

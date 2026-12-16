# Chain: a map updated by every run, never rebuilt

For each held-out project, the last 20 first-parent commits, followed the way a developer works: the map is recorded once at the start; at each commit, the tests selected since the last run run with coverage and update the map. After each commit that changed source code, two bugs are put on its changed lines and checked against the full suite. testmon follows the same history with `pytest --testmon`. At the end, a map recorded from scratch is compared with the one updated all along.

Run with `python -m impacta_bench chain --set held-out --steps 20 --mutants 2 --seed 1`.

| Project | Commits | Full runs | Tests run per commit (median) | Bugs | Impacta caught | Impacta tests run | testmon caught | testmon tests run | Lines the fresh map has and the updated one lacks |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| boltons | 20 | 1 | 0.7% | 23 | 23 | 0.8% | 23/23 | 1.3% | 0 of 38,731 |
| cachetools | 20 | 0 | 0.0% | 5 | 5 | 5.5% | 5/5 | 8.5% | 7 of 40,700 |
| cookiecutter | 20 | 8 | 0.0% | 0 | 0 | - | - | - | 12 of 34,582 |
| csvkit | 20 | 0 | 1.8% | 10 | 10 | 4.2% | 10/10 | 7.7% | 0 of 80,117 |
| jinja | 20 | 6 | 0.0% | 4 | 4 | 8.5% | could not run | - | 3 of 650,452 |
| rich | 20 | 5 | 4.5% | 9 | 9 | 5.5% | 9/9 | 8.8% | 0 of 282,845 |
| yamllint | 20 | 5 | 1.7% | 7 | 7 | 21.1% | 7/7 | 62.4% | 0 of 167,910 |

Impacta caught 58 of 58 bugs (miss rate 0.0% to 6.2%, 95% confidence), running 5.5% of the tests on average. testmon caught 54 of the 54 it could run on, running 12.3%.

Where the fresh map has lines the updated one lacks: tests that run different lines from one run to the next (cachetools' random-replacement cache, an async test under trio on jinja), a file a cookiecutter test creates and deletes while it runs, and a module inside a zip archive (line 0). testmon could not run on jinja: it stops with an internal error on template files without an extension. cookiecutter's 20 commits changed no source file, so no bug was put there.

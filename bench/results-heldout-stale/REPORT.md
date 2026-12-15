# Impacta benchmark results

Generated 2026-12-15T18:24:50+00:00 with Impacta 0.1.0 on Python 3.13.18, code at `fce604259cb8`.

**Held-out repositories.** None of these projects was looked at while Impacta
was developed, and the code was frozen before this run: these numbers are the
estimate for projects Impacta has not seen.

**Older maps.** The coverage map was recorded 10 commits before the base, as when a map has not been rebuilt for a while.

50 real commits from 7 repositories, 137 injected bugs, 104 of which the full test suite detects (31 survived, 2 timed out). Only the detected bugs count: a selection cannot miss a bug no test catches.

## All repositories

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 102/104 (98.1%) | 35.0% | 13.3% | 37.7% | 7.7% |
| Impacta, imports only | 103/104 (99.0%) | 53.9% | 37.8% | 51.0% | 7.7% |
| pytest-testmon | 100/104 (96.2%) | 70.4% | 93.8% | 69.9% | 0.0% |
| pytest-picked | 65/104 (62.5%) | 6.6% | 2.5% | 5.2% | 0.0% |
| Filename match | 73/104 (70.2%) | 6.9% | 3.4% | 4.0% | 0.0% |
| Random, same size as Impacta | 67/104 (64.4%) | 35.0% | 13.3% | 34.0% | 0.0% |
| Run everything | 104/104 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

![tradeoff](tradeoff.png)

## How sure these numbers are

The miss rate interval is a Wilson 95% interval: with no misses, its upper end
is the highest miss rate still consistent with the data. The tests run interval
resamples whole commits, since bugs on one commit share a coverage map. Time to
first failure is the testing time until a failing test has run, as a share of
the full suite's time, in the order each strategy runs its tests.

| Strategy | Bugs missed | Miss rate, 95% interval | Tests run (mean), 95% interval | Time to first failure (median) |
| --- | ---: | ---: | ---: | ---: |
| Impacta | 2 | 0.5% to 6.7% | 35.0% (23.5% to 48.1%) | 0.2% |
| Impacta, imports only | 1 | 0.2% to 5.2% | 53.9% (41.0% to 66.7%) | 1.3% |
| pytest-testmon | 4 | 1.5% to 9.5% | 70.4% (58.7% to 80.8%) | 2.9% |
| pytest-picked | 39 | 28.8% to 47.1% | 6.6% (4.1% to 9.6%) | 0.3% |
| Filename match | 31 | 21.9% to 39.2% | 6.9% (4.5% to 9.6%) | 0.2% |
| Random, same size as Impacta | 37 | 27.0% to 45.1% | 35.0% (22.9% to 47.5%) | 1.6% |
| Run everything | 0 | 0.0% to 3.6% | 100.0% (100.0% to 100.0%) | 18.3% |

## Compared with other tools

pytest-testmon selects the tests whose recorded code changed, from a database
built at the commit's parent like Impacta's map. pytest-picked runs the test
files changed since the parent. Tests run is the mean share of the suite.
*Could not run* means the tool failed with an error of its own on every
commit of that repository; its misses there count against it in the totals.

| Repository | Impacta caught | tests run | pytest-testmon caught | tests run | pytest-picked caught | tests run |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| boltons | 13/13 | 7.7% | 13/13 | 36.0% | 13/13 | 13.6% |
| cachetools | 20/20 | 31.5% | 20/20 | 98.0% | 14/20 | 9.4% |
| cookiecutter | 14/14 | 27.8% | 14/14 | 70.2% | 5/14 | 6.5% |
| csvkit | 17/18 | 19.9% | 18/18 | 48.6% | 12/18 | 4.8% |
| jinja | 2/2 | 4.6% | could not run | - | 0/2 | 0.0% |
| rich | 10/11 | 61.5% | 9/11 | 48.8% | 3/11 | 3.2% |
| yamllint | 26/26 | 56.8% | 26/26 | 96.1% | 18/26 | 4.1% |

## Libraries and applications

Libraries are imported by other code; applications are programs people run,
with their own state (a database, files, a command line).

| Kind | Detected bugs | Impacta caught | Impacta tests run (mean / median) | testmon caught | Random caught | Filename caught |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| application | 58 | 57/58 | 38.3% / 13.3% | 58/58 | 38/58 | 44/58 |
| library | 46 | 45/46 | 30.8% / 14.9% | 42/46 | 29/46 | 29/46 |

## Single-line and multi-line changes

A multi-line mutant combines several single-line ones on different lines,
in different files where the commit allows.

| Mutant | Detected bugs | Impacta caught | Impacta tests run (mean / median) | testmon caught | Random caught | Filename caught |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| multi-line | 23 | 23/23 | 33.4% / 12.6% | 22/23 | 16/23 | 17/23 |
| single-line | 81 | 79/81 | 35.4% / 14.1% | 78/81 | 51/81 | 56/81 |

## Why Impacta missed

Impacta missed no injected bug that the full suite detects.

## Per repository

### boltons

Library, pinned at `d31d821d56c8`; 8 commits, 26 mutants (13 detected by the suite), about 501 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 13/13 (100.0%) | 7.7% | 3.8% | 2.6% | 0.0% |
| Impacta, imports only | 13/13 (100.0%) | 14.2% | 4.4% | 3.3% | 0.0% |
| pytest-testmon | 13/13 (100.0%) | 36.0% | 44.8% | 13.0% | 0.0% |
| pytest-picked | 13/13 (100.0%) | 13.6% | 4.0% | 3.1% | 0.0% |
| Filename match | 13/13 (100.0%) | 13.1% | 4.0% | 3.1% | 0.0% |
| Random, same size as Impacta | 5/13 (38.5%) | 7.7% | 3.8% | 5.6% | 0.0% |
| Run everything | 13/13 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

### cachetools

Library, pinned at `e1d6511a04d6`; 8 commits, 22 mutants (20 detected by the suite), about 480 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 20/20 (100.0%) | 31.5% | 17.0% | 42.0% | 0.0% |
| Impacta, imports only | 20/20 (100.0%) | 95.5% | 100.0% | 95.2% | 0.0% |
| pytest-testmon | 20/20 (100.0%) | 98.0% | 98.2% | 99.3% | 0.0% |
| pytest-picked | 14/20 (70.0%) | 9.4% | 9.8% | 17.7% | 0.0% |
| Filename match | 7/20 (35.0%) | 4.9% | 0.0% | 6.3% | 0.0% |
| Random, same size as Impacta | 13/20 (65.0%) | 31.5% | 17.0% | 31.1% | 0.0% |
| Run everything | 20/20 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

### cookiecutter

Application, pinned at `c88fbe921c97`; 8 commits, 18 mutants (14 detected by the suite), about 382 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 14/14 (100.0%) | 27.8% | 20.8% | 31.6% | 14.3% |
| Impacta, imports only | 14/14 (100.0%) | 48.9% | 34.3% | 48.6% | 14.3% |
| pytest-testmon | 14/14 (100.0%) | 70.2% | 68.8% | 80.4% | 0.0% |
| pytest-picked | 5/14 (35.7%) | 6.5% | 0.0% | 4.4% | 0.0% |
| Filename match | 8/14 (57.1%) | 6.5% | 2.6% | 7.0% | 0.0% |
| Random, same size as Impacta | 8/14 (57.1%) | 27.8% | 20.8% | 25.9% | 0.0% |
| Run everything | 14/14 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

### csvkit

Application, pinned at `43d09bf1f393`; 8 commits, 22 mutants (18 detected by the suite), about 356 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 17/18 (94.4%) | 19.9% | 7.2% | 16.8% | 0.0% |
| Impacta, imports only | 18/18 (100.0%) | 25.6% | 8.8% | 17.6% | 0.0% |
| pytest-testmon | 18/18 (100.0%) | 48.6% | 32.3% | 45.0% | 0.0% |
| pytest-picked | 12/18 (66.7%) | 4.8% | 4.0% | 0.4% | 0.0% |
| Filename match | 14/18 (77.8%) | 7.8% | 7.8% | 0.5% | 0.0% |
| Random, same size as Impacta | 8/18 (44.4%) | 19.9% | 7.2% | 18.0% | 0.0% |
| Run everything | 18/18 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

### jinja

Library, pinned at `5ef70112a1ff`; 2 commits, 5 mutants (2 detected by the suite), about 876 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 2/2 (100.0%) | 4.6% | 4.6% | 6.1% | 0.0% |
| Impacta, imports only | 2/2 (100.0%) | 99.8% | 99.8% | 99.8% | 0.0% |
| pytest-testmon | 0/2 (0.0%) | 0.0% | 0.0% | 0.0% | 0.0% |
| pytest-picked | 0/2 (0.0%) | 0.0% | 0.0% | 0.0% | 0.0% |
| Filename match | 0/2 (0.0%) | 0.0% | 0.0% | 0.0% | 0.0% |
| Random, same size as Impacta | 1/2 (50.0%) | 4.6% | 4.6% | 3.3% | 0.0% |
| Run everything | 2/2 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

### rich

Library, pinned at `3a109ccdffe5`; 8 commits, 18 mutants (11 detected by the suite), about 962 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 10/11 (90.9%) | 61.5% | 49.0% | 82.9% | 18.2% |
| Impacta, imports only | 11/11 (100.0%) | 100.0% | 100.0% | 100.0% | 18.2% |
| pytest-testmon | 9/11 (81.8%) | 48.8% | 48.0% | 77.9% | 0.0% |
| pytest-picked | 3/11 (27.3%) | 3.2% | 0.0% | 0.8% | 0.0% |
| Filename match | 9/11 (81.8%) | 6.9% | 4.7% | 6.8% | 0.0% |
| Random, same size as Impacta | 10/11 (90.9%) | 61.5% | 49.0% | 61.7% | 0.0% |
| Run everything | 11/11 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

### yamllint

Application, pinned at `96246fb0d5fb`; 8 commits, 26 mutants (26 detected by the suite), about 429 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 26/26 (100.0%) | 56.8% | 80.9% | 53.1% | 15.4% |
| Impacta, imports only | 25/26 (96.2%) | 41.1% | 35.8% | 40.7% | 15.4% |
| pytest-testmon | 26/26 (100.0%) | 96.1% | 95.9% | 89.2% | 0.0% |
| pytest-picked | 18/26 (69.2%) | 4.1% | 6.3% | 2.8% | 0.0% |
| Filename match | 22/26 (84.6%) | 5.5% | 6.3% | 2.7% | 0.0% |
| Random, same size as Impacta | 22/26 (84.6%) | 56.8% | 80.9% | 56.4% | 0.0% |
| Run everything | 26/26 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

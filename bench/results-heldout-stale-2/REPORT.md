# Impacta benchmark results

Generated 2026-12-15T20:36:24+00:00 with Impacta 0.1.0 on Python 3.13.18, code at `53a079d29ede`.

**Held-out repositories.** None of these projects was looked at while Impacta
was developed, and the code was frozen before this run: these numbers are the
estimate for projects Impacta has not seen.

**Older maps.** The coverage map was recorded 10 commits before the base, as when a map has not been rebuilt for a while.

50 real commits from 7 repositories, 137 injected bugs, 107 of which the full test suite detects (29 survived, 1 timed out). Only the detected bugs count: a selection cannot miss a bug no test catches.

## All repositories

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 107/107 (100.0%) | 34.5% | 19.8% | 36.7% | 7.5% |
| Impacta, imports only | 106/107 (99.1%) | 52.8% | 37.8% | 49.3% | 7.5% |
| pytest-testmon | 104/107 (97.2%) | 70.3% | 93.8% | 68.5% | 0.0% |
| pytest-picked | 68/107 (63.6%) | 7.0% | 2.5% | 5.6% | 0.0% |
| Filename match | 77/107 (72.0%) | 7.5% | 4.7% | 3.3% | 0.0% |
| Random, same size as Impacta | 69/107 (64.5%) | 34.5% | 19.8% | 34.1% | 0.0% |
| Run everything | 107/107 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

![tradeoff](tradeoff.png)

## How sure these numbers are

The miss rate interval is a Wilson 95% interval: with no misses, its upper end
is the highest miss rate still consistent with the data. The tests run interval
resamples whole commits, since bugs on one commit share a coverage map. Time to
first failure is the testing time until a failing test has run, as a share of
the full suite's time, in the order each strategy runs its tests.

| Strategy | Bugs missed | Miss rate, 95% interval | Tests run (mean), 95% interval | Time to first failure (median) |
| --- | ---: | ---: | ---: | ---: |
| Impacta | 0 | 0.0% to 3.5% | 34.5% (23.7% to 47.4%) | 0.8% |
| Impacta, imports only | 1 | 0.2% to 5.1% | 52.8% (40.3% to 65.6%) | 1.3% |
| pytest-testmon | 3 | 1.0% to 7.9% | 70.3% (58.6% to 80.8%) | 3.2% |
| pytest-picked | 39 | 27.9% to 45.9% | 7.0% (4.2% to 10.2%) | 0.4% |
| Filename match | 30 | 20.4% to 37.2% | 7.5% (4.8% to 10.4%) | 0.2% |
| Random, same size as Impacta | 38 | 27.1% to 44.9% | 34.5% (22.7% to 46.7%) | 1.4% |
| Run everything | 0 | 0.0% to 3.5% | 100.0% (100.0% to 100.0%) | 20.0% |

## Compared with other tools

pytest-testmon selects the tests whose recorded code changed, from a database
built at the commit's parent like Impacta's map. pytest-picked runs the test
files changed since the parent. Tests run is the mean share of the suite.
*Could not run* means the tool failed with an error of its own on every
commit of that repository; its misses there count against it in the totals.

| Repository | Impacta caught | tests run | pytest-testmon caught | tests run | pytest-picked caught | tests run |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| boltons | 16/16 | 12.8% | 16/16 | 38.6% | 16/16 | 14.8% |
| cachetools | 21/21 | 32.6% | 21/21 | 98.0% | 15/21 | 9.1% |
| cookiecutter | 14/14 | 29.2% | 14/14 | 70.2% | 5/14 | 6.5% |
| csvkit | 20/20 | 24.2% | 20/20 | 53.0% | 13/20 | 4.8% |
| jinja | 3/3 | 4.6% | could not run | - | 0/3 | 0.0% |
| rich | 8/8 | 62.6% | 8/8 | 50.0% | 2/8 | 4.4% |
| yamllint | 25/25 | 56.0% | 25/25 | 96.1% | 17/25 | 3.9% |

## Libraries and applications

Libraries are imported by other code; applications are programs people run,
with their own state (a database, files, a command line).

| Kind | Detected bugs | Impacta caught | Impacta tests run (mean / median) | testmon caught | Random caught | Filename caught |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| application | 59 | 59/59 | 38.9% / 15.5% | 59/59 | 40/59 | 46/59 |
| library | 48 | 48/48 | 29.2% / 19.8% | 45/48 | 29/48 | 31/48 |

## Single-line and multi-line changes

A multi-line mutant combines several single-line ones on different lines,
in different files where the commit allows.

| Mutant | Detected bugs | Impacta caught | Impacta tests run (mean / median) | testmon caught | Random caught | Filename caught |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| multi-line | 24 | 24/24 | 33.9% / 20.0% | 23/24 | 16/24 | 18/24 |
| single-line | 83 | 83/83 | 34.7% / 19.8% | 81/83 | 53/83 | 59/83 |

## Why Impacta missed

Impacta missed no injected bug that the full suite detects.

## Per repository

### boltons

Library, pinned at `d31d821d56c8`; 8 commits, 26 mutants (16 detected by the suite), about 501 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 16/16 (100.0%) | 12.8% | 13.5% | 4.4% | 0.0% |
| Impacta, imports only | 16/16 (100.0%) | 15.4% | 10.6% | 3.6% | 0.0% |
| pytest-testmon | 16/16 (100.0%) | 38.6% | 46.0% | 12.1% | 0.0% |
| pytest-picked | 16/16 (100.0%) | 14.8% | 10.4% | 3.5% | 0.0% |
| Filename match | 16/16 (100.0%) | 14.2% | 10.4% | 3.4% | 0.0% |
| Random, same size as Impacta | 5/16 (31.2%) | 12.8% | 13.5% | 10.7% | 0.0% |
| Run everything | 16/16 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

### cachetools

Library, pinned at `e1d6511a04d6`; 8 commits, 22 mutants (21 detected by the suite), about 480 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 21/21 (100.0%) | 32.6% | 22.5% | 47.6% | 0.0% |
| Impacta, imports only | 21/21 (100.0%) | 95.7% | 100.0% | 95.5% | 0.0% |
| pytest-testmon | 21/21 (100.0%) | 98.0% | 98.2% | 99.2% | 0.0% |
| pytest-picked | 15/21 (71.4%) | 9.1% | 9.8% | 19.2% | 0.0% |
| Filename match | 7/21 (33.3%) | 4.6% | 0.0% | 3.5% | 0.0% |
| Random, same size as Impacta | 15/21 (71.4%) | 32.6% | 22.5% | 34.1% | 0.0% |
| Run everything | 21/21 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

### cookiecutter

Application, pinned at `c88fbe921c97`; 8 commits, 18 mutants (14 detected by the suite), about 382 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 14/14 (100.0%) | 29.2% | 22.7% | 33.1% | 14.3% |
| Impacta, imports only | 14/14 (100.0%) | 48.9% | 34.3% | 49.5% | 14.3% |
| pytest-testmon | 14/14 (100.0%) | 70.2% | 68.8% | 80.2% | 0.0% |
| pytest-picked | 5/14 (35.7%) | 6.5% | 0.0% | 4.0% | 0.0% |
| Filename match | 8/14 (57.1%) | 6.5% | 2.6% | 6.8% | 0.0% |
| Random, same size as Impacta | 9/14 (64.3%) | 29.2% | 22.7% | 27.9% | 0.0% |
| Run everything | 14/14 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

### csvkit

Application, pinned at `43d09bf1f393`; 8 commits, 22 mutants (20 detected by the suite), about 356 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 20/20 (100.0%) | 24.2% | 7.2% | 20.4% | 0.0% |
| Impacta, imports only | 20/20 (100.0%) | 29.1% | 12.8% | 21.2% | 0.0% |
| pytest-testmon | 20/20 (100.0%) | 53.0% | 61.4% | 50.6% | 0.0% |
| pytest-picked | 13/20 (65.0%) | 4.8% | 4.0% | 0.4% | 0.0% |
| Filename match | 16/20 (80.0%) | 8.7% | 7.8% | 0.7% | 0.0% |
| Random, same size as Impacta | 9/20 (45.0%) | 24.2% | 7.2% | 23.2% | 0.0% |
| Run everything | 20/20 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

### jinja

Library, pinned at `5ef70112a1ff`; 2 commits, 5 mutants (3 detected by the suite), about 876 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 3/3 (100.0%) | 4.6% | 4.6% | 5.2% | 0.0% |
| Impacta, imports only | 3/3 (100.0%) | 99.8% | 99.8% | 99.9% | 0.0% |
| pytest-testmon | 0/3 (0.0%) | 0.0% | 0.0% | 0.0% | 0.0% |
| pytest-picked | 0/3 (0.0%) | 0.0% | 0.0% | 0.0% | 0.0% |
| Filename match | 0/3 (0.0%) | 0.0% | 0.0% | 0.0% | 0.0% |
| Random, same size as Impacta | 1/3 (33.3%) | 4.6% | 4.6% | 3.6% | 0.0% |
| Run everything | 3/3 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

### rich

Library, pinned at `3a109ccdffe5`; 8 commits, 18 mutants (8 detected by the suite), about 962 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 8/8 (100.0%) | 62.6% | 49.0% | 83.5% | 25.0% |
| Impacta, imports only | 8/8 (100.0%) | 100.0% | 100.0% | 100.0% | 25.0% |
| pytest-testmon | 8/8 (100.0%) | 50.0% | 47.7% | 85.4% | 0.0% |
| pytest-picked | 2/8 (25.0%) | 4.4% | 0.0% | 1.2% | 0.0% |
| Filename match | 8/8 (100.0%) | 9.3% | 6.2% | 5.9% | 0.0% |
| Random, same size as Impacta | 8/8 (100.0%) | 62.6% | 49.0% | 63.9% | 0.0% |
| Run everything | 8/8 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

### yamllint

Application, pinned at `96246fb0d5fb`; 8 commits, 26 mutants (25 detected by the suite), about 429 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 25/25 (100.0%) | 56.0% | 80.9% | 52.2% | 16.0% |
| Impacta, imports only | 24/25 (96.0%) | 41.3% | 35.8% | 39.7% | 16.0% |
| pytest-testmon | 25/25 (100.0%) | 96.1% | 95.9% | 89.5% | 0.0% |
| pytest-picked | 17/25 (68.0%) | 3.9% | 6.3% | 2.7% | 0.0% |
| Filename match | 22/25 (88.0%) | 5.6% | 6.3% | 2.7% | 0.0% |
| Random, same size as Impacta | 22/25 (88.0%) | 56.0% | 80.9% | 55.6% | 0.0% |
| Run everything | 25/25 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

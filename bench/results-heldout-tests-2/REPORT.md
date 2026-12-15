# Impacta benchmark results

Generated 2026-12-15T20:15:53+00:00 with Impacta 0.1.0 on Python 3.13.18, code at `53a079d29ede`.

**Held-out repositories.** None of these projects was looked at while Impacta
was developed, and the code was frozen before this run: these numbers are the
estimate for projects Impacta has not seen.

**Bugs in test code.** The mutants are in test code outside the tests: fixtures, helpers, `conftest.py`, setup methods; some delete a statement outright.

56 real commits from 7 repositories, 224 injected bugs, 154 of which the full test suite detects (70 survived, 0 timed out). Only the detected bugs count: a selection cannot miss a bug no test catches.

## All repositories

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 153/154 (99.4%) | 29.2% | 12.2% | 33.2% | 5.2% |
| Impacta, imports only | 154/154 (100.0%) | 80.6% | 98.3% | 79.6% | 5.2% |
| pytest-testmon | 128/154 (83.1%) | 34.8% | 22.2% | 38.9% | 0.0% |
| pytest-picked | 129/154 (83.8%) | 8.2% | 5.6% | 6.3% | 0.0% |
| Filename match | 20/154 (13.0%) | 5.5% | 1.8% | 3.4% | 0.0% |
| Random, same size as Impacta | 79/154 (51.3%) | 29.2% | 12.2% | 30.0% | 0.0% |
| Run everything | 154/154 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

![tradeoff](tradeoff.png)

## How sure these numbers are

The miss rate interval is a Wilson 95% interval: with no misses, its upper end
is the highest miss rate still consistent with the data. The tests run interval
resamples whole commits, since bugs on one commit share a coverage map. Time to
first failure is the testing time until a failing test has run, as a share of
the full suite's time, in the order each strategy runs its tests.

| Strategy | Bugs missed | Miss rate, 95% interval | Tests run (mean), 95% interval | Time to first failure (median) |
| --- | ---: | ---: | ---: | ---: |
| Impacta | 1 | 0.1% to 3.6% | 29.2% (20.9% to 37.9%) | 0.7% |
| Impacta, imports only | 0 | 0.0% to 2.4% | 80.6% (73.0% to 87.6%) | 13.7% |
| pytest-testmon | 26 | 11.8% to 23.6% | 34.8% (26.3% to 44.0%) | 0.7% |
| pytest-picked | 25 | 11.2% to 22.9% | 8.2% (6.7% to 9.8%) | 0.5% |
| Filename match | 134 | 80.8% to 91.4% | 5.5% (3.3% to 7.7%) | 0.4% |
| Random, same size as Impacta | 75 | 40.9% to 56.5% | 29.2% (20.8% to 38.6%) | 1.4% |
| Run everything | 0 | 0.0% to 2.4% | 100.0% (100.0% to 100.0%) | 40.6% |

## Compared with other tools

pytest-testmon selects the tests whose recorded code changed, from a database
built at the commit's parent like Impacta's map. pytest-picked runs the test
files changed since the parent. Tests run is the mean share of the suite.
*Could not run* means the tool failed with an error of its own on every
commit of that repository; its misses there count against it in the totals.

| Repository | Impacta caught | tests run | pytest-testmon caught | tests run | pytest-picked caught | tests run |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| boltons | 6/6 | 9.8% | 6/6 | 10.2% | 6/6 | 12.5% |
| cachetools | 25/25 | 14.0% | 25/25 | 69.3% | 20/25 | 10.5% |
| cookiecutter | 24/25 | 31.3% | 24/25 | 16.6% | 24/25 | 7.7% |
| csvkit | 28/28 | 46.4% | 28/28 | 54.3% | 18/28 | 6.3% |
| jinja | 23/23 | 10.8% | could not run | - | 23/23 | 6.0% |
| rich | 16/16 | 34.8% | 16/16 | 24.1% | 16/16 | 6.3% |
| yamllint | 31/31 | 38.9% | 29/31 | 40.1% | 22/31 | 10.5% |

## Libraries and applications

Libraries are imported by other code; applications are programs people run,
with their own state (a database, files, a command line).

| Kind | Detected bugs | Impacta caught | Impacta tests run (mean / median) | testmon caught | Random caught | Filename caught |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| application | 84 | 83/84 | 39.2% / 20.3% | 81/84 | 56/84 | 13/84 |
| library | 70 | 70/70 | 17.3% / 5.1% | 47/70 | 23/70 | 7/70 |

## Single-line and multi-line changes

A multi-line mutant combines several single-line ones on different lines,
in different files where the commit allows.

| Mutant | Detected bugs | Impacta caught | Impacta tests run (mean / median) | testmon caught | Random caught | Filename caught |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| single-line | 154 | 153/154 | 29.2% / 12.2% | 128/154 | 79/154 | 20/154 |

## Why Impacta missed

Impacta missed no injected bug that the full suite detects.

## Per repository

### boltons

Library, pinned at `d31d821d56c8`; 8 commits, 32 mutants (6 detected by the suite), about 519 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 6/6 (100.0%) | 9.8% | 12.9% | 2.3% | 0.0% |
| Impacta, imports only | 6/6 (100.0%) | 58.8% | 59.1% | 59.1% | 0.0% |
| pytest-testmon | 6/6 (100.0%) | 10.2% | 13.3% | 2.3% | 0.0% |
| pytest-picked | 6/6 (100.0%) | 12.5% | 17.1% | 9.5% | 0.0% |
| Filename match | 0/6 (0.0%) | 8.4% | 8.4% | 1.8% | 0.0% |
| Random, same size as Impacta | 0/6 (0.0%) | 9.8% | 12.9% | 7.8% | 0.0% |
| Run everything | 6/6 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

### cachetools

Library, pinned at `e1d6511a04d6`; 8 commits, 32 mutants (25 detected by the suite), about 500 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 25/25 (100.0%) | 14.0% | 6.1% | 22.7% | 0.0% |
| Impacta, imports only | 25/25 (100.0%) | 100.0% | 100.0% | 100.0% | 0.0% |
| pytest-testmon | 25/25 (100.0%) | 69.3% | 92.5% | 73.8% | 0.0% |
| pytest-picked | 20/25 (80.0%) | 10.5% | 11.7% | 14.8% | 0.0% |
| Filename match | 3/25 (12.0%) | 3.6% | 0.0% | 2.9% | 0.0% |
| Random, same size as Impacta | 11/25 (44.0%) | 14.0% | 6.1% | 13.3% | 0.0% |
| Run everything | 25/25 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

### cookiecutter

Application, pinned at `c88fbe921c97`; 8 commits, 32 mutants (25 detected by the suite), about 385 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 24/25 (96.0%) | 31.3% | 13.1% | 36.9% | 24.0% |
| Impacta, imports only | 25/25 (100.0%) | 68.4% | 78.2% | 70.5% | 24.0% |
| pytest-testmon | 24/25 (96.0%) | 16.6% | 18.3% | 24.6% | 0.0% |
| pytest-picked | 24/25 (96.0%) | 7.7% | 3.1% | 5.7% | 0.0% |
| Filename match | 1/25 (4.0%) | 6.5% | 1.2% | 7.1% | 0.0% |
| Random, same size as Impacta | 9/25 (36.0%) | 31.3% | 13.1% | 31.4% | 0.0% |
| Run everything | 25/25 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

### csvkit

Application, pinned at `43d09bf1f393`; 8 commits, 32 mutants (28 detected by the suite), about 362 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 28/28 (100.0%) | 46.4% | 46.2% | 50.7% | 0.0% |
| Impacta, imports only | 28/28 (100.0%) | 76.5% | 93.9% | 78.8% | 0.0% |
| pytest-testmon | 28/28 (100.0%) | 54.3% | 72.7% | 57.9% | 0.0% |
| pytest-picked | 18/28 (64.3%) | 6.3% | 4.9% | 0.6% | 0.0% |
| Filename match | 9/28 (32.1%) | 8.0% | 6.0% | 0.8% | 0.0% |
| Random, same size as Impacta | 24/28 (85.7%) | 46.4% | 46.2% | 46.6% | 0.0% |
| Run everything | 28/28 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

### jinja

Library, pinned at `5ef70112a1ff`; 8 commits, 32 mutants (23 detected by the suite), about 911 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 23/23 (100.0%) | 10.8% | 0.9% | 11.3% | 8.7% |
| Impacta, imports only | 23/23 (100.0%) | 99.9% | 99.8% | 100.0% | 8.7% |
| pytest-testmon | 0/23 (0.0%) | 0.0% | 0.0% | 0.0% | 0.0% |
| pytest-picked | 23/23 (100.0%) | 6.0% | 5.4% | 5.1% | 0.0% |
| Filename match | 2/23 (8.7%) | 4.3% | 0.0% | 3.8% | 0.0% |
| Random, same size as Impacta | 6/23 (26.1%) | 10.8% | 0.9% | 10.3% | 0.0% |
| Run everything | 23/23 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

### rich

Library, pinned at `3a109ccdffe5`; 8 commits, 32 mutants (16 detected by the suite), about 977 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 16/16 (100.0%) | 34.8% | 49.0% | 58.9% | 0.0% |
| Impacta, imports only | 16/16 (100.0%) | 94.1% | 100.0% | 94.3% | 0.0% |
| pytest-testmon | 16/16 (100.0%) | 24.1% | 23.2% | 47.6% | 0.0% |
| pytest-picked | 16/16 (100.0%) | 6.3% | 5.6% | 5.5% | 0.0% |
| Filename match | 2/16 (12.5%) | 7.1% | 5.7% | 7.7% | 0.0% |
| Random, same size as Impacta | 6/16 (37.5%) | 34.8% | 49.0% | 46.1% | 0.0% |
| Run everything | 16/16 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

### yamllint

Application, pinned at `96246fb0d5fb`; 8 commits, 32 mutants (31 detected by the suite), about 431 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 31/31 (100.0%) | 38.9% | 33.3% | 31.9% | 0.0% |
| Impacta, imports only | 31/31 (100.0%) | 61.4% | 58.8% | 52.3% | 0.0% |
| pytest-testmon | 29/31 (93.5%) | 40.1% | 24.9% | 36.4% | 0.0% |
| pytest-picked | 22/31 (71.0%) | 10.5% | 7.3% | 6.0% | 0.0% |
| Filename match | 3/31 (9.7%) | 3.2% | 1.9% | 1.1% | 0.0% |
| Random, same size as Impacta | 23/31 (74.2%) | 38.9% | 33.3% | 37.8% | 0.0% |
| Run everything | 31/31 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

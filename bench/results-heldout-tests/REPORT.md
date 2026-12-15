# Impacta benchmark results

Generated 2026-12-15T17:48:53+00:00 with Impacta 0.1.0 on Python 3.13.18, code at `fce604259cb8`.

**Held-out repositories.** None of these projects was looked at while Impacta
was developed, and the code was frozen before this run: these numbers are the
estimate for projects Impacta has not seen.

**Bugs in test code.** The mutants are in test code outside the tests: fixtures, helpers, `conftest.py`, setup methods; some delete a statement outright.

56 real commits from 7 repositories, 224 injected bugs, 147 of which the full test suite detects (77 survived, 0 timed out). Only the detected bugs count: a selection cannot miss a bug no test catches.

## All repositories

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 123/147 (83.7%) | 35.9% | 13.1% | 38.3% | 6.1% |
| Impacta, imports only | 145/147 (98.6%) | 78.5% | 98.3% | 76.7% | 6.1% |
| pytest-testmon | 115/147 (78.2%) | 36.1% | 21.3% | 38.5% | 0.0% |
| pytest-picked | 116/147 (78.9%) | 8.2% | 5.8% | 6.2% | 0.0% |
| Filename match | 18/147 (12.2%) | 5.4% | 1.7% | 3.7% | 0.0% |
| Random, same size as Impacta | 69/147 (46.9%) | 35.9% | 13.1% | 35.9% | 0.0% |
| Run everything | 147/147 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

![tradeoff](tradeoff.png)

## How sure these numbers are

The miss rate interval is a Wilson 95% interval: with no misses, its upper end
is the highest miss rate still consistent with the data. The tests run interval
resamples whole commits, since bugs on one commit share a coverage map. Time to
first failure is the testing time until a failing test has run, as a share of
the full suite's time, in the order each strategy runs its tests.

| Strategy | Bugs missed | Miss rate, 95% interval | Tests run (mean), 95% interval | Time to first failure (median) |
| --- | ---: | ---: | ---: | ---: |
| Impacta | 24 | 11.2% to 23.1% | 35.9% (26.1% to 46.4%) | 0.8% |
| Impacta, imports only | 2 | 0.4% to 4.8% | 78.5% (70.4% to 86.1%) | 10.7% |
| pytest-testmon | 32 | 15.9% to 29.1% | 36.1% (26.5% to 46.0%) | 0.9% |
| pytest-picked | 31 | 15.3% to 28.4% | 8.2% (6.6% to 9.9%) | 0.4% |
| Filename match | 129 | 81.5% to 92.1% | 5.4% (3.3% to 7.6%) | 0.6% |
| Random, same size as Impacta | 78 | 45.0% to 60.9% | 35.9% (26.1% to 46.7%) | 2.4% |
| Run everything | 0 | 0.0% to 2.5% | 100.0% (100.0% to 100.0%) | 40.7% |

## Compared with other tools

pytest-testmon selects the tests whose recorded code changed, from a database
built at the commit's parent like Impacta's map. pytest-picked runs the test
files changed since the parent. Tests run is the mean share of the suite.
*Could not run* means the tool failed with an error of its own on every
commit of that repository; its misses there count against it in the totals.

| Repository | Impacta caught | tests run | pytest-testmon caught | tests run | pytest-picked caught | tests run |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| boltons | 5/6 | 4.4% | 6/6 | 6.0% | 6/6 | 7.6% |
| cachetools | 10/25 | 9.0% | 25/25 | 77.6% | 22/25 | 12.4% |
| cookiecutter | 27/30 | 28.0% | 20/30 | 14.1% | 24/30 | 7.8% |
| csvkit | 25/25 | 61.1% | 25/25 | 53.2% | 18/25 | 9.1% |
| jinja | 20/20 | 17.9% | could not run | - | 20/20 | 4.9% |
| rich | 8/13 | 26.3% | 11/13 | 15.4% | 8/13 | 6.0% |
| yamllint | 28/28 | 70.1% | 28/28 | 49.1% | 18/28 | 7.3% |

## Libraries and applications

Libraries are imported by other code; applications are programs people run,
with their own state (a database, files, a command line).

| Kind | Detected bugs | Impacta caught | Impacta tests run (mean / median) | testmon caught | Random caught | Filename caught |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| application | 83 | 80/83 | 52.2% / 37.8% | 73/83 | 54/83 | 13/83 |
| library | 64 | 43/64 | 14.9% / 1.9% | 42/64 | 15/64 | 5/64 |

## Single-line and multi-line changes

A multi-line mutant combines several single-line ones on different lines,
in different files where the commit allows.

| Mutant | Detected bugs | Impacta caught | Impacta tests run (mean / median) | testmon caught | Random caught | Filename caught |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| single-line | 147 | 123/147 | 35.9% / 13.1% | 115/147 | 69/147 | 18/147 |

## Why Impacta missed

Impacta missed no injected bug that the full suite detects.

## Per repository

### boltons

Library, pinned at `d31d821d56c8`; 8 commits, 32 mutants (6 detected by the suite), about 519 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 5/6 (83.3%) | 4.4% | 0.3% | 14.8% | 0.0% |
| Impacta, imports only | 6/6 (100.0%) | 72.7% | 100.0% | 81.5% | 0.0% |
| pytest-testmon | 6/6 (100.0%) | 6.0% | 0.7% | 14.9% | 0.0% |
| pytest-picked | 6/6 (100.0%) | 7.6% | 4.5% | 17.9% | 0.0% |
| Filename match | 0/6 (0.0%) | 5.6% | 0.0% | 0.6% | 0.0% |
| Random, same size as Impacta | 1/6 (16.7%) | 4.4% | 0.3% | 18.7% | 0.0% |
| Run everything | 6/6 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

### cachetools

Library, pinned at `e1d6511a04d6`; 8 commits, 32 mutants (25 detected by the suite), about 500 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 10/25 (40.0%) | 9.0% | 1.2% | 13.8% | 0.0% |
| Impacta, imports only | 25/25 (100.0%) | 100.0% | 100.0% | 100.0% | 0.0% |
| pytest-testmon | 25/25 (100.0%) | 77.6% | 92.5% | 78.3% | 0.0% |
| pytest-picked | 22/25 (88.0%) | 12.4% | 12.2% | 14.4% | 0.0% |
| Filename match | 1/25 (4.0%) | 2.7% | 0.0% | 2.3% | 0.0% |
| Random, same size as Impacta | 5/25 (20.0%) | 9.0% | 1.2% | 7.4% | 0.0% |
| Run everything | 25/25 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

### cookiecutter

Application, pinned at `c88fbe921c97`; 8 commits, 32 mutants (30 detected by the suite), about 385 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 27/30 (90.0%) | 28.0% | 12.8% | 34.1% | 20.0% |
| Impacta, imports only | 30/30 (100.0%) | 68.3% | 75.7% | 70.7% | 20.0% |
| pytest-testmon | 20/30 (66.7%) | 14.1% | 14.2% | 20.1% | 0.0% |
| pytest-picked | 24/30 (80.0%) | 7.8% | 6.5% | 4.3% | 0.0% |
| Filename match | 1/30 (3.3%) | 7.2% | 3.9% | 7.8% | 0.0% |
| Random, same size as Impacta | 8/30 (26.7%) | 28.0% | 12.8% | 26.9% | 0.0% |
| Run everything | 30/30 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

### csvkit

Application, pinned at `43d09bf1f393`; 8 commits, 32 mutants (25 detected by the suite), about 362 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 25/25 (100.0%) | 61.1% | 86.1% | 60.5% | 0.0% |
| Impacta, imports only | 25/25 (100.0%) | 67.8% | 91.5% | 64.8% | 0.0% |
| pytest-testmon | 25/25 (100.0%) | 53.2% | 68.1% | 52.9% | 0.0% |
| pytest-picked | 18/25 (72.0%) | 9.1% | 9.3% | 0.7% | 0.0% |
| Filename match | 7/25 (28.0%) | 7.9% | 7.0% | 0.9% | 0.0% |
| Random, same size as Impacta | 23/25 (92.0%) | 61.1% | 86.1% | 60.9% | 0.0% |
| Run everything | 25/25 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

### jinja

Library, pinned at `5ef70112a1ff`; 8 commits, 32 mutants (20 detected by the suite), about 911 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 20/20 (100.0%) | 17.9% | 2.9% | 18.7% | 15.0% |
| Impacta, imports only | 20/20 (100.0%) | 99.9% | 100.0% | 100.0% | 15.0% |
| pytest-testmon | 0/20 (0.0%) | 0.0% | 0.0% | 0.0% | 0.0% |
| pytest-picked | 20/20 (100.0%) | 4.9% | 4.7% | 5.5% | 0.0% |
| Filename match | 2/20 (10.0%) | 5.3% | 0.0% | 4.7% | 0.0% |
| Random, same size as Impacta | 3/20 (15.0%) | 17.9% | 2.9% | 17.1% | 0.0% |
| Run everything | 20/20 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

### rich

Library, pinned at `3a109ccdffe5`; 8 commits, 32 mutants (13 detected by the suite), about 977 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 8/13 (61.5%) | 26.3% | 39.3% | 47.0% | 0.0% |
| Impacta, imports only | 11/13 (84.6%) | 78.6% | 100.0% | 78.6% | 0.0% |
| pytest-testmon | 11/13 (84.6%) | 15.4% | 9.4% | 36.1% | 0.0% |
| pytest-picked | 8/13 (61.5%) | 6.0% | 4.8% | 4.8% | 0.0% |
| Filename match | 2/13 (15.4%) | 5.5% | 4.1% | 7.4% | 0.0% |
| Random, same size as Impacta | 6/13 (46.2%) | 26.3% | 39.3% | 25.1% | 0.0% |
| Run everything | 13/13 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

### yamllint

Application, pinned at `96246fb0d5fb`; 8 commits, 32 mutants (28 detected by the suite), about 431 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 28/28 (100.0%) | 70.1% | 95.0% | 59.7% | 0.0% |
| Impacta, imports only | 28/28 (100.0%) | 65.9% | 78.4% | 54.2% | 0.0% |
| pytest-testmon | 28/28 (100.0%) | 49.1% | 76.6% | 43.3% | 0.0% |
| pytest-picked | 18/28 (64.3%) | 7.3% | 5.4% | 4.5% | 0.0% |
| Filename match | 5/28 (17.9%) | 3.5% | 1.9% | 1.1% | 0.0% |
| Random, same size as Impacta | 23/28 (82.1%) | 70.1% | 95.0% | 70.5% | 0.0% |
| Run everything | 28/28 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

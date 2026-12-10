# Impacta benchmark results

Generated 2026-12-10T12:02:18+00:00 with Impacta 0.1.0 on Python 3.13.18, code at `ef01336c42a5`.

**Held-out repositories.** None of these projects was looked at while Impacta
was developed, and the code was frozen before this run: these numbers are the
estimate for projects Impacta has not seen.

101 real commits from 7 repositories, 199 injected bugs, 146 of which the full test suite detects (51 survived, 2 timed out). Only the detected bugs count: a selection cannot miss a bug no test catches.

## All repositories

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 146/146 (100.0%) | 27.1% | 10.4% | 31.4% | 5.5% |
| Impacta, imports only | 142/146 (97.3%) | 55.3% | 37.8% | 52.2% | 5.5% |
| pytest-testmon | 138/146 (94.5%) | 29.3% | 14.7% | 32.3% | 0.0% |
| pytest-picked | 63/146 (43.2%) | 4.4% | 0.0% | 3.5% | 0.0% |
| Filename match | 103/146 (70.5%) | 7.2% | 4.8% | 5.0% | 0.0% |
| Random, same size as Impacta | 72/146 (49.3%) | 27.1% | 10.4% | 27.4% | 0.0% |
| Run everything | 146/146 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

![tradeoff](tradeoff.png)

## How sure these numbers are

The miss rate interval is a Wilson 95% interval: with no misses, its upper end
is the highest miss rate still consistent with the data. The tests run interval
resamples whole commits, since bugs on one commit share a coverage map. Time to
first failure is the testing time until a failing test has run, as a share of
the full suite's time, in the order each strategy runs its tests.

| Strategy | Bugs missed | Miss rate, 95% interval | Tests run (mean), 95% interval | Time to first failure (median) |
| --- | ---: | ---: | ---: | ---: |
| Impacta | 0 | 0.0% to 2.6% | 27.1% (18.8% to 36.3%) | 0.2% |
| Impacta, imports only | 4 | 1.1% to 6.8% | 55.3% (45.5% to 65.4%) | 1.1% |
| pytest-testmon | 8 | 2.8% to 10.4% | 29.3% (20.3% to 38.4%) | 0.7% |
| pytest-picked | 83 | 48.7% to 64.6% | 4.4% (2.5% to 6.4%) | 0.3% |
| Filename match | 43 | 22.7% to 37.3% | 7.2% (5.3% to 9.4%) | 0.3% |
| Random, same size as Impacta | 74 | 42.7% to 58.7% | 27.1% (18.3% to 36.8%) | 1.8% |
| Run everything | 0 | 0.0% to 2.6% | 100.0% (100.0% to 100.0%) | 38.0% |

## Injected bugs and real ones

A real fix undone puts a fix commit's source files back as they were before it,
keeping the tests the fix added: the bug someone actually wrote, and a test
written to catch it. Its size is the fix's, not one line.

| Bug | Detected bugs | Impacta caught | Impacta tests run (mean / median) | testmon caught | Random caught | Filename caught |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| injected | 104 | 104/104 | 31.7% / 12.7% | 102/104 | 65/104 | 75/104 |
| real fix undone | 42 | 42/42 | 15.7% / 4.2% | 36/42 | 7/42 | 28/42 |

## Compared with other tools

pytest-testmon selects the tests whose recorded code changed, from a database
built at the commit's parent like Impacta's map. pytest-picked runs the test
files changed since the parent. Tests run is the mean share of the suite.
*Could not run* means the tool failed with an error of its own on every
commit of that repository; its misses there count against it in the totals.

| Repository | Impacta caught | tests run | pytest-testmon caught | tests run | pytest-picked caught | tests run |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| boltons | 18/18 | 5.3% | 18/18 | 11.5% | 13/18 | 9.9% |
| cachetools | 27/27 | 18.7% | 27/27 | 38.1% | 14/27 | 7.0% |
| cookiecutter | 21/21 | 25.1% | 21/21 | 20.4% | 3/21 | 2.1% |
| csvkit | 26/26 | 20.0% | 26/26 | 24.3% | 12/26 | 3.3% |
| jinja | 8/8 | 17.1% | could not run | - | 0/8 | 0.0% |
| rich | 12/12 | 41.9% | 12/12 | 18.9% | 3/12 | 2.9% |
| yamllint | 34/34 | 49.0% | 34/34 | 51.7% | 18/34 | 3.1% |

## Libraries and applications

Libraries are imported by other code; applications are programs people run,
with their own state (a database, files, a command line).

| Kind | Detected bugs | Impacta caught | Impacta tests run (mean / median) | testmon caught | Random caught | Filename caught |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| application | 81 | 81/81 | 33.5% / 7.6% | 81/81 | 42/81 | 62/81 |
| library | 65 | 65/65 | 19.1% / 10.5% | 57/65 | 30/65 | 41/65 |

## Single-line and multi-line changes

A multi-line mutant combines several single-line ones on different lines,
in different files where the commit allows.

| Mutant | Detected bugs | Impacta caught | Impacta tests run (mean / median) | testmon caught | Random caught | Filename caught |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| multi-line | 24 | 24/24 | 31.2% / 12.7% | 23/24 | 17/24 | 18/24 |
| single-line | 80 | 80/80 | 31.8% / 12.7% | 79/80 | 48/80 | 57/80 |

## Why Impacta missed

Impacta missed no injected bug that the full suite detects.

## Per repository

### boltons

Library, pinned at `d31d821d56c8`; 16 commits, 34 mutants (18 detected by the suite), about 617 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 18/18 (100.0%) | 5.3% | 3.5% | 2.2% | 0.0% |
| Impacta, imports only | 18/18 (100.0%) | 13.5% | 4.4% | 3.5% | 0.0% |
| pytest-testmon | 18/18 (100.0%) | 11.5% | 3.7% | 2.9% | 0.0% |
| pytest-picked | 13/18 (72.2%) | 9.9% | 0.8% | 2.6% | 0.0% |
| Filename match | 18/18 (100.0%) | 11.7% | 4.0% | 3.0% | 0.0% |
| Random, same size as Impacta | 3/18 (16.7%) | 5.3% | 3.5% | 4.5% | 0.0% |
| Run everything | 18/18 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

### cachetools

Library, pinned at `e1d6511a04d6`; 15 commits, 30 mutants (27 detected by the suite), about 498 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 27/27 (100.0%) | 18.7% | 13.5% | 34.8% | 0.0% |
| Impacta, imports only | 27/27 (100.0%) | 96.7% | 100.0% | 96.5% | 0.0% |
| pytest-testmon | 27/27 (100.0%) | 38.1% | 25.9% | 54.4% | 0.0% |
| pytest-picked | 14/27 (51.9%) | 7.0% | 2.5% | 13.0% | 0.0% |
| Filename match | 11/27 (40.7%) | 7.1% | 0.0% | 11.6% | 0.0% |
| Random, same size as Impacta | 15/27 (55.6%) | 18.7% | 13.5% | 22.9% | 0.0% |
| Run everything | 27/27 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

### cookiecutter

Application, pinned at `c88fbe921c97`; 15 commits, 32 mutants (21 detected by the suite), about 385 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 21/21 (100.0%) | 25.1% | 21.3% | 28.3% | 9.5% |
| Impacta, imports only | 21/21 (100.0%) | 57.4% | 34.3% | 55.2% | 9.5% |
| pytest-testmon | 21/21 (100.0%) | 20.4% | 22.9% | 22.9% | 0.0% |
| pytest-picked | 3/21 (14.3%) | 2.1% | 0.0% | 1.5% | 0.0% |
| Filename match | 14/21 (66.7%) | 8.6% | 4.9% | 7.3% | 0.0% |
| Random, same size as Impacta | 10/21 (47.6%) | 25.1% | 21.3% | 24.2% | 0.0% |
| Run everything | 21/21 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

### csvkit

Application, pinned at `43d09bf1f393`; 14 commits, 30 mutants (26 detected by the suite), about 366 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 26/26 (100.0%) | 20.0% | 7.2% | 19.3% | 0.0% |
| Impacta, imports only | 26/26 (100.0%) | 27.2% | 8.8% | 20.3% | 0.0% |
| pytest-testmon | 26/26 (100.0%) | 24.3% | 8.0% | 20.0% | 0.0% |
| pytest-picked | 12/26 (46.2%) | 3.3% | 0.0% | 0.3% | 0.0% |
| Filename match | 19/26 (73.1%) | 7.0% | 7.8% | 0.6% | 0.0% |
| Random, same size as Impacta | 9/26 (34.6%) | 20.0% | 7.2% | 19.0% | 0.0% |
| Run everything | 26/26 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

### jinja

Library, pinned at `5ef70112a1ff`; 10 commits, 13 mutants (8 detected by the suite), about 911 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 8/8 (100.0%) | 17.1% | 4.6% | 19.4% | 0.0% |
| Impacta, imports only | 8/8 (100.0%) | 99.8% | 99.8% | 99.9% | 0.0% |
| pytest-testmon | 0/8 (0.0%) | 0.0% | 0.0% | 0.0% | 0.0% |
| pytest-picked | 0/8 (0.0%) | 0.0% | 0.0% | 0.0% | 0.0% |
| Filename match | 0/8 (0.0%) | 0.2% | 0.0% | 0.1% | 0.0% |
| Random, same size as Impacta | 3/8 (37.5%) | 17.1% | 4.6% | 16.7% | 0.0% |
| Run everything | 8/8 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

### rich

Library, pinned at `3a109ccdffe5`; 15 commits, 26 mutants (12 detected by the suite), about 981 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 12/12 (100.0%) | 41.9% | 44.1% | 62.4% | 16.7% |
| Impacta, imports only | 12/12 (100.0%) | 100.0% | 100.0% | 100.0% | 16.7% |
| pytest-testmon | 12/12 (100.0%) | 18.9% | 9.6% | 39.9% | 0.0% |
| pytest-picked | 3/12 (25.0%) | 2.9% | 0.0% | 0.7% | 0.0% |
| Filename match | 12/12 (100.0%) | 7.5% | 5.9% | 6.5% | 0.0% |
| Random, same size as Impacta | 9/12 (75.0%) | 41.9% | 44.1% | 42.1% | 0.0% |
| Run everything | 12/12 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

### yamllint

Application, pinned at `96246fb0d5fb`; 16 commits, 34 mutants (34 detected by the suite), about 431 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 34/34 (100.0%) | 49.0% | 74.0% | 47.3% | 11.8% |
| Impacta, imports only | 30/34 (88.2%) | 38.4% | 35.7% | 37.1% | 11.8% |
| pytest-testmon | 34/34 (100.0%) | 51.7% | 80.9% | 50.2% | 0.0% |
| pytest-picked | 18/34 (52.9%) | 3.1% | 2.1% | 2.1% | 0.0% |
| Filename match | 29/34 (85.3%) | 5.7% | 6.2% | 3.6% | 0.0% |
| Random, same size as Impacta | 23/34 (67.6%) | 49.0% | 74.0% | 48.9% | 0.0% |
| Run everything | 34/34 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

# Impacta benchmark results

Generated 2026-12-15T21:01:21+00:00 with Impacta 0.1.0 on Python 3.13.18, code at `53a079d29ede`.

**Held-out repositories.** None of these projects was looked at while Impacta
was developed, and the code was frozen before this run: these numbers are the
estimate for projects Impacta has not seen.

101 real commits from 7 repositories, 199 injected bugs, 152 of which the full test suite detects (46 survived, 1 timed out). Only the detected bugs count: a selection cannot miss a bug no test catches.

## All repositories

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 152/152 (100.0%) | 26.8% | 11.8% | 31.2% | 5.3% |
| Impacta, imports only | 148/152 (97.4%) | 54.7% | 37.8% | 51.1% | 5.3% |
| pytest-testmon | 143/152 (94.1%) | 29.1% | 16.0% | 32.2% | 0.0% |
| pytest-picked | 66/152 (43.4%) | 4.6% | 0.0% | 3.6% | 0.0% |
| Filename match | 107/152 (70.4%) | 7.5% | 4.9% | 4.7% | 0.0% |
| Random, same size as Impacta | 79/152 (52.0%) | 26.8% | 11.8% | 27.6% | 0.0% |
| Run everything | 152/152 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

![tradeoff](tradeoff.png)

## How sure these numbers are

The miss rate interval is a Wilson 95% interval: with no misses, its upper end
is the highest miss rate still consistent with the data. The tests run interval
resamples whole commits, since bugs on one commit share a coverage map. Time to
first failure is the testing time until a failing test has run, as a share of
the full suite's time, in the order each strategy runs its tests.

| Strategy | Bugs missed | Miss rate, 95% interval | Tests run (mean), 95% interval | Time to first failure (median) |
| --- | ---: | ---: | ---: | ---: |
| Impacta | 0 | 0.0% to 2.5% | 26.8% (18.6% to 35.7%) | 0.3% |
| Impacta, imports only | 4 | 1.0% to 6.6% | 54.7% (44.7% to 64.8%) | 1.9% |
| pytest-testmon | 9 | 3.1% to 10.9% | 29.1% (20.4% to 38.0%) | 0.4% |
| pytest-picked | 86 | 48.6% to 64.2% | 4.6% (2.5% to 7.0%) | 0.3% |
| Filename match | 45 | 22.9% to 37.3% | 7.5% (5.5% to 9.9%) | 0.3% |
| Random, same size as Impacta | 73 | 40.2% to 55.9% | 26.8% (18.6% to 35.9%) | 2.1% |
| Run everything | 0 | 0.0% to 2.5% | 100.0% (100.0% to 100.0%) | 39.5% |

## Injected bugs and real ones

A real fix undone puts a fix commit's source files back as they were before it,
keeping the tests the fix added: the bug someone actually wrote, and a test
written to catch it. Its size is the fix's, not one line.

| Bug | Detected bugs | Impacta caught | Impacta tests run (mean / median) | testmon caught | Random caught | Filename caught |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| injected | 110 | 110/110 | 31.1% / 15.0% | 107/110 | 72/110 | 79/110 |
| real fix undone | 42 | 42/42 | 15.7% / 4.2% | 36/42 | 7/42 | 28/42 |

## Compared with other tools

pytest-testmon selects the tests whose recorded code changed, from a database
built at the commit's parent like Impacta's map. pytest-picked runs the test
files changed since the parent. Tests run is the mean share of the suite.
*Could not run* means the tool failed with an error of its own on every
commit of that repository; its misses there count against it in the totals.

| Repository | Impacta caught | tests run | pytest-testmon caught | tests run | pytest-picked caught | tests run |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| boltons | 21/21 | 7.0% | 21/21 | 12.6% | 16/21 | 11.3% |
| cachetools | 28/28 | 19.1% | 28/28 | 37.5% | 15/28 | 6.8% |
| cookiecutter | 22/22 | 25.5% | 22/22 | 21.1% | 3/22 | 2.0% |
| csvkit | 28/28 | 23.1% | 28/28 | 26.7% | 13/28 | 3.5% |
| jinja | 9/9 | 15.7% | could not run | - | 0/9 | 0.0% |
| rich | 11/11 | 42.1% | 11/11 | 20.5% | 2/11 | 3.2% |
| yamllint | 33/33 | 48.1% | 33/33 | 50.7% | 17/33 | 3.0% |

## Libraries and applications

Libraries are imported by other code; applications are programs people run,
with their own state (a database, files, a command line).

| Kind | Detected bugs | Impacta caught | Impacta tests run (mean / median) | testmon caught | Random caught | Filename caught |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| application | 83 | 83/83 | 33.7% / 8.6% | 83/83 | 46/83 | 64/83 |
| library | 69 | 69/69 | 18.6% / 12.0% | 60/69 | 33/69 | 43/69 |

## Single-line and multi-line changes

A multi-line mutant combines several single-line ones on different lines,
in different files where the commit allows.

| Mutant | Detected bugs | Impacta caught | Impacta tests run (mean / median) | testmon caught | Random caught | Filename caught |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| multi-line | 26 | 26/26 | 31.0% / 18.6% | 25/26 | 17/26 | 19/26 |
| single-line | 84 | 84/84 | 31.1% / 15.0% | 82/84 | 55/84 | 60/84 |

## Why Impacta missed

Impacta missed no injected bug that the full suite detects.

## Per repository

### boltons

Library, pinned at `d31d821d56c8`; 16 commits, 34 mutants (21 detected by the suite), about 617 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 21/21 (100.0%) | 7.0% | 3.8% | 2.5% | 0.0% |
| Impacta, imports only | 21/21 (100.0%) | 14.5% | 4.4% | 3.4% | 0.0% |
| pytest-testmon | 21/21 (100.0%) | 12.6% | 4.2% | 2.9% | 0.0% |
| pytest-picked | 16/21 (76.2%) | 11.3% | 4.0% | 2.7% | 0.0% |
| Filename match | 21/21 (100.0%) | 12.8% | 4.0% | 3.0% | 0.0% |
| Random, same size as Impacta | 5/21 (23.8%) | 7.0% | 3.8% | 12.8% | 0.0% |
| Run everything | 21/21 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

### cachetools

Library, pinned at `e1d6511a04d6`; 15 commits, 30 mutants (28 detected by the suite), about 498 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 28/28 (100.0%) | 19.1% | 14.1% | 38.4% | 0.0% |
| Impacta, imports only | 28/28 (100.0%) | 96.8% | 100.0% | 96.6% | 0.0% |
| pytest-testmon | 28/28 (100.0%) | 37.5% | 23.8% | 57.0% | 0.0% |
| pytest-picked | 15/28 (53.6%) | 6.8% | 2.5% | 13.6% | 0.0% |
| Filename match | 11/28 (39.3%) | 6.8% | 0.0% | 10.7% | 0.0% |
| Random, same size as Impacta | 17/28 (60.7%) | 19.1% | 14.1% | 22.0% | 0.0% |
| Run everything | 28/28 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

### cookiecutter

Application, pinned at `c88fbe921c97`; 15 commits, 32 mutants (22 detected by the suite), about 385 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 22/22 (100.0%) | 25.5% | 21.3% | 30.2% | 9.1% |
| Impacta, imports only | 22/22 (100.0%) | 54.9% | 34.3% | 52.3% | 9.1% |
| pytest-testmon | 22/22 (100.0%) | 21.1% | 22.9% | 24.7% | 0.0% |
| pytest-picked | 3/22 (13.6%) | 2.0% | 0.0% | 1.3% | 0.0% |
| Filename match | 14/22 (63.6%) | 8.2% | 3.7% | 7.4% | 0.0% |
| Random, same size as Impacta | 12/22 (54.5%) | 25.5% | 21.3% | 24.3% | 0.0% |
| Run everything | 22/22 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

### csvkit

Application, pinned at `43d09bf1f393`; 14 commits, 30 mutants (28 detected by the suite), about 366 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 28/28 (100.0%) | 23.1% | 7.2% | 21.7% | 0.0% |
| Impacta, imports only | 28/28 (100.0%) | 29.5% | 12.8% | 22.6% | 0.0% |
| pytest-testmon | 28/28 (100.0%) | 26.7% | 8.0% | 22.3% | 0.0% |
| pytest-picked | 13/28 (46.4%) | 3.5% | 0.0% | 0.3% | 0.0% |
| Filename match | 21/28 (75.0%) | 7.8% | 7.8% | 0.7% | 0.0% |
| Random, same size as Impacta | 11/28 (39.3%) | 23.1% | 7.2% | 21.5% | 0.0% |
| Run everything | 28/28 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

### jinja

Library, pinned at `5ef70112a1ff`; 10 commits, 13 mutants (9 detected by the suite), about 911 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 9/9 (100.0%) | 15.7% | 4.6% | 17.5% | 0.0% |
| Impacta, imports only | 9/9 (100.0%) | 99.8% | 99.8% | 99.9% | 0.0% |
| pytest-testmon | 0/9 (0.0%) | 0.0% | 0.0% | 0.0% | 0.0% |
| pytest-picked | 0/9 (0.0%) | 0.0% | 0.0% | 0.0% | 0.0% |
| Filename match | 0/9 (0.0%) | 0.2% | 0.0% | 0.1% | 0.0% |
| Random, same size as Impacta | 3/9 (33.3%) | 15.7% | 4.6% | 15.3% | 0.0% |
| Run everything | 9/9 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

### rich

Library, pinned at `3a109ccdffe5`; 15 commits, 26 mutants (11 detected by the suite), about 981 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 11/11 (100.0%) | 42.1% | 49.0% | 61.0% | 18.2% |
| Impacta, imports only | 11/11 (100.0%) | 100.0% | 100.0% | 100.0% | 18.2% |
| pytest-testmon | 11/11 (100.0%) | 20.5% | 10.6% | 43.4% | 0.0% |
| pytest-picked | 2/11 (18.2%) | 3.2% | 0.0% | 0.9% | 0.0% |
| Filename match | 11/11 (100.0%) | 8.1% | 6.1% | 4.6% | 0.0% |
| Random, same size as Impacta | 8/11 (72.7%) | 42.1% | 49.0% | 40.7% | 0.0% |
| Run everything | 11/11 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

### yamllint

Application, pinned at `96246fb0d5fb`; 16 commits, 34 mutants (33 detected by the suite), about 431 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 33/33 (100.0%) | 48.1% | 68.5% | 45.7% | 12.1% |
| Impacta, imports only | 29/33 (87.9%) | 38.4% | 35.7% | 36.5% | 12.1% |
| pytest-testmon | 33/33 (100.0%) | 50.7% | 80.9% | 48.3% | 0.0% |
| pytest-picked | 17/33 (51.5%) | 3.0% | 1.9% | 1.9% | 0.0% |
| Filename match | 29/33 (87.9%) | 5.7% | 6.3% | 3.6% | 0.0% |
| Random, same size as Impacta | 23/33 (69.7%) | 48.1% | 68.5% | 48.0% | 0.0% |
| Run everything | 33/33 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

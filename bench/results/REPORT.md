# Impacta benchmark results

Generated 2026-12-10T11:17:50+00:00 with Impacta 0.1.0 on Python 3.13.18, code at `ef01336c42a5`.

**Development set.** Impacta's rules were improved by studying misses on these
projects, so these numbers are optimistic; see the held-out results.

56 real commits from 8 repositories, 165 injected bugs, 141 of which the full test suite detects (24 survived, 0 timed out). Only the detected bugs count: a selection cannot miss a bug no test catches.

## All repositories

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 141/141 (100.0%) | 26.1% | 8.3% | 30.5% | 0.7% |
| Impacta, imports only | 141/141 (100.0%) | 91.3% | 100.0% | 95.6% | 0.7% |
| pytest-testmon | 140/141 (99.3%) | 50.0% | 51.4% | 60.7% | 0.0% |
| pytest-picked | 122/141 (86.5%) | 24.3% | 13.3% | 30.6% | 0.0% |
| Filename match | 91/141 (64.5%) | 27.6% | 17.6% | 39.7% | 0.0% |
| Random, same size as Impacta | 73/141 (51.8%) | 26.1% | 8.3% | 26.2% | 0.0% |
| Run everything | 141/141 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

![tradeoff](tradeoff.png)

## How sure these numbers are

The miss rate interval is a Wilson 95% interval: with no misses, its upper end
is the highest miss rate still consistent with the data. The tests run interval
resamples whole commits, since bugs on one commit share a coverage map. Time to
first failure is the testing time until a failing test has run, as a share of
the full suite's time, in the order each strategy runs its tests.

| Strategy | Bugs missed | Miss rate, 95% interval | Tests run (mean), 95% interval | Time to first failure (median) |
| --- | ---: | ---: | ---: | ---: |
| Impacta | 0 | 0.0% to 2.7% | 26.1% (17.6% to 35.7%) | - |
| Impacta, imports only | 0 | 0.0% to 2.7% | 91.3% (84.5% to 97.3%) | - |
| pytest-testmon | 1 | 0.1% to 3.9% | 50.0% (41.2% to 58.5%) | - |
| pytest-picked | 19 | 8.8% to 20.1% | 24.3% (16.4% to 32.9%) | - |
| Filename match | 50 | 28.0% to 43.6% | 27.6% (19.4% to 37.1%) | - |
| Random, same size as Impacta | 68 | 40.1% to 56.4% | 26.1% (17.2% to 36.3%) | - |
| Run everything | 0 | 0.0% to 2.7% | 100.0% (100.0% to 100.0%) | - |

## Compared with other tools

pytest-testmon selects the tests whose recorded code changed, from a database
built at the commit's parent like Impacta's map. pytest-picked runs the test
files changed since the parent. Tests run is the mean share of the suite.

| Repository | Impacta caught | tests run | pytest-testmon caught | tests run | pytest-picked caught | tests run |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| click | 24/24 | 33.1% | 23/24 | 34.6% | 18/24 | 10.5% |
| flask | 1/1 | 100.0% | 1/1 | 87.9% | 1/1 | 5.3% |
| humanize | 29/29 | 11.0% | 29/29 | 36.6% | 24/29 | 25.9% |
| llm | 12/12 | 16.0% | 12/12 | 43.7% | 11/12 | 3.6% |
| marshmallow | 16/16 | 56.3% | 16/16 | 64.1% | 13/16 | 19.7% |
| more-itertools | 27/27 | 0.9% | 27/27 | 65.5% | 23/27 | 63.0% |
| sqlite-utils | 32/32 | 42.3% | 32/32 | 54.7% | 32/32 | 11.1% |

## Libraries and applications

Libraries are imported by other code; applications are programs people run,
with their own state (a database, files, a command line).

| Kind | Detected bugs | Impacta caught | Impacta tests run (mean / median) | testmon caught | Random caught | Filename caught |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| application | 44 | 44/44 | 35.1% / 41.0% | 44/44 | 29/44 | 16/44 |
| library | 97 | 97/97 | 22.1% / 5.3% | 96/97 | 44/97 | 75/97 |

## Single-line and multi-line changes

A multi-line mutant combines several single-line ones on different lines,
in different files where the commit allows.

| Mutant | Detected bugs | Impacta caught | Impacta tests run (mean / median) | testmon caught | Random caught | Filename caught |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| multi-line | 32 | 32/32 | 23.0% / 7.2% | 32/32 | 17/32 | 23/32 |
| single-line | 109 | 109/109 | 27.1% / 9.2% | 108/109 | 56/109 | 68/109 |

## Why Impacta missed

Impacta missed no injected bug that the full suite detects.

## Per repository

### click

Library, pinned at `08b803cf32ce`; 10 commits, 29 mutants (24 detected by the suite), about 1633 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 24/24 (100.0%) | 33.1% | 16.3% | 37.4% | 0.0% |
| Impacta, imports only | 24/24 (100.0%) | 100.0% | 100.0% | 100.0% | 0.0% |
| pytest-testmon | 23/24 (95.8%) | 34.6% | 21.2% | 32.1% | 0.0% |
| pytest-picked | 18/24 (75.0%) | 10.5% | 3.6% | 12.8% | 0.0% |
| Filename match | 10/24 (41.7%) | 4.0% | 3.2% | 4.9% | 0.0% |
| Random, same size as Impacta | 13/24 (54.2%) | 33.1% | 16.3% | 32.7% | 0.0% |
| Run everything | 24/24 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

### flask

Library, pinned at `49943b5a9441`; 1 commits, 4 mutants (1 detected by the suite), about 494 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 1/1 (100.0%) | 100.0% | 100.0% | 100.0% | 0.0% |
| Impacta, imports only | 1/1 (100.0%) | 100.0% | 100.0% | 100.0% | 0.0% |
| pytest-testmon | 1/1 (100.0%) | 87.9% | 87.9% | 95.6% | 0.0% |
| pytest-picked | 1/1 (100.0%) | 5.3% | 5.3% | 5.1% | 0.0% |
| Filename match | 0/1 (0.0%) | 3.0% | 3.0% | 2.2% | 0.0% |
| Random, same size as Impacta | 1/1 (100.0%) | 100.0% | 100.0% | 100.0% | 0.0% |
| Run everything | 1/1 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

### humanize

Library, pinned at `74f1c4ab6438`; 10 commits, 31 mutants (29 detected by the suite), about 866 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 29/29 (100.0%) | 11.0% | 8.3% | 16.2% | 0.0% |
| Impacta, imports only | 29/29 (100.0%) | 100.0% | 100.0% | 100.0% | 0.0% |
| pytest-testmon | 29/29 (100.0%) | 36.6% | 29.0% | 47.7% | 0.0% |
| pytest-picked | 24/29 (82.8%) | 25.9% | 28.8% | 32.5% | 0.0% |
| Filename match | 29/29 (100.0%) | 40.5% | 45.6% | 49.2% | 0.0% |
| Random, same size as Impacta | 16/29 (55.2%) | 11.0% | 8.3% | 11.1% | 0.0% |
| Run everything | 29/29 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

### itsdangerous

Library, pinned at `672971d66a2e`; 0 commits, 0 mutants (0 detected by the suite), about 0 tests.

No usable mutants: the sampled commits changed no testable logic.

### llm

Application, pinned at `9badf01f5469`; 5 commits, 13 mutants (12 detected by the suite), about 1598 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 12/12 (100.0%) | 16.0% | 1.8% | 25.3% | 0.0% |
| Impacta, imports only | 12/12 (100.0%) | 65.5% | 84.7% | 70.4% | 0.0% |
| pytest-testmon | 12/12 (100.0%) | 43.7% | 45.7% | 69.8% | 0.0% |
| pytest-picked | 11/12 (91.7%) | 3.6% | 3.4% | 9.8% | 0.0% |
| Filename match | 1/12 (8.3%) | 9.2% | 10.1% | 8.8% | 0.0% |
| Random, same size as Impacta | 4/12 (33.3%) | 16.0% | 1.8% | 16.0% | 0.0% |
| Run everything | 12/12 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

### marshmallow

Library, pinned at `567dfde1763c`; 10 commits, 24 mutants (16 detected by the suite), about 1192 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 16/16 (100.0%) | 56.3% | 76.8% | 61.6% | 6.2% |
| Impacta, imports only | 16/16 (100.0%) | 100.0% | 100.0% | 100.0% | 6.2% |
| pytest-testmon | 16/16 (100.0%) | 64.1% | 74.6% | 75.3% | 0.0% |
| pytest-picked | 13/16 (81.2%) | 19.7% | 21.1% | 19.5% | 0.0% |
| Filename match | 9/16 (56.2%) | 8.3% | 9.1% | 8.7% | 0.0% |
| Random, same size as Impacta | 14/16 (87.5%) | 56.3% | 76.8% | 56.6% | 0.0% |
| Run everything | 16/16 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

### more-itertools

Library, pinned at `a6df84dc0cc1`; 10 commits, 30 mutants (27 detected by the suite), about 705 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 27/27 (100.0%) | 0.9% | 0.9% | 9.7% | 0.0% |
| Impacta, imports only | 27/27 (100.0%) | 100.0% | 100.0% | 100.0% | 0.0% |
| pytest-testmon | 27/27 (100.0%) | 65.5% | 82.5% | 81.2% | 0.0% |
| pytest-picked | 23/27 (85.2%) | 63.0% | 81.4% | 77.5% | 0.0% |
| Filename match | 27/27 (100.0%) | 66.5% | 81.4% | 80.7% | 0.0% |
| Random, same size as Impacta | 0/27 (0.0%) | 0.9% | 0.9% | 0.4% | 0.0% |
| Run everything | 27/27 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

### sqlite-utils

Application, pinned at `ced72c7bd160`; 10 commits, 34 mutants (32 detected by the suite), about 1627 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta | 32/32 (100.0%) | 42.3% | 41.6% | 40.1% | 0.0% |
| Impacta, imports only | 32/32 (100.0%) | 74.8% | 95.1% | 91.7% | 0.0% |
| pytest-testmon | 32/32 (100.0%) | 54.7% | 63.4% | 64.8% | 0.0% |
| pytest-picked | 32/32 (100.0%) | 11.1% | 12.9% | 16.7% | 0.0% |
| Filename match | 15/32 (46.9%) | 18.3% | 26.6% | 50.7% | 0.0% |
| Random, same size as Impacta | 25/32 (78.1%) | 42.3% | 41.6% | 42.9% | 0.0% |
| Run everything | 32/32 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

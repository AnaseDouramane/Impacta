# Impacta benchmark results

Generated 2026-12-07T20:44:06+00:00 with Impacta 0.1.0 on Python 3.13.18.

56 real commits from 8 repositories, 165 injected bugs, 140 of which the full test suite detects (25 survived, 0 timed out). Only the detected bugs count: a selection cannot miss a bug no test catches.

## All repositories

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta (coverage + imports) | 140/140 (100.0%) | 50.4% | 43.7% | 60.1% | 2.9% |
| Impacta, imports only | 140/140 (100.0%) | 91.3% | 100.0% | 95.8% | 2.9% |
| Filename match | 91/140 (65.0%) | 27.8% | 18.1% | 39.9% | 0.0% |
| Random, same size as Impacta | 104/140 (74.3%) | 50.4% | 43.7% | 50.1% | 0.0% |
| Run everything | 140/140 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

![tradeoff](tradeoff.png)

## Libraries and applications

Libraries are imported by other code; applications are programs people run,
with their own state (a database, files, a command line).

| Kind | Detected bugs | Impacta caught | Impacta tests run (mean / median) | Random caught | Filename caught |
| --- | ---: | ---: | ---: | ---: | ---: |
| application | 44 | 44/44 | 38.4% / 43.2% | 32/44 | 16/44 |
| library | 96 | 96/96 | 55.8% / 53.0% | 72/96 | 75/96 |

## Single-line and multi-line changes

A multi-line mutant combines several single-line ones on different lines,
in different files where the commit allows.

| Mutant | Detected bugs | Impacta caught | Impacta tests run (mean / median) | Random caught | Filename caught |
| --- | ---: | ---: | ---: | ---: | ---: |
| multi-line | 32 | 32/32 | 45.0% / 43.5% | 23/32 | 23/32 |
| single-line | 108 | 108/108 | 52.0% / 43.8% | 81/108 | 68/108 |

## Why Impacta missed

Impacta missed no injected bug that the full suite detects.

## Per repository

### click

Library, pinned at `08b803cf32ce`; 10 commits, 29 mutants (23 detected by the suite), about 1657 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta (coverage + imports) | 23/23 (100.0%) | 47.9% | 19.2% | 45.5% | 0.0% |
| Impacta, imports only | 23/23 (100.0%) | 100.0% | 100.0% | 100.0% | 0.0% |
| Filename match | 10/23 (43.5%) | 4.0% | 3.2% | 4.2% | 0.0% |
| Random, same size as Impacta | 14/23 (60.9%) | 47.9% | 19.2% | 47.6% | 0.0% |
| Run everything | 23/23 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

### flask

Library, pinned at `49943b5a9441`; 1 commits, 4 mutants (1 detected by the suite), about 494 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta (coverage + imports) | 1/1 (100.0%) | 100.0% | 100.0% | 100.0% | 0.0% |
| Impacta, imports only | 1/1 (100.0%) | 100.0% | 100.0% | 100.0% | 0.0% |
| Filename match | 0/1 (0.0%) | 3.0% | 3.0% | 3.1% | 0.0% |
| Random, same size as Impacta | 1/1 (100.0%) | 100.0% | 100.0% | 100.0% | 0.0% |
| Run everything | 1/1 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

### humanize

Library, pinned at `74f1c4ab6438`; 10 commits, 31 mutants (29 detected by the suite), about 866 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta (coverage + imports) | 29/29 (100.0%) | 37.7% | 33.3% | 48.8% | 0.0% |
| Impacta, imports only | 29/29 (100.0%) | 100.0% | 100.0% | 100.0% | 0.0% |
| Filename match | 29/29 (100.0%) | 40.5% | 45.6% | 49.1% | 0.0% |
| Random, same size as Impacta | 21/29 (72.4%) | 37.7% | 33.3% | 37.7% | 0.0% |
| Run everything | 29/29 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

### itsdangerous

Library, pinned at `672971d66a2e`; 0 commits, 0 mutants (0 detected by the suite), about 0 tests.

No usable mutants: the sampled commits changed no testable logic.

### llm

Application, pinned at `9badf01f5469`; 5 commits, 13 mutants (12 detected by the suite), about 1598 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta (coverage + imports) | 12/12 (100.0%) | 19.4% | 6.9% | 35.3% | 0.0% |
| Impacta, imports only | 12/12 (100.0%) | 65.5% | 84.7% | 70.8% | 0.0% |
| Filename match | 1/12 (8.3%) | 9.2% | 10.1% | 9.3% | 0.0% |
| Random, same size as Impacta | 5/12 (41.7%) | 19.4% | 6.9% | 18.9% | 0.0% |
| Run everything | 12/12 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

### marshmallow

Library, pinned at `567dfde1763c`; 10 commits, 24 mutants (16 detected by the suite), about 1192 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta (coverage + imports) | 16/16 (100.0%) | 62.8% | 66.6% | 65.3% | 25.0% |
| Impacta, imports only | 16/16 (100.0%) | 100.0% | 100.0% | 100.0% | 25.0% |
| Filename match | 9/16 (56.2%) | 8.3% | 9.1% | 8.4% | 0.0% |
| Random, same size as Impacta | 14/16 (87.5%) | 62.8% | 66.6% | 62.9% | 0.0% |
| Run everything | 16/16 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

### more-itertools

Library, pinned at `a6df84dc0cc1`; 10 commits, 30 mutants (27 detected by the suite), about 705 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta (coverage + imports) | 27/27 (100.0%) | 76.4% | 81.4% | 85.6% | 0.0% |
| Impacta, imports only | 27/27 (100.0%) | 100.0% | 100.0% | 100.0% | 0.0% |
| Filename match | 27/27 (100.0%) | 66.5% | 81.4% | 80.9% | 0.0% |
| Random, same size as Impacta | 22/27 (81.5%) | 76.4% | 81.4% | 75.3% | 0.0% |
| Run everything | 27/27 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

### sqlite-utils

Application, pinned at `ced72c7bd160`; 10 commits, 34 mutants (32 detected by the suite), about 1627 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta (coverage + imports) | 32/32 (100.0%) | 45.5% | 43.7% | 64.8% | 0.0% |
| Impacta, imports only | 32/32 (100.0%) | 74.8% | 95.1% | 92.4% | 0.0% |
| Filename match | 15/32 (46.9%) | 18.3% | 26.6% | 51.1% | 0.0% |
| Random, same size as Impacta | 27/32 (84.4%) | 45.5% | 43.7% | 45.8% | 0.0% |
| Run everything | 32/32 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

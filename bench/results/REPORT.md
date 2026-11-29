# Impacta benchmark results

Generated 2026-11-29T20:04:39+00:00 with Impacta 0.0.1 on Python 3.13.18.

16 real commits from 3 repositories, 35 injected bugs, 28 of which the full test suite detects (7 survived, 0 timed out). Only the detected bugs count: a selection cannot miss a bug no test catches.

## All repositories

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta (coverage + imports) | 28/28 (100.0%) | 47.6% | 28.8% | 48.5% | 7.1% |
| Impacta, imports only | 28/28 (100.0%) | 100.0% | 100.0% | 100.0% | 7.1% |
| Filename match | 22/28 (78.6%) | 22.0% | 9.9% | 22.2% | 0.0% |
| Random, same size as Impacta | 22/28 (78.6%) | 47.6% | 28.8% | 48.3% | 0.0% |
| Run everything | 28/28 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

![tradeoff](tradeoff.png)

## Why Impacta missed

Impacta missed no injected bug that the full suite detects.

## Per repository

### click

Pinned at `08b803cf32ce`; 8 commits, 16 mutants (10 detected by the suite), about 1657 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta (coverage + imports) | 10/10 (100.0%) | 33.6% | 21.4% | 34.2% | 0.0% |
| Impacta, imports only | 10/10 (100.0%) | 100.0% | 100.0% | 100.0% | 0.0% |
| Filename match | 4/10 (40.0%) | 3.5% | 1.6% | 2.4% | 0.0% |
| Random, same size as Impacta | 6/10 (60.0%) | 33.6% | 21.4% | 36.2% | 0.0% |
| Run everything | 10/10 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

### humanize

Pinned at `74f1c4ab6438`; 8 commits, 19 mutants (18 detected by the suite), about 866 tests.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) | Test time (mean) | Full suite |
| --- | ---: | ---: | ---: | ---: | ---: |
| Impacta (coverage + imports) | 18/18 (100.0%) | 55.4% | 34.1% | 56.4% | 11.1% |
| Impacta, imports only | 18/18 (100.0%) | 100.0% | 100.0% | 100.0% | 11.1% |
| Filename match | 18/18 (100.0%) | 32.3% | 30.1% | 33.2% | 0.0% |
| Random, same size as Impacta | 16/18 (88.9%) | 55.4% | 34.1% | 55.1% | 0.0% |
| Run everything | 18/18 (100.0%) | 100.0% | 100.0% | 100.0% | 100.0% |

### itsdangerous

Pinned at `672971d66a2e`; 0 commits, 0 mutants (0 detected by the suite), about 0 tests.

No usable mutants: the sampled commits changed no testable logic.

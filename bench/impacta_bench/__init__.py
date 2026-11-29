"""Benchmark harness for Impacta.

Replays real commits from open-source projects, injects bugs into the lines
each commit changed, and measures how many tests Impacta selects and whether
the selection still catches the bug.
"""

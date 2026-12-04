# LLM-Assisted Static Analyzer Warning Triage

A small research-engineering project that runs `cppcheck` on a real C codebase, filters to security-relevant warnings, and asks an LLM to classify each as a true positive or false positive with a root cause and fix suggestion. The pipeline is deliberately built so that **no accuracy number is produced until a human fills in ground-truth labels** — the report generator refuses to run otherwise.

**Status:** the LLM triage run is complete (41/41 warnings classified). Manual ground-truth verification is **in progress**; accuracy is not yet reported.
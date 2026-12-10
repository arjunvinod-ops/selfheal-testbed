# Experiment report

Source: `results/full-ollama`  
Assumptions: manual review = 15 min (baseline), manual fix after escalation = 30 min

## Per-arm summary

| arm | n | correct (95% CI) | gate-passed | false-pos | escalated | reuse | median MTTR (min) | macro P / R / F1 (category) | mean tokens | mean LLM s |
|---|---|---|---|---|---|---|---|---|---|---|
| baseline | 150 | 52.0% (44%-60%) | 61.3% | 15.2% | 38.7% | 0.0% | 19.5 | 0.43 / 0.52 / 0.45 | 3566 | 174.1 |
| proposed | 150 | 46.7% (39%-55%) | 54.7% | 14.6% | 45.3% | 46.0% | 8.0 | 0.59 / 0.63 / 0.57 | 7959 | 361.7 |
| proposed_single | 150 | 48.0% (40%-56%) | 53.3% | 10.0% | 46.7% | 44.7% | 7.9 | 0.57 / 0.58 / 0.53 | 7909 | 348.9 |

## MTTR breakdown (median seconds)

| arm | detect | diagnose | validate | attempts (mean) |
|---|---|---|---|---|
| baseline | 33 | 165.0 | 47 | 1.00 |
| proposed | 33 | 361.3 | 47 | 1.99 |
| proposed_single | 33 | 341.7 | 47 | 1.99 |

## Correct remediation by fault class

| class | baseline | proposed | proposed_single |
|---|---|---|---|
| dependency | 24/30 | 21/30 | 24/30 |
| configuration | 24/30 | 15/30 | 15/30 |
| code | 13/33 | 18/33 | 19/33 |
| test_environment | 8/24 | 10/24 | 8/24 |
| deployment | 9/33 | 6/33 | 6/33 |

## Hypothesis tests

H1 (MTTR) and H2 (accuracy):

### proposed vs baseline (n = 150 paired episodes)

- MTTR median 8.0 vs 19.5 min; median paired difference -13.5 min (95% bootstrap CI -14.5 to -9.0)
- Wilcoxon signed-rank: W = 3300.0, p = 9.31e-06, rank-biserial r = -0.417 (negative = proposed faster)
- Correct remediation: 46.7% vs 52.0%; discordant pairs proposed-only=18, baseline-only=26; exact McNemar p = 0.2912, odds ratio = 0.70
- False-positive rate (of gate-passed): 12/82 vs 14/92

H3 (false positives, multi-signal vs single-signal gate):

### proposed vs proposed_single (n = 150 paired episodes)

- MTTR median 8.0 vs 7.9 min; median paired difference +0.1 min (95% bootstrap CI -0.0 to +0.1)
- Wilcoxon signed-rank: W = 5216.0, p = 0.4022, rank-biserial r = +0.079 (negative = proposed faster)
- Correct remediation: 46.7% vs 48.0%; discordant pairs proposed-only=4, proposed_single-only=6; exact McNemar p = 0.7539, odds ratio = 0.69
- False-positive rate (of gate-passed): 12/82 vs 8/80

## Experience reuse over replications (proposed)

| rep | reuse rate | correct |
|---|---|---|
| 1 | 26% | 42% |
| 2 | 56% | 48% |
| 3 | 56% | 50% |

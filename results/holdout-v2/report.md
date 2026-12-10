# Experiment report

Source: `results\holdout-v2`  
Assumptions: manual review = 15 min (baseline), manual fix after escalation = 30 min

## Per-arm summary

| arm | n | correct (95% CI) | gate-passed | false-pos | escalated | reuse | median MTTR (min) | macro P / R / F1 (category) | mean tokens | mean LLM s |
|---|---|---|---|---|---|---|---|---|---|---|
| baseline | 30 | 20.0% (10%-37%) | 46.7% | 57.1% | 53.3% | 0.0% | 49.0 | 0.40 / 0.50 / 0.39 | 3614 | 214.3 |
| proposed | 30 | 40.0% (25%-58%) | 60.0% | 33.3% | 40.0% | 40.0% | 6.6 | 0.41 / 0.50 / 0.40 | 7105 | 5207.6 |
| proposed_single | 30 | 40.0% (25%-58%) | 60.0% | 33.3% | 40.0% | 40.0% | 5.3 | 0.41 / 0.50 / 0.40 | 6802 | 321.8 |

## MTTR breakdown (median seconds)

| arm | detect | diagnose | validate | attempts (mean) |
|---|---|---|---|---|
| baseline | 35 | 177.7 | 51 | 1.00 |
| proposed | 35 | 291.4 | 56 | 1.87 |
| proposed_single | 35 | 218.3 | 55 | 1.80 |

## Correct remediation by fault class

| class | baseline | proposed | proposed_single |
|---|---|---|---|
| dependency | 0/6 | 3/6 | 3/6 |
| configuration | 0/6 | 0/6 | 0/6 |
| code | 0/6 | 3/6 | 3/6 |
| test_environment | 3/6 | 3/6 | 3/6 |
| deployment | 3/6 | 3/6 | 3/6 |

## Hypothesis tests

H1 (MTTR) and H2 (accuracy):

### proposed vs baseline (n = 30 paired episodes)

- MTTR median 6.6 vs 49.0 min; median paired difference -13.2 min (95% bootstrap CI -14.7 to -9.4)
- Wilcoxon signed-rank: W = 55.0, p = 9.903e-05, rank-biserial r = -0.763 (negative = proposed faster)
- Correct remediation: 40.0% vs 20.0%; discordant pairs proposed-only=6, baseline-only=0; exact McNemar p = 0.03125, odds ratio = 13.00
- False-positive rate (of gate-passed): 6/18 vs 8/14

H3 (false positives, multi-signal vs single-signal gate):

### proposed vs proposed_single (n = 30 paired episodes)

- MTTR median 6.6 vs 5.3 min; median paired difference +0.2 min (95% bootstrap CI -1.2 to +1.7)
- Wilcoxon signed-rank: W = 194.0, p = 0.44, rank-biserial r = +0.166 (negative = proposed faster)
- Correct remediation: 40.0% vs 40.0%; no discordant pairs (McNemar n/a)
- False-positive rate (of gate-passed): 6/18 vs 6/18

## Experience reuse over replications (proposed)

| rep | reuse rate | correct |
|---|---|---|
| 1 | 0% | 40% |
| 2 | 60% | 40% |
| 3 | 60% | 40% |


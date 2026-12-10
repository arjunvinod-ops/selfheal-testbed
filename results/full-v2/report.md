# Experiment report

Source: `results\full-v2`  
Assumptions: manual review = 15 min (baseline), manual fix after escalation = 30 min

## Per-arm summary

| arm | n | correct (95% CI) | gate-passed | false-pos | escalated | reuse | median MTTR (min) | macro P / R / F1 (category) | mean tokens | mean LLM s |
|---|---|---|---|---|---|---|---|---|---|---|
| baseline | 149 | 54.4% (46%-62%) | 64.4% | 15.6% | 35.6% | 0.0% | 19.4 | 0.43 / 0.51 / 0.44 | 3577 | 174.6 |
| proposed | 149 | 51.7% (44%-60%) | 63.1% | 18.1% | 36.9% | 44.3% | 5.4 | 0.43 / 0.52 / 0.46 | 6802 | 303.1 |
| proposed_single | 149 | 50.3% (42%-58%) | 65.8% | 23.5% | 34.2% | 47.0% | 4.9 | 0.45 / 0.55 / 0.49 | 6534 | 283.4 |

## MTTR breakdown (median seconds)

| arm | detect | diagnose | validate | attempts (mean) |
|---|---|---|---|---|
| baseline | 33 | 165.1 | 47 | 1.00 |
| proposed | 33 | 233.2 | 48 | 1.81 |
| proposed_single | 33 | 206.4 | 48 | 1.73 |

## Correct remediation by fault class

| class | baseline | proposed | proposed_single |
|---|---|---|---|
| dependency | 24/30 | 21/30 | 24/30 |
| configuration | 24/29 | 18/29 | 18/29 |
| code | 12/33 | 20/33 | 21/33 |
| test_environment | 9/24 | 6/24 | 6/24 |
| deployment | 12/33 | 12/33 | 6/33 |

## Hypothesis tests

H1 (MTTR) and H2 (accuracy):

### proposed vs baseline (n = 149 paired episodes)

- MTTR median 5.4 vs 19.4 min; median paired difference -14.5 min (95% bootstrap CI -14.8 to -13.9)
- Wilcoxon signed-rank: W = 2337.0, p = 7.274e-10, rank-biserial r = -0.582 (negative = proposed faster)
- Correct remediation: 51.7% vs 54.4%; discordant pairs proposed-only=17, baseline-only=21; exact McNemar p = 0.6271, odds ratio = 0.81
- False-positive rate (of gate-passed): 17/94 vs 15/96

H3 (false positives, multi-signal vs single-signal gate):

### proposed vs proposed_single (n = 149 paired episodes)

- MTTR median 5.4 vs 4.9 min; median paired difference +0.1 min (95% bootstrap CI -0.0 to +0.5)
- Wilcoxon signed-rank: W = 4501.0, p = 0.03949, rank-biserial r = +0.194 (negative = proposed faster)
- Correct remediation: 51.7% vs 50.3%; discordant pairs proposed-only=6, proposed_single-only=4; exact McNemar p = 0.7539, odds ratio = 1.44
- False-positive rate (of gate-passed): 17/94 vs 23/98

## Experience reuse over replications (proposed)

| rep | reuse rate | correct |
|---|---|---|
| 1 | 6% | 50% |
| 2 | 62% | 52% |
| 3 | 65% | 53% |


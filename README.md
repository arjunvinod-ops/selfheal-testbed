# selfheal-testbed

**The test app for an MSc research project on self-healing CI/CD pipelines.**

Project: *Self-Learning CI/CD Failure Adaptation via LLM-Based Experience Transfer and Automated Execution Validation*.
Arjun Vinod, MSc Cloud Computing, National College of Ireland.

---

## 1. What is the project about?

Most software teams use a **CI/CD pipeline**, here GitHub Actions. Every time code is pushed, the pipeline
automatically **builds** the app, **tests** it and **deploys** it. When a step fails, an engineer normally
has to read the error log, find the cause and fix it by hand.

The research project built a tool that tries to do this by itself:

1. It notices that the pipeline failed and reads the error log.
2. It asks an **AI model (LLM)** what went wrong and how to fix it.
3. It **pushes the fix and runs the pipeline again**, for real, here on GitHub Actions.
4. It checks the result with **six strict checks**: build OK, all tests ran and passed, deploy healthy,
   clean exit codes, no skipped tests, no workaround tricks.
5. It **remembers fixes that worked** and reuses them as hints when a similar failure happens again.

It was compared with a normal approach, where the AI only *suggests* a fix and an engineer reviews it.

```
 push ─▶ pipeline fails ─▶ read log ─▶ AI suggests fix ─▶ run pipeline again ─▶ 6 checks
                                ▲                                                  │
                                └──── reuse similar past fixes ◀── pass: save fix ─┘
                                                                   fail: retry (max 3), then a human
```

## 2. What is this repository?

This repository is the **"patient"**: a small, working Python web service that the tool deliberately
**breaks** and then tries to **repair**. It is not the tool itself.

| Path | What it is |
|---|---|
| `app/` | A tiny inventory web service: `server.py` (HTTP API), `inventory.py` (prices and tax), `config.py` (loads settings), `deploy.py` (starts the service and checks `/health`) |
| `config/app.yaml` | The service's settings: port, health path, tax rate, currency |
| `tests/` | Unit tests for the service |
| `requirements.txt` | Python libraries the service needs |
| `.github/workflows/ci.yml` | The pipeline: **build → test → deploy** |

### The pipeline (`ci.yml`)

It runs on every push to any branch and has three jobs, each one waiting for the previous one:

| Job | What it does |
|---|---|
| **build** | Installs the libraries, compiles the code, checks the config file is valid |
| **test** | Runs all unit tests with `pytest` |
| **deploy** | Starts the service and checks that `/health` answers `ok` |

On `main` all three jobs pass. That is the healthy starting point.

### The many `sh/...` branches

These were created **automatically during the experiments**. Each one is either a broken version of this
app (one fault injected) or one of the tool's attempts to fix it, for example:

- `sh/full-v2/fault/DEP-01/r1`: fault `DEP-01`, repeat 1, broken on purpose
- `sh/full-v2/proposed/DEP-01/r1/a1`: the tool's 1st repair attempt (`a1`) for that fault. `baseline` and
  `proposed_single` branches are the attempts of the two methods it was compared with.

Their pipeline runs are in the **Actions** tab, so every failure and every fix in the experiments can be
looked at there. You can ignore these branches; `main` is the clean app.

### What kinds of faults were injected?

60 faults in five groups, each one a realistic mistake:

| Group | Example |
|---|---|
| Dependency | a package version that does not exist, a misspelt package name |
| Configuration | broken YAML indentation, a required setting removed |
| Code | a syntax error, a broken import, a rounding bug |
| Test environment | tests run from the wrong folder, a test path that does not exist |
| Deployment | the health check targets the wrong port, the deploy job skips installing libraries |

---

## 3. Run the test app yourself

You need **Python 3.12 or newer** (https://www.python.org/downloads/) and **Git**
(https://git-scm.com/downloads).

```bash
git clone https://github.com/arjunvinod-ops/selfheal-testbed.git
cd selfheal-testbed
python -m pip install -r requirements.txt
```

Then do the same three steps as the pipeline:

```bash
python -m app.config          # build: check the config file
python -m pytest -q tests     # test: all tests should pass
python -m app.deploy          # deploy: start the service and check /health
```

On macOS/Linux you may need `python3` instead of `python`.

To see the pipeline itself run, **fork** this repository on GitHub, push any small change, and open the
**Actions** tab.

---

## 4. Where is the self-healing tool?

The tool's code (fault injection, AI diagnosis, the six-check gate, the experience memory and the
analysis) is kept separately from this test app. How it works and the full results are described in the
research report.

**Results in short** (60 faults, 3 repeats, Ollama `qwen2.5-coder:7b`):
- **Faster:** the median repair time was about **5 minutes**, against about **19 minutes** for the normal approach.
- **Accuracy:** about the same overall. The tool was better on code faults.
- **Reuse:** about **44%** of repairs reused a past fix.

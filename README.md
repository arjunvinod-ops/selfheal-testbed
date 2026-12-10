# selfheal-cicd

**A tool that fixes broken CI/CD pipelines by itself and learns from each fix.**

MSc Cloud Computing research project, National College of Ireland.
Author: Arjun Vinod (25188950). Supervisor: Yasantha Samarawickrama.
Report title: *Self-Learning CI/CD Failure Adaptation via LLM-Based Experience Transfer and Automated Execution Validation*.

---

## 1. What is this, in plain words?

Software teams use a **CI/CD pipeline** (here: GitHub Actions). Every time code is pushed, the pipeline
automatically **builds** the app, **tests** it and **deploys** it. When one of these steps fails, an engineer
normally has to read the error log, find the cause and fix it by hand. That takes time.

This project tries to do that work automatically:

1. **Notice** that the pipeline failed and read the error log.
2. **Ask an AI model (an LLM)** what went wrong and how to fix it.
3. **Try the fix for real**: push it and run the pipeline again on GitHub.
4. **Check the result** with six strict checks (the "validation gate"). For example: did all tests run and pass?
   Did the deploy work? Did the AI cheat, e.g. by skipping tests?
5. **Remember fixes that worked** in an "experience repository". Next time a similar failure happens,
   the stored fix is given to the AI as a hint.

It is compared with a normal approach (the **RAG baseline**): the AI only *suggests* a fix from a fixed
list of old incidents, an engineer reviews it, and nothing is learnt.

```
 push code ─▶ pipeline fails ─▶ read the log ─▶ AI suggests a fix ─▶ run pipeline again ─▶ 6 checks
                                      ▲                                                     │
                                      │                       pass ──▶ save the fix ("experience")
                     reuse similar past fixes ◀───────────────┘
                                                              fail ──▶ tell the AI why, try again (max 3)
                                                                       still failing ──▶ hand to a human
```

### What does it work on?

Not a real company's code. It uses a **small test app** (the *testbed*, in `testbed/`) with its own
build → test → deploy pipeline. The project deliberately **breaks** that app in 60 different ways
(the *faults*, in `faults/catalog.yaml`), for example a misspelt package name or a wrong config value,
and then lets the tool try to repair each one.

The 60 faults are in five groups: dependency, configuration, code, test environment, and deployment.

---

## 2. What is in this folder?

| Folder / file | What it is |
|---|---|
| `selfheal/` | The tool itself (Python code) |
| `testbed/` | The small test app and its GitHub Actions pipeline (`.github/workflows/ci.yml`) |
| `faults/catalog.yaml` | The list of 60 ways to break the test app, and how to check a fix is really correct |
| `tests/` | Automatic tests for the tool (86 tests) |
| `config.yaml` | Settings: which AI model, how many retries, etc. |
| `.env.example` | Template for your secret keys (you copy it to `.env`) |
| `results/` | Output of the experiments. The three runs used in the report are included (see section 10) |

The most important code files:

| File | Job |
|---|---|
| `selfheal/__main__.py` | The commands you type (`heal`, `experiment`, `analyze`, ...) |
| `selfheal/capture.py` | Reads the failed pipeline's log and pulls out the error |
| `selfheal/llm/` | Talks to the AI model: Gemini (online), Ollama (on your laptop), or a fake "mock" model for testing |
| `selfheal/experience.py` | The memory of past fixes, and the baseline's list of old incidents |
| `selfheal/validator.py` | The six-check validation gate |
| `selfheal/arms.py` | The proposed method and the baseline method |
| `selfheal/runners/github.py` | Pushes code to GitHub and downloads the pipeline logs |
| `selfheal/runners/local.py` | A pretend pipeline that runs on your own computer (for testing, no GitHub needed) |
| `selfheal/analysis.py` | Turns the results into tables and statistics |
| `selfheal/cloud.py` | Optional AWS mode (see section 7) |

---

## 3. What you need before you start

| Thing | Needed for | Notes |
|---|---|---|
| **Windows, macOS or Linux** | everything | The commands below are written for **Windows PowerShell**. On macOS/Linux see the notes under each step. |
| **Python 3.12 or newer** | everything | Get it from https://www.python.org/downloads/ . Tick *"Add Python to PATH"* when installing. Developed on Python 3.14. |
| **Git** | everything | https://git-scm.com/downloads |
| A **GitHub account** | real runs | Free is fine. |
| **An AI model**: a free Gemini key *or* Ollama | real runs | Gemini: https://aistudio.google.com/apikey . Ollama (runs on your own computer, no key): https://ollama.com |
| An AWS account | only section 7 | Optional. Most people can skip it. |

Check Python and Git are installed:

```powershell
python --version
```

```powershell
git --version
```

---

## 4. Install (about 5 minutes)

Open PowerShell **in this folder** (the one that contains this README), then run these one at a time.

**Step 1.** Make a private Python environment for the project:

```powershell
python -m venv .venv
```

**Step 2.** Install the libraries it needs:

```powershell
.venv\Scripts\python -m pip install -r requirements.txt
```

**Step 3.** Check everything installed correctly by running the project's own tests. You should see
`86 passed` at the end:

```powershell
.venv\Scripts\python -m pytest
```

> **macOS / Linux:** use `python3 -m venv .venv`, and write `.venv/bin/python` wherever this guide says
> `.venv\Scripts\python`.

---

## 5. Quick try: no accounts, no keys (about 1 minute)

You can see the whole idea working **on your own computer** before setting up GitHub or an AI model.
This uses the pretend pipeline (`--runner local`) and the fake AI (`--llm mock`):

```powershell
.venv\Scripts\python -m selfheal --runner local --llm mock heal --fault DEP-01 --arms proposed,baseline --tag try-it
```

What happens:
1. The test app is copied and **broken** with fault `DEP-01` (a package version that does not exist).
2. The pretend pipeline runs and **fails**.
3. Both methods (`proposed` and `baseline`) try to fix it.
4. A summary is printed for each one. Look for `"resolved": true` and `"correct": true`.

To see the list of all 60 faults you can try:

```powershell
.venv\Scripts\python -m selfheal faults
```

> The mock AI only knows a few simple errors, so it is **only for checking the tool runs**.
> Its results mean nothing and must not be reported.

---

## 6. Real runs on GitHub Actions

This is how the experiments in the report were done: real pipelines on GitHub and a real AI model.

### 6.1 Create a test repository on GitHub

1. On GitHub, click **New repository**. Name it e.g. `selfheal-testbed`.
2. Make it **Public** (public repos get free Actions minutes) and **empty** (no README).

The tool pushes the test app into it by itself. You don't upload anything.

### 6.2 Create a GitHub token

The tool needs permission to push to that one repository and read its pipeline results.

1. GitHub → your picture → **Settings** → **Developer settings** → **Personal access tokens** → **Fine-grained tokens** → **Generate new token**.
2. **Repository access:** *Only select repositories* → pick your test repo.
3. **Permissions:** Contents = *Read and write*, Actions = *Read*, Workflows = *Read and write*.
   (Workflows is needed because some faults change the pipeline file.)
4. Generate it and copy it. You will only see it once.

### 6.3 Choose an AI model

**Option A: Gemini (online, fast).** Get a free key at https://aistudio.google.com/apikey .

**Option B: Ollama (on your own computer, free, no key, slower).** Install Ollama, then:

```powershell
ollama pull qwen2.5-coder:7b
```

```powershell
ollama pull nomic-embed-text
```

With Ollama, add `--llm ollama` straight after `selfheal` in every command below.
The experiments in the report used Ollama.

### 6.4 Put your keys in the `.env` file

Copy the template:

```powershell
Copy-Item .env.example .env
```

Open `.env` in a text editor (e.g. Notepad) and fill in:

```
GEMINI_API_KEY=       <- your Gemini key (leave empty if you use Ollama)
GITHUB_TOKEN=         <- the token from 6.2
GITHUB_REPO=          <- your-github-name/selfheal-testbed
```

> **Keep `.env` secret.** Never share it, upload it or show it on screen. It is already listed in
> `.gitignore`, so Git will not commit it.

### 6.5 Check the setup

Each command below should finish without errors. Run them in order.

1. Can it reach the AI model and GitHub?

   ```powershell
   .venv\Scripts\python -m selfheal check
   ```

2. Does the **unbroken** test app pass its pipeline on GitHub? (about 1–2 minutes)

   ```powershell
   .venv\Scripts\python -m selfheal clean-run
   ```

You can watch the pipelines run in your test repo's **Actions** tab on GitHub.

### 6.6 Fix one broken pipeline

```powershell
.venv\Scripts\python -m selfheal heal --fault DEP-01 --arms proposed,baseline --tag first-try
```

This breaks the app with `DEP-01`, waits for GitHub to report the failure, then lets each method try to
fix it. It takes about 3–10 minutes, mostly waiting for GitHub and the AI.

Everything is saved in `results/first-try/`:

- `episodes.jsonl`: one line per attempt, with the result.
- `ledger.jsonl`: the full detail, including every prompt, AI answer, check result and code change.

### 6.7 Run the full experiment

This runs **every fault** through **all three methods**. The `--reps 3` option repeats each one 3 times.

```powershell
.venv\Scripts\python -m selfheal experiment --reps 3 --tag my-run
```

> **This takes a long time** (many hours) and uses many GitHub Actions minutes. Try a few faults first:
> `--faults DEP-01,CFG-02,CODE-01 --reps 1`.

The three methods ("arms") are:

| Arm | What it is |
|---|---|
| `proposed` | This project's method: AI fix + real re-run + 6 checks + memory |
| `proposed_single` | Same, but the gate only checks "did the pipeline go green?" (shows why 6 checks matter) |
| `baseline` | The normal RAG approach: AI suggestion + engineer review, no memory |

### 6.8 See the results as tables

```powershell
.venv\Scripts\python -m selfheal analyze results/my-run --out results/my-run/report.md
```

This prints, for each method:
- how often the fix was correct;
- how often a wrong fix slipped through (false positives);
- how long a repair took (MTTR);
- how often a past fix was reused;
- statistical tests between the methods.

The report's own results can be shown the same way:

```powershell
.venv\Scripts\python -m selfheal analyze results/full-v2
```

### 6.9 Tidy up GitHub afterwards

Every attempt creates a branch in your test repo whose name starts with `sh/`. This deletes them:

```powershell
.venv\Scripts\python -m selfheal cleanup
```

---

## 7. Optional: event-driven mode on AWS

In the normal mode above, the tool breaks the app and then waits for the result. In this mode it works
like a real service: **GitHub tells AWS when a pipeline fails**, and the tool picks the failure up from a
queue.

```
pipeline fails on GitHub ─webhook─▶ API Gateway ─▶ Lambda ─▶ SQS queue ─▶ `selfheal listen` (your computer)
                                                                               └─▶ results saved in DynamoDB
```

You need:
- the AWS parts (API Gateway, Lambda, SQS queue, DynamoDB table `selfheal-results`) set up in `us-east-1`;
- a GitHub webhook on the test repo for *Workflow runs*;
- AWS login details in `~/.aws/credentials`, **not** in `.env`;
- `SELFHEAL_QUEUE_URL=` in `.env` set to the queue's URL.

Then use two PowerShell windows.

**Window 1:** wait for failures and fix them. Press Ctrl+C to stop.

```powershell
.venv\Scripts\python -m selfheal --llm ollama listen --arms proposed --tag live
```

**Window 2:** break the app on GitHub. It does not wait; window 1 will react.

```powershell
.venv\Scripts\python -m selfheal inject --fault DEP-11 --tag live
```

(AWS Academy Learner Lab logins expire after about 4 hours. Restart the lab and update `~/.aws/credentials`.)

---

## 8. All commands at a glance

Every command starts with `.venv\Scripts\python -m selfheal`. You can add `--llm gemini|ollama|mock` and
`--runner github|local` before the command name.

| Command | What it does |
|---|---|
| `faults` | List the 60 faults |
| `check` | Test the connection to the AI model and GitHub |
| `clean-run` | Run the unbroken app; it must pass all checks |
| `verify-faults` | Check every fault really breaks the pipeline where expected |
| `heal --fault ID --arms ...` | Break the app with one fault and try to fix it |
| `experiment --reps N` | Run every fault through every method N times |
| `analyze results/<tag>` | Print the results tables and statistics |
| `inject --fault ID` | (AWS mode) only push a broken version |
| `listen` | (AWS mode) fix failures that arrive from AWS |
| `cleanup` | Delete the `sh/*` branches from the GitHub test repo |

Add `--help` to any command to see all its options, for example:

```powershell
.venv\Scripts\python -m selfheal heal --help
```

---

## 9. Common problems

| Problem | What to do |
|---|---|
| `python` is not recognised | Python is not installed or not on PATH. Reinstall it and tick *"Add Python to PATH"*. |
| `No module named ...` | You skipped step 2 of the install, or used `python` instead of `.venv\Scripts\python`. |
| `check` says the GitHub token is wrong | Check `GITHUB_TOKEN` and `GITHUB_REPO` in `.env`, and the token permissions in 6.2. |
| Ollama connection refused | Start the Ollama app first, and make sure you pulled both models in 6.3. |
| A run waits for a long time | GitHub may be busy. Watch the **Actions** tab. The tool gives up after 20 minutes. |
| Gemini errors like 429 or 503 | Too many requests, or the service is busy. Wait a minute and retry, or use Ollama. |

---

## 10. Results from the report, in short

Full numbers and discussion are in the written report (not included in this repository).
All three runs used Ollama `qwen2.5-coder:7b` on real GitHub Actions, 3 repeats each:

| Folder | What it is |
|---|---|
| `results/full-ollama/` | First full run (before the v2 changes) |
| `results/full-v2/` | Main run, 50 faults, with the v2 gate. The numbers below come from this run |
| `results/holdout-v2/` | 10 new faults the system had never seen, to test it on unseen failures |

Each folder has `episodes.jsonl` (one result per line), `ledger.jsonl` (every prompt, AI answer and
check), `meta.json` (settings used) and `report.md` (the tables). To rebuild the tables yourself:
`.venv\Scripts\python -m selfheal analyze results/full-v2`.

- **Speed:** the proposed method fixed failures much faster. Median repair time was **5.4 min**, against
  **19.4 min** for the baseline, mainly because no human review step is needed.
- **Accuracy:** about the same as the baseline overall. The proposed method was better on **code** faults
  and worse on some other groups.
- **Reuse:** about **44%** of the proposed method's episodes reused a past fix.
- **Six checks vs one:** the full gate let fewer wrong fixes through than the single "is it green?" check
  (18.1% vs 23.5%).

---

## 11. Technical details (for developers)

**Validation gate (`selfheal/validator.py`).** It is fully rule-based; no AI is involved. A fix passes only
if **all six** checks are true:

1. build succeeded;
2. tests ran (at least the expected number) and 0 failed;
3. deploy succeeded and is healthy;
4. exit codes are clean;
5. integrity: no skipped tests and no `|| true` tricks;
6. no workaround: no hard-coded config, copied files or duplicate requirements.

If it fails, the reasons go back to the AI and it tries again, up to 3 times (`framework.max_attempts`).
After that the failure is escalated to a human.

**Retrieval.** The failure "signature" (job, step, error lines) is turned into numbers with an embedding
model. Past fixes with a similarity of at least `framework.similarity_threshold` (0.80) are candidates.
A past fix is only used if the code it changes still exists in the current files.

**How results are measured.**
- **MTTR** (repair time) = detect + diagnose + validate time, measured from timestamps.
- The baseline also gets an *assumed* 15-minute engineer review.
- Unresolved failures get an *assumed* 30-minute manual fix.
- You can change both assumptions with `analyze --review-minutes N --fix-minutes N`.
- **Correct** = the gate passed **and** the fault's own ground-truth check holds.
- **False positive** = the gate passed but the ground truth failed.

**Reproducibility.** The AI runs with temperature 0 and pinned model names. Every prompt and answer is
logged in `results/<tag>/ledger.jsonl`. Experience memories are stored per run tag in `state/<tag>/`.

**Adding faults.** Add an entry to `faults/catalog.yaml`, then run `.venv\Scripts\python -m pytest`.
The tests check that every fault applies cleanly and that its ground-truth check catches it.

**Related repository.** The test app as pushed to GitHub: https://github.com/arjunvinod-ops/selfheal-testbed

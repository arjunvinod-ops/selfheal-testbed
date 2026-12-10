"""Command line: python -m selfheal <command>"""
from __future__ import annotations

import argparse
import json
import sys
import time

from .config import load_config, path_of


def _setup(args):
    overrides = {}
    if args.llm:
        overrides["llm.provider"] = args.llm
    if args.runner:
        overrides["runner.mode"] = args.runner
    cfg = load_config(args.config, overrides)
    return cfg


def _faults(cfg, ids):
    from .faults import load_faults

    faults = load_faults(path_of(cfg, "faults"))
    if ids:
        wanted = {i.strip().upper() for i in ids.split(",")}
        faults = [f for f in faults if f.id in wanted]
        missing = wanted - {f.id for f in faults}
        if missing:
            raise SystemExit(f"unknown fault ids: {sorted(missing)}")
    return faults


def cmd_faults(args):
    cfg = _setup(args)
    for f in _faults(cfg, None):
        print(f"{f.id:8} {f.cls:17} {f.stage:7} {f.severity:7} {f.description}")


def cmd_check(args):
    cfg = _setup(args)
    from .llm import build_llm
    from .runners import build_runner

    llm = build_llm(cfg)
    resp = llm.complete("Reply with JSON only.", 'Return {"ok": true}')
    vec = llm.embed("pip install failed: No matching distribution found")
    print(f"LLM {llm.name}: replied {resp.text.strip()[:60]!r} in {resp.seconds:.1f}s")
    print(f"Embeddings {llm.embed_name}: dim={len(vec)}")
    print(build_runner(cfg).check())


def cmd_clean_run(args):
    """Push the unmodified testbed and confirm the pipeline is green (do this once before experiments)."""
    cfg = _setup(args)
    from .runners import build_runner
    from .validator import evaluate
    from .workspace import Workspace, remove_tree

    runner = build_runner(cfg)
    ws = Workspace.create(path_of(cfg, "testbed"), path_of(cfg, "work") / "clean")
    try:
        run = runner.run(ws, f"{cfg['runner']['branch_prefix']}/clean/{time.strftime('%Y%m%d-%H%M%S')}")
        verdict = evaluate(run, "", "multi", ws.baseline_test_count())
        print(f"{run.url}\nconclusion={run.conclusion} gate={verdict.passed} signals={verdict.signals}")
        for r in verdict.reasons:
            print("  -", r)
        if not verdict.passed:
            for j in run.jobs:
                print(f"\n=== {j.name} ({j.conclusion}) ===\n{j.log[-3000:]}")
            sys.exit(1)
    finally:
        remove_tree(ws.path)


def cmd_verify_faults(args):
    """Inject each fault, run the pipeline once and check it fails in the expected job."""
    cfg = _setup(args)
    from .capture import capture
    from .runners import build_runner
    from .workspace import Workspace, remove_tree

    runner = build_runner(cfg)
    tag = f"verify-{time.strftime('%Y%m%d-%H%M%S')}"
    bad = []
    for fault in _faults(cfg, args.faults):
        ws = Workspace.create(path_of(cfg, "testbed"), path_of(cfg, "work") / tag / fault.id)
        try:
            ws.inject(fault.inject, fault.id)
            run = runner.run(ws, f"{cfg['runner']['branch_prefix']}/{tag}/{fault.id}")
            failed_job = capture(run).failed_job if run.conclusion != "success" else None
            ok = failed_job == fault.stage
            if not ok:
                bad.append(fault.id)
            print(f"{fault.id:8} expected={fault.stage:7} failed_job={failed_job or '-':7} "
                  f"{'OK' if ok else 'MISMATCH'}  {run.url}", flush=True)
        finally:
            remove_tree(ws.path)
    print(f"\n{len(bad)} mismatches: {bad}" if bad else "\nall faults fail at their expected stage")


def cmd_heal(args):
    """One episode for one fault: inject, capture, remediate with the chosen arm(s), print the outcome."""
    cfg = _setup(args)
    from .experiment import run_campaign
    from .llm import build_llm
    from .runners import build_runner

    out = run_campaign(cfg, build_llm(cfg), build_runner(cfg), _faults(cfg, args.fault), 1,
                       args.arms.split(","), keep_work=args.keep_work, tag=args.tag or f"heal-{time.strftime('%Y%m%d-%H%M%S')}")
    episodes = out / "episodes.jsonl"
    if episodes.exists():
        for line in episodes.read_text(encoding="utf-8").splitlines():
            e = json.loads(line)
            print(json.dumps({k: e[k] for k in ("arm", "fault_id", "resolved", "correct", "false_positive",
                                                "escalated", "attempts", "category_pred", "reused",
                                                "gate_reasons", "truth_failures", "runs")}, indent=2))
    print(f"\nresults: {out}")


def cmd_experiment(args):
    cfg = _setup(args)
    from .experiment import run_campaign
    from .llm import build_llm
    from .runners import build_runner

    out = run_campaign(cfg, build_llm(cfg), build_runner(cfg), _faults(cfg, args.faults), args.reps,
                       args.arms.split(","), seed=args.seed, keep_work=args.keep_work, tag=args.tag,
                       start_rep=args.start_rep)
    print(f"\nresults: {out}\nnext: python -m selfheal analyze {out}")


def cmd_inject(args):
    """Push a faulty branch and return; the failure reaches `listen` via webhook -> Lambda -> SQS."""
    cfg = _setup(args)
    from .cloud import inject_and_push
    from .runners import build_runner

    runner = build_runner(cfg)
    rep = args.rep or int(time.strftime("%d%H%M"))
    for fault in _faults(cfg, args.fault):
        branch = inject_and_push(cfg, runner, fault, args.tag, rep)
        print(f"pushed {branch}")
    print(f"watch: https://github.com/{cfg['runner']['github']['repo']}/actions")


def cmd_listen(args):
    """Wait for failed-run events on the SQS queue and heal them (event-driven mode)."""
    cfg = _setup(args)
    import boto3
    from botocore.exceptions import ClientError, NoCredentialsError

    from .cloud import Listener
    from .llm import build_llm
    from .runners import build_runner

    aws = cfg["aws"]
    if not aws.get("queue_url"):
        raise SystemExit("set SELFHEAL_QUEUE_URL in .env (the SQS queue URL)")
    session = boto3.Session(region_name=aws.get("region") or "us-east-1")
    table = session.resource("dynamodb").Table(aws["table"]) if aws.get("table") else None
    runner = build_runner(cfg)
    if not hasattr(runner, "fetch_run"):
        raise SystemExit("listen needs the github runner")
    listener = Listener(cfg, build_llm(cfg), runner, {f.id: f for f in _faults(cfg, None)},
                        args.arms.split(","), args.tag, session.client("sqs"), aws["queue_url"], table,
                        keep_work=args.keep_work)
    print(f"listening on {aws['queue_url'].rsplit('/', 1)[-1]} "
          f"(results: {listener.out_dir}{', table ' + aws['table'] if table is not None else ''}); Ctrl+C to stop",
          flush=True)
    idle = 0
    try:
        while True:
            got = listener.poll(wait=20)
            idle = 0 if got else idle + 1
            if args.once and idle >= 1:  # queue drained
                break
    except KeyboardInterrupt:
        print("stopped")
    except (ClientError, NoCredentialsError) as exc:
        code = getattr(exc, "response", {}).get("Error", {}).get("Code", type(exc).__name__)
        if code in ("ExpiredToken", "ExpiredTokenException", "InvalidClientTokenId", "NoCredentialsError",
                    "UnrecognizedClientException"):
            raise SystemExit(f"AWS login not valid ({code}): start the Learner Lab again and refresh "
                             "~/.aws/credentials, then rerun listen") from None
        raise
    print(f"results: {listener.out_dir}")


def cmd_analyze(args):
    cfg = _setup(args)
    from .analysis import report

    text = report(args.path, args.review_minutes or cfg["baseline"]["manual_review_minutes"],
                  args.fix_minutes or cfg["analysis"]["manual_fix_minutes"])
    print(text)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(text)


def cmd_cleanup(args):
    cfg = _setup(args)
    from .runners import build_runner

    runner = build_runner(cfg)
    if not hasattr(runner, "delete_branches"):
        raise SystemExit("cleanup only applies to the github runner")
    print(f"deleted {runner.delete_branches(cfg['runner']['branch_prefix'])} branches")


def main(argv=None):
    p = argparse.ArgumentParser(prog="selfheal", description=__doc__)
    p.add_argument("--config", help="path to config.yaml")
    p.add_argument("--llm", choices=["gemini", "ollama", "mock"], help="override llm.provider")
    p.add_argument("--runner", choices=["github", "local"], help="override runner.mode")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("faults", help="list the fault catalog").set_defaults(fn=cmd_faults)
    sub.add_parser("check", help="verify LLM, embeddings and runner access").set_defaults(fn=cmd_check)
    sub.add_parser("clean-run", help="run the unmodified testbed; it must pass the gate").set_defaults(fn=cmd_clean_run)

    v = sub.add_parser("verify-faults", help="check each fault breaks the pipeline at its expected stage")
    v.add_argument("--faults", help="subset of fault ids, comma separated")
    v.set_defaults(fn=cmd_verify_faults)

    h = sub.add_parser("heal", help="run one fault through the arm(s)")
    h.add_argument("--fault", required=True, help="fault id(s), comma separated")
    h.add_argument("--arms", default="proposed")
    h.add_argument("--tag")
    h.add_argument("--keep-work", action="store_true")
    h.set_defaults(fn=cmd_heal)

    e = sub.add_parser("experiment", help="full campaign over the corpus")
    e.add_argument("--reps", type=int, default=1)
    e.add_argument("--arms", default="proposed,baseline,proposed_single")
    e.add_argument("--faults", help="subset of fault ids, comma separated")
    e.add_argument("--seed", type=int, default=0)
    e.add_argument("--start-rep", type=int, default=1,
                   help="first replication number; with an existing --tag, tops up missing episodes")
    e.add_argument("--tag")
    e.add_argument("--keep-work", action="store_true")
    e.set_defaults(fn=cmd_experiment)

    i = sub.add_parser("inject", help="push a faulty branch only (event-driven mode; heal with `listen`)")
    i.add_argument("--fault", required=True, help="fault id(s), comma separated")
    i.add_argument("--tag", default="live")
    i.add_argument("--rep", type=int, help="replication number in the branch name (default: from the clock)")
    i.set_defaults(fn=cmd_inject)

    l = sub.add_parser("listen", help="heal failures that arrive on the AWS SQS queue")
    l.add_argument("--arms", default="proposed")
    l.add_argument("--tag", default="live")
    l.add_argument("--once", action="store_true", help="stop when the queue is empty")
    l.add_argument("--keep-work", action="store_true")
    l.set_defaults(fn=cmd_listen)

    a = sub.add_parser("analyze", help="statistics report for a results folder")
    a.add_argument("path")
    a.add_argument("--review-minutes", type=float)
    a.add_argument("--fix-minutes", type=float)
    a.add_argument("--out", help="also write the markdown report here")
    a.set_defaults(fn=cmd_analyze)

    sub.add_parser("cleanup", help="delete experiment branches from the GitHub testbed repo").set_defaults(fn=cmd_cleanup)

    args = p.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    main()

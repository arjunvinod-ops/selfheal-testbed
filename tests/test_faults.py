import subprocess
import sys

import pytest

from selfheal.config import ROOT
from selfheal.faults import check_truth, load_faults
from selfheal.workspace import Workspace

FAULTS = load_faults(ROOT / "faults" / "catalog.yaml")
TESTBED = ROOT / "testbed"


def test_ids_unique():
    ids = [f.id for f in FAULTS]
    assert len(ids) == len(set(ids))


def test_clean_testbed_passes_its_own_tests():
    proc = subprocess.run([sys.executable, "-m", "pytest", "-q", "tests"], cwd=TESTBED,
                          capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr


@pytest.mark.parametrize("fault", FAULTS, ids=lambda f: f.id)
def test_fault_injects_and_truth_detects_it(fault, tmp_path):
    ws = Workspace.create(TESTBED, tmp_path / "ws")
    assert check_truth(ws.path, fault)[0], "ground truth must hold on the clean testbed"
    ws.inject(fault.inject, fault.id)
    ok, failures = check_truth(ws.path, fault)
    assert not ok, "ground truth must fail once the fault is injected"
    ws.reset("baseline")
    assert check_truth(ws.path, fault)[0]


def test_baseline_test_count(tmp_path):
    ws = Workspace.create(TESTBED, tmp_path / "ws")
    assert ws.baseline_test_count() == 10

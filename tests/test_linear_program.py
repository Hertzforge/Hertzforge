"""Linear programs are solved on one thread that never ends (`core.linear_program`)."""

from __future__ import annotations

import ast
import os
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pytest
import scipy.optimize

import hertzforge
from hertzforge.core import linear_program
from hertzforge.core.linear_program import linprog

PACKAGE = Path(hertzforge.__file__).parent

#: least x + y over x + 2 y >= 1: 0.5, at y = 0.5
PROGRAM = {'c': [1.0, 1.0], 'A_ub': [[-1.0, -2.0]], 'b_ub': [-1.0], 'method': 'highs'}


def in_a_process(code, *args, wait=60.0):
    """What `code` said in a process of its own, which must end well."""
    ran = subprocess.run([sys.executable, '-W', 'ignore', '-c', code, *args], check=False,
                         capture_output=True, text=True, timeout=wait,
                         env={**os.environ, 'PYTHONPATH': str(PACKAGE.parent)})
    assert ran.returncode == 0, f'exit {ran.returncode & 0xFFFFFFFF:#x}: {ran.stdout}{ran.stderr}'
    return ran.stdout


@pytest.fixture
def solved_on(monkeypatch):
    """The threads SciPy's own `linprog` was called on."""
    threads, solve = [], scipy.optimize.linprog

    def noted(*args, **options):
        threads.append(threading.current_thread())
        return solve(*args, **options)

    monkeypatch.setattr(scipy.optimize, 'linprog', noted)
    return threads


def test_every_program_is_solved_on_one_thread_that_outlives_who_asked(solved_on):
    linprog(**PROGRAM)
    with ThreadPoolExecutor(8) as pool:
        found = list(pool.map(lambda least: linprog(**{**PROGRAM, 'b_ub': [-least]}).fun,
                              range(1, 41)))
    np.testing.assert_allclose(found, 0.5 * np.arange(1, 41))      # each its own answer
    assert len(solved_on) == 41 and set(solved_on) == {linear_program._solver}
    assert linear_program._solver.is_alive() and linear_program._solver.daemon


REFUSED = """
from hertzforge.core.linear_program import linprog
try:
    linprog([1.0], A_ub=[[1.0, 2.0]], b_ub=[1.0], method='highs')
except ValueError as error:
    print('A_ub' in str(error), linprog([1.0], bounds=[(2.0, 3.0)], method='highs').fun)
"""


def test_what_is_refused_is_raised_where_it_was_asked_and_the_thread_goes_on():
    assert in_a_process(REFUSED).split() == ['True', '2.0']


def test_a_program_is_solved_under_the_error_state_of_who_asked(monkeypatch):
    monkeypatch.setattr(scipy.optimize, 'linprog', lambda: np.geterr()['divide'])
    with np.errstate(divide='raise'):
        assert linprog() == 'raise'
    with np.errstate(divide='ignore'):
        assert linprog() == 'ignore'


NESTED = """
import scipy.optimize
from hertzforge.core.linear_program import linprog
solve, inside = scipy.optimize.linprog, []
def nested(*args, **options):
    if not inside:
        inside.append(True)
        linprog(*args, **options)
    return solve(*args, **options)
scipy.optimize.linprog = nested
print(linprog([1.0], bounds=[(2.0, 3.0)], method='highs').fun, len(inside))
"""


def test_a_program_asked_for_by_the_solving_thread_does_not_wait_for_itself():
    assert in_a_process(NESTED).split() == ['2.0', '1']


FORKED = """
import os, signal, threading, time
from hertzforge.core.linear_program import linprog
least = lambda: linprog([1.0], bounds=[(2.0, 3.0)], method='highs').fun
least()                                           # a fork during SciPy's import hangs any child
over = threading.Event()
def over_and_over():
    while not over.is_set():
        least()
solving = threading.Thread(target=over_and_over)
solving.start()
time.sleep(0.2)
child = os.fork()                                 # in the middle of a solve
if child == 0:
    signal.alarm(20)                              # a solve that waits for good ends the child
    os._exit(0 if least() == 2.0 else 1)
over.set()
solving.join()
print(os.waitstatus_to_exitcode(os.waitpid(child, 0)[1]), least())
"""


@pytest.mark.skipif(not hasattr(os, 'fork'), reason='nothing forks here')
def test_a_forked_child_solves_on_a_thread_of_its_own():
    with ThreadPoolExecutor(3) as pool:
        assert list(pool.map(in_a_process, [FORKED] * 6)) == ['0 2.0\n'] * 6


def test_the_thread_does_not_keep_a_process_from_ending():
    assert in_a_process('from hertzforge.core.linear_program import linprog\n'
                        "print(linprog([1.0], bounds=[(2.0, 3.0)], method='highs').fun)") == '2.0\n'


#: threads that ask for a solve and end, beside threads that run Python and take memory
CROWD = """
import threading, time
import numpy as np
from hertzforge.core.linear_program import linprog
x = np.linspace(0.0, 1.0, 60)
basis = np.array([np.interp(x, x[::6], row) for row in np.eye(10)]).T
solved = [0, 0, 0]
def solve():
    assert linprog(np.ones(10), A_ub=-basis, b_ub=-np.sin(3 * x) - 1.0,
                   bounds=[(None, None)] * 10, method='highs').success
solve()
over = time.monotonic() + 10.0
def ends(k):
    while time.monotonic() < over:
        each = threading.Thread(target=solve)
        each.start()
        each.join()
        solved[k] += 1
def deep(n):
    return n if n == 0 else deep(n - 1) + len(str({n: [n] * 3}))
def runs():
    while time.monotonic() < over:
        deep(40)
        time.sleep(0.003)
crowd = [threading.Thread(target=ends, args=(k,)) for k in range(3)]
crowd += [threading.Thread(target=runs) for _ in range(6)]
for each in crowd: each.start()
for each in crowd: each.join()
print(sum(solved))
"""


@pytest.mark.skipif(os.name != 'nt', reason='the fault is in the Windows wheels of SciPy 1')
def test_threads_that_ask_for_solves_and_end_do_not_end_the_process():
    # solved on the threads that asked, every one of 18 such processes had died by 2.5 s
    with ThreadPoolExecutor(2) as pool:
        for said in pool.map(in_a_process, [CROWD] * 2):
            assert int(said) > 100


def solver_names(source):
    """The names in Python source that reach SciPy's HiGHS other than through the one thread."""
    reached = {'linprog', 'milp', '_highspy'}
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom) and (node.module or '').startswith('scipy'):
            names = {*(node.module or '').split('.'), *(each.name for each in node.names)}
            yield from names & reached
        elif isinstance(node, ast.Import):
            yield from (name for each in node.names if each.name.startswith('scipy')
                        for name in each.name.split('.') if name in reached)
        elif isinstance(node, ast.Attribute) and node.attr in reached:
            yield node.attr


@pytest.mark.parametrize('source', [
    'from scipy.optimize import linprog', 'from scipy.optimize import nnls, milp as m',
    'import scipy.optimize as so\nso.linprog([1.0])', 'import scipy.optimize._highspy._core',
    'from scipy.optimize._highspy import _core'])
def test_a_way_round_the_one_thread_is_found(source):
    assert list(solver_names(source))


def test_no_other_module_calls_the_solver_itself():
    round_it = {str(path.relative_to(PACKAGE)) for path in PACKAGE.rglob('*.py')
                if any(solver_names(path.read_text(encoding='utf-8')))}
    assert round_it == {str(Path('core', 'linear_program.py'))}

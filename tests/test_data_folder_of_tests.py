"""No test works in the data folder of whoever runs the tests."""

from __future__ import annotations

import os
import subprocess
import sys

from hertzforge.io import data_folder

READ = 'from hertzforge.io import data_folder; print(data_folder.data_root())'


def _homes_own():
    return os.path.join(os.path.expanduser('~'), data_folder.DATA_ROOT_DIR_NAME)


def test_the_data_folder_of_a_test_run_is_not_the_one_in_the_home_folder(data_folder_of_the_run):
    assert os.path.realpath(data_folder.data_root()) != os.path.realpath(_homes_own())
    assert data_folder.data_root() == os.path.abspath(data_folder_of_the_run)


def test_a_process_a_test_starts_has_the_same_data_folder():
    done = subprocess.run([sys.executable, '-c', READ], capture_output=True, text=True,
                          check=True, timeout=120)
    assert done.stdout.strip() == data_folder.data_root()


def test_a_test_that_sets_it_itself_has_it_back_after(monkeypatch, tmp_path):
    before = data_folder.data_root()
    with monkeypatch.context() as patch:
        patch.setenv(data_folder.DATA_ROOT_ENV, str(tmp_path))
        assert data_folder.data_root() == str(tmp_path)
    assert data_folder.data_root() == before

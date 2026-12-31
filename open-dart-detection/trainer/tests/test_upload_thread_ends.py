"""A test's upload thread ends with that test. Left alone it runs on beside the next tests, and what
it prints about an unreachable server lands in the output one of them is reading."""
import threading

import pytest

from trainer.central_client import Submitter
from trainer.outbox import Outbox


def _uploader(folder) -> threading.Thread:
    before = set(threading.enumerate())
    Submitter(object(), Outbox(str(folder)))
    thread, = set(threading.enumerate()) - before
    return thread


@pytest.fixture(scope="module")
def shared(tmp_path_factory):
    """Belongs to the whole file, as the board a browser test file shares does."""
    return _uploader(tmp_path_factory.mktemp("shared"))


def test_a_finished_test_leaves_no_upload_thread(shared, tmp_path):
    from trainer.tests.conftest import end_upload_threads, upload_threads
    mark = len(upload_threads)
    mine = _uploader(tmp_path)
    end_upload_threads(mark)
    assert not mine.is_alive()
    assert shared.is_alive()

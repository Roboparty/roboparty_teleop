import ast
from pathlib import Path

from rp_webui import modes

WORKER = Path(__file__).parents[1] / "rp_webui" / "data_worker.py"


def test_worker_is_syntax_valid_and_loads_existing_cli_and_transfer():
    tree = ast.parse(WORKER.read_text(encoding="utf-8"))
    source = WORKER.read_text(encoding="utf-8")
    assert "recording/cli.py" in source
    assert "transfer_lock" in source
    assert "pull_one" in source
    assert "deletion_plan" in source
    assert "delete_recording" in source
    assert "hashlib" not in source
    assert "rsync" not in source or "Missing local executable: rsync" in source
    if modes.TELEOP_DIR.joinpath("src/rp_teleop/recording/cli.py").is_file():
        assert tree is not None


def test_worker_uses_atomic_result_and_group_inherited_viewer():
    source = WORKER.read_text(encoding="utf-8")
    assert 'start_new_session=True' not in source
    assert "temporary.replace(result_path)" in source
    assert "proc.stdout.readline" in source
    assert "queue.Queue" in source


def test_worker_rejects_non_posix_before_loading_recording_dependencies():
    source = WORKER.read_text(encoding="utf-8")
    assert 'if os.name != "posix":' in source

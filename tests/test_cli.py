import pytest
from conftest import ROOT, frame, gateway

from resilienceai.cli import main
from resilienceai.config import load_config

CONFIG = str(ROOT / "config" / "default.yaml")


def test_ingest_command_reports_and_stores(tmp_path, capsys):
    path = tmp_path / "e.csv"
    frame([gateway("a", 1), gateway("a", 1), gateway(None, 2)]).to_csv(path, index=False)
    assert main(["--config", CONFIG, "ingest", str(path), "--db", str(tmp_path / "e.db")]) == 0
    assert "1 valid events (1 new" in capsys.readouterr().out


@pytest.mark.parametrize("command", [["experiment"], ["inspect"]])
def test_missing_model_is_a_clear_error_not_a_traceback(command, tmp_path, capsys):
    assert main(["--config", CONFIG, "--models", str(tmp_path), *command]) == 1
    assert "Run 'resilienceai train' first" in capsys.readouterr().err


def test_missing_file_and_bad_config_are_clear_errors(tmp_path, capsys):
    assert main(["--config", CONFIG, "ingest", str(tmp_path / "none.csv")]) == 1
    assert "not found" in capsys.readouterr().err
    assert main(["--config", str(tmp_path / "none.yaml"), "train"]) == 1
    (tmp_path / "bad.yaml").write_text("capture: {}")
    with pytest.raises(ValueError, match="missing sections"):
        load_config(tmp_path / "bad.yaml")


def test_capture_refuses_to_overwrite_a_dataset(tmp_path, capsys):
    (tmp_path / "train.events.csv.gz").write_bytes(b"x")
    assert main(["--config", CONFIG, "--data", str(tmp_path), "capture"]) == 1
    assert "--force" in capsys.readouterr().err


def test_published_dataset_matches_checksums(capsys):
    assert main(["--config", CONFIG, "--data", str(ROOT / "data"), "verify-data"]) == 0

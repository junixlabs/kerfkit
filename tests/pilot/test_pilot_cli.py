import json

from kerfkit.pilot.cli import main


def test_read_sim(capsys):
    assert main(["read", "--port", "sim"]) == 0
    assert "Firmware: Grbl 1.1f" in capsys.readouterr().out


def test_explain_sim_json(capsys):
    assert main(["explain", "--port", "sim", "--profile", "falcon-a1", "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert any(r["setting"] == "$32" and r["verdict"] == "ok" for r in rows)


def test_explain_file(tmp_path, capsys):
    f = tmp_path / "dump.txt"
    f.write_text("$32=0\n$30=1000\nok\n")
    assert main(["explain", "--settings-file", str(f)]) == 0
    assert "FAIL   $32" in capsys.readouterr().out

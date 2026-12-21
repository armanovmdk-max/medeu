from astra import env_check


def test_local_checks_have_no_failures():
    checks = env_check.run(network=False)
    fails = [c for c in checks if c.status == "fail"]
    assert not fails, fails


def test_cli_json(capsys):
    code = env_check.main(["--json"])
    out = capsys.readouterr().out
    assert code == 0 and '"name": "python"' in out

import json
import os
import subprocess
import sys


def settings(home, **values):
    home.config({"skills": {"config": {"hygieia": values}}})


def jobs(home):
    data = json.loads((home.root / "cron" / "jobs.json").read_text())["jobs"]
    return {job["name"]: (job["schedule"]["expr"], job["deliver"]) for job in data}


def test_preview_creates_nothing(home, run, hermes):
    before = home.files()
    code, out, _ = run("schedule")
    assert code == 0 and out.count("cron create") == 2 and "Preview only" in out
    assert home.files() == before and hermes.calls == []


def test_jobs_follow_the_settings(home, run, hermes):
    run("schedule", "--yes")
    assert jobs(home) == {
        "hygieia-weekly": ("0 9 * * 1", "local"),
        "hygieia-monthly": ("0 10 1 * *", "local"),
    }
    calls = len(hermes.calls)
    assert "already match" in run("schedule", "--yes")[1] and len(hermes.calls) == calls

    settings(home, weekly="0 7 * * 5", monthly="", deliver="telegram")
    run("schedule", "--yes")
    assert jobs(home) == {"hygieia-weekly": ("0 7 * * 5", "telegram")}

    settings(home, weekly="", monthly="")
    run("schedule", "--yes")
    assert jobs(home) == {} and not (home.root / "scripts" / "hygieia-weekly.py").exists()


def test_weekly_job_uses_no_model_and_monthly_uses_the_skill(home, run, hermes):
    run("schedule", "--yes")
    _, weekly, monthly = hermes.calls  # the first call confirms the profile
    assert "--no-agent" in weekly and "--skill" not in weekly
    assert monthly[monthly.index("--skill") + 1] == "hygieia"


def test_weekly_script_runs_on_its_own(home, run, hermes, tmp_path):
    run("schedule", "--yes")
    home.write("memories/USER.md", "x" * 1400)
    script = home.root / "scripts" / "hygieia-weekly.py"
    env = {**os.environ, "PATH": ""}  # keep a real hermes out of the test
    for expected in ("memory-over-limit", ""):  # news once, then silence
        result = subprocess.run(
            [sys.executable, str(script)],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        assert expected in result.stdout and bool(result.stdout) == bool(expected)


def test_existing_jobs_are_recognized_in_every_shape_hermes_accepts(home, run, hermes):
    run("schedule", "--yes")
    path = home.root / "cron" / "jobs.json"
    listed = json.loads(path.read_text())["jobs"]
    for shape in (listed, {"jobs": ["junk", *listed]}, {"jobs": {j["id"]: j for j in listed}}):
        path.write_text(json.dumps(shape))
        assert "already match" in run("schedule")[1]
    path.write_text("[")
    assert "unreadable" in run("schedule", "--yes")[2]


def test_an_outdated_monthly_prompt_is_updated(home, run, hermes):
    run("schedule", "--yes")
    path = home.root / "cron" / "jobs.json"
    path.write_text(path.read_text().replace("Only report", "Do anything"))
    assert "cron edit" in run("schedule", "--yes")[1]
    assert "Do anything" not in path.read_text()
    assert "already match" in run("schedule")[1]

"""The health check in deploy/deploy.sh. It runs on the server, so these load wait_for_app into bash with stand-ins for curl, sleep and
systemctl on the PATH, and check what it does for an app that is up at once, one that is slow to start, one that answers with an error,
a service that is not running, and an app that never comes up."""
import os
import subprocess
from pathlib import Path

import pytest

DEPLOY = Path(__file__).resolve().parent.parent / "deploy" / "deploy.sh"


def run(tmp_path, curl_exits, active=True, attempts=5):
    """Run wait_for_app. `curl_exits`: the exit codes curl gives, one per attempt (the last repeats). Returns (exit code, stdout, stderr, sleeps)."""
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (tmp_path / "curl_exits").write_text(" ".join(str(c) for c in curl_exits))
    stubs = {
        # curl: pops the next exit code, and says something on stderr like the real one when it fails
        "curl": '#!/bin/bash\nf="$CURL_FILE"; read -r first rest < "$f"; [ -n "$rest" ] && echo "$rest" > "$f"\n'
                '[ "$first" != 0 ] && echo "curl: ($first) stand-in failure" >&2\nexit "$first"\n',
        "sleep": '#!/bin/bash\necho "$1" >> "$SLEEP_FILE"\n',
        "systemctl": '#!/bin/bash\nif [ "$ACTIVE" = 1 ]; then [ "$1" = is-active ] && [ "$2" != --quiet ] && echo active; exit 0; fi\n'
                     '[ "$2" != --quiet ] && echo failed; exit 3\n',
    }
    for name, body in stubs.items():
        (bin_ / name).write_text(body)
        (bin_ / name).chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "CURL_FILE": str(tmp_path / "curl_exits"),
           "SLEEP_FILE": str(tmp_path / "sleeps"), "ACTIVE": "1" if active else "0", "HEALTH_ATTEMPTS": str(attempts)}
    r = subprocess.run(["bash", "-c", f"source {DEPLOY}; wait_for_app"], check=False, capture_output=True, text=True, env=env, timeout=20)
    sleeps = (tmp_path / "sleeps").read_text().split() if (tmp_path / "sleeps").exists() else []
    return r.returncode, r.stdout, r.stderr, sleeps


def test_an_app_that_is_up_at_once_passes_in_silence_after_a_short_wait(tmp_path):
    code, out, err, sleeps = run(tmp_path, [0])
    assert code == 0 and out == "" and err == ""
    assert sleeps == ["2"]  # only the grace period before the first check


def test_an_app_that_is_slow_to_start_is_waited_for_and_each_wait_says_why(tmp_path):
    code, out, err, sleeps = run(tmp_path, [7, 7, 0])
    assert code == 0
    assert out.count("App not up yet, waiting") == 2 and "attempt 1 of 5" in out and "attempt 2 of 5" in out
    assert "curl: (7)" in err  # the real error is not hidden
    assert sleeps == ["2", "1", "1"]


def test_an_app_that_answers_with_an_error_fails_at_once_and_loudly(tmp_path):
    code, out, err, sleeps = run(tmp_path, [22, 0])  # curl -f gives 22 for an HTTP error, e.g. a 500
    assert code == 1 and "curl exited with 22" in err and "waiting" not in out
    assert sleeps == ["2"]  # no retries


@pytest.mark.parametrize("exit_code", [28, 56, 6])  # timeout, connection reset, cannot resolve
def test_a_timeout_or_any_other_curl_error_also_fails_at_once(tmp_path, exit_code):
    code, _, err, _ = run(tmp_path, [exit_code, 0])
    assert code == 1 and f"curl exited with {exit_code}" in err


def test_a_service_that_is_not_running_fails_at_once_without_asking_the_app(tmp_path):
    code, out, err, _ = run(tmp_path, [0], active=False)
    assert code == 1 and "service is not running (failed)" in err and out == ""


def test_an_app_that_never_comes_up_fails_after_the_attempts_are_used(tmp_path):
    code, out, err, sleeps = run(tmp_path, [7], attempts=4)  # refused every time
    assert code == 1 and out.count("App not up yet") == 4 and "did not answer after 4 attempts" in err
    assert sleeps == ["2", "1", "1", "1", "1"]


def test_the_script_has_valid_syntax_and_only_runs_main_when_executed():
    assert subprocess.run(["bash", "-n", str(DEPLOY)], check=False).returncode == 0
    text = DEPLOY.read_text()
    assert 'if [[ "${BASH_SOURCE[0]}" == "$0" ]]' in text and text.rstrip().endswith("fi")


# ---- reloading Caddy after a healthy deploy (the Caddy config deploys with the app: deploy/bots.caddy) -----------------------------------

def run_reload(tmp_path, sudo_exit):
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "sudo").write_text(f'#!/bin/bash\necho "sudo $*" >> "$SUDO_LOG"\nexit {sudo_exit}\n')
    (bin_ / "sudo").chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "SUDO_LOG": str(tmp_path / "sudo.log")}
    r = subprocess.run(["bash", "-c", f"source {DEPLOY}; reload_caddy"], check=False, capture_output=True, text=True, env=env, timeout=20)
    log = (tmp_path / "sudo.log").read_text().strip() if (tmp_path / "sudo.log").exists() else ""
    return r.returncode, r.stderr, log


def test_caddy_is_reloaded_with_the_one_command_the_deploy_user_may_run(tmp_path):
    code, err, log = run_reload(tmp_path, 0)
    assert code == 0 and err == "" and log == "sudo systemctl reload caddy"


def test_a_caddy_config_that_is_refused_fails_the_deploy_with_a_clear_message(tmp_path):
    code, err, _ = run_reload(tmp_path, 1)
    assert code == 1 and "Caddy reload failed: the site still runs on the previous Caddy config." in err


def test_caddy_is_reloaded_only_after_the_app_has_been_found_healthy():
    main = DEPLOY.read_text().split("main() {", 1)[1]
    healthy, failed = main.split("else", 1)
    assert "wait_for_app" in healthy and "reload_caddy || exit 1" in healthy.split("healthy.")[1]  # after the 'Deployed ...: healthy.' line
    assert "reload_caddy" not in failed  # a deploy whose app did not come up never touches Caddy

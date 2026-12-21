"""Offline exercising of the real shell entry points against disposable local Git repos."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / ".github" / "scripts"
CUTOFF = "2026-12-21T16:00:00+01:00"


class PublishDueTest(unittest.TestCase):
    def run_scenario(self, responses):
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            repo = tmp / "checkout"
            repo.mkdir()
            remote = tmp / "remote.git"

            def git(*args):
                return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()

            git("init", "--bare", str(remote))
            git("init", "-b", "main")
            git("config", "user.email", "test@example.invalid")
            git("config", "user.name", "NANONews test")
            git("remote", "add", "origin", str(remote))
            scripts = repo / ".github" / "scripts"
            scripts.mkdir(parents=True)
            for name in ("publish-due.sh", "refresh-batch.sh"):
                shutil.copyfile(SCRIPTS / name, scripts / name)
            data = repo / "data"
            data.mkdir()
            (data / "latest.json").write_text("morning")
            git("add", ".")
            git("commit", "-m", "fixture")
            git("push", "origin", "main")
            base = git("rev-parse", "HEAD")

            bins = tmp / "bin"
            bins.mkdir()
            (bins / "date").write_text("#!/usr/bin/env bash\necho '19 10 00'\n")
            (bins / "timeout").write_text("""#!/usr/bin/env bash
set -eu
read -r response < "$CASE_INPUT"
sed -i '1d' "$CASE_INPUT"
printf '%s|%s|%s\n' "$3" "${NANONEWS_PINNED_CUTOFF:-}" "${NANONEWS_PINNED_SNAPSHOT:-}" >> "$CASE_TRACE"
[[ $(cat data/latest.json) != partial ]]
[[ ! -e data/partial.json ]]
if [[ "$response" == no-state ]]; then
  exit 124
fi
printf '%s\n' "$CASE_CUTOFF" > "$NANONEWS_ATTEMPT_DIR/cutoff"
printf '%s\n' "$CASE_SNAPSHOT" > "$NANONEWS_ATTEMPT_DIR/snapshot"
if [[ "$response" == publish ]]; then
  [[ "$3" == 240s && "$NANONEWS_PINNED_CUTOFF" == "$CASE_CUTOFF" && "$NANONEWS_PINNED_SNAPSHOT" == "$CASE_SNAPSHOT" ]]
  echo afternoon > data/latest.json
  exit 0
fi
if [[ "$response" == 124 ]]; then
  printf 'partial' > data/latest.json
  touch data/partial.json
fi
exit "$response"
""")
            for item in bins.iterdir():
                item.chmod(0o755)
            input_file, trace_file = tmp / "responses", tmp / "trace"
            input_file.write_text("\n".join(responses) + "\n")
            environment = dict(os.environ, PATH=f"{bins}:{os.environ['PATH']}", CASE_INPUT=str(input_file),
                               CASE_TRACE=str(trace_file), CASE_CUTOFF=CUTOFF, CASE_SNAPSHOT=base)
            result = subprocess.run(["bash", ".github/scripts/publish-due.sh"], cwd=repo, env=environment,
                                    capture_output=True, text=True, timeout=30)
            trace = trace_file.read_text().splitlines()
            snapshot = [line.replace(base, "FIXTURE") for line in trace]
            return result.returncode, snapshot, (data / "latest.json").read_text().strip(), git("status", "--short"), result.stdout

    def test_two_successful_normal_passes(self):
        code, trace, latest, dirty, _ = self.run_scenario(["0", "0"])
        self.assertEqual((code, trace, latest, dirty), (0, ["90s||", "90s||"], "morning", ""))

    def test_timeout_cleans_partial_output_and_retries_original_snapshot_once(self):
        code, trace, latest, dirty, _ = self.run_scenario(["124", "publish", "0"])
        self.assertEqual((code, trace, latest, dirty), (0, ["90s||", f"240s|{CUTOFF}|FIXTURE", "90s||"], "afternoon", ""))

    def test_non_timeout_does_not_retry(self):
        code, trace, _, _, _ = self.run_scenario(["7"])
        self.assertEqual((code, trace), (7, ["90s||"]))

    def test_timeout_without_snapshot_does_not_guess(self):
        code, trace, _, _, _ = self.run_scenario(["no-state"])
        self.assertEqual((code, trace), (124, ["90s||"]))

    def test_failed_long_retry_does_not_retry_again(self):
        code, trace, latest, dirty, output = self.run_scenario(["124", "124"])
        self.assertEqual((code, trace, latest, dirty), (124, ["90s||", f"240s|{CUTOFF}|FIXTURE"], "morning", ""))
        self.assertIn("retry failed", output)

    def test_second_timeout_does_not_get_another_long_retry(self):
        code, trace, latest, dirty, _ = self.run_scenario(["124", "publish", "124"])
        self.assertEqual((code, trace, latest, dirty), (124, ["90s||", f"240s|{CUTOFF}|FIXTURE", "90s||"], "afternoon", ""))


if __name__ == "__main__":
    unittest.main()

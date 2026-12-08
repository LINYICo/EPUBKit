import json
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from epubkit.models import EPUBError


def validate(path: Path) -> tuple[bool, dict[str, object]]:
    command = shutil.which("epubcheck")
    if command is None:
        raise EPUBError("ENV_NOT_READY", "EPUBCheck is not installed")
    with TemporaryDirectory() as temporary:
        report_path = Path(temporary) / "report.json"
        try:
            process = subprocess.run(
                [command, "--json", str(report_path), str(path.resolve())],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=180, check=False,
            )
            report: Any = json.loads(report_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            raise EPUBError("VALIDATOR_FAILED", "EPUBCheck did not return a valid report") from exc
        if not isinstance(report, dict) or not isinstance(report.get("messages"), list):
            raise EPUBError("VALIDATOR_FAILED", "Unexpected EPUBCheck report format")
        messages = report["messages"]
        if any(not isinstance(message, dict) or "severity" not in message for message in messages):
            raise EPUBError("VALIDATOR_FAILED", "Malformed EPUBCheck messages")
        accepted = process.returncode == 0 and not any(
            str(message["severity"]).lower() in {"error", "fatal"} for message in messages
        )
        return accepted, {"exit_code": process.returncode, "report": report}

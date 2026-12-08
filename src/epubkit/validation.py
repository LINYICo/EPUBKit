import json
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from epubkit.book.archive import open_regular, read_bounded
from epubkit.models import EPUBError

MAX_REPORT_BYTES = 32 * 1024**2


def validate(path: Path) -> tuple[bool, dict[str, object]]:
    with open_regular(path):
        pass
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
            with open_regular(report_path) as stream:
                report: Any = json.loads(read_bounded(stream, MAX_REPORT_BYTES, "Validation report"))
        except (EPUBError, OSError, ValueError, subprocess.TimeoutExpired) as exc:
            raise EPUBError("VALIDATOR_FAILED", "EPUBCheck did not return a valid report") from exc
        if not isinstance(report, dict) or not isinstance(report.get("messages"), list):
            raise EPUBError("VALIDATOR_FAILED", "Unexpected EPUBCheck report format")
        messages = report["messages"]
        if any(not isinstance(message, dict) or "severity" not in message for message in messages):
            raise EPUBError("VALIDATOR_FAILED", "Malformed EPUBCheck messages")
        accepted = process.returncode == 0 and not any(
            str(message["severity"]).lower() not in {"info", "warning", "usage", "hint"} for message in messages
        )
        return accepted, {"exit_code": process.returncode, "report": report}

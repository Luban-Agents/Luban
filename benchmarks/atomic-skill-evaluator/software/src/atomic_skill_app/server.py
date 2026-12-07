"""Loopback web interface; catalog evidence stays separate from new demos."""

from __future__ import annotations

import json
import mimetypes
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from .catalog import catalog_report, evidence_path, report_csv, validate_program
from .project_status import artifact_path


def serve(project: Path, port: int, output_root: Path) -> None:
    catalog_report(project)
    static = Path(__file__).parent / "static/index.html"

    class Handler(BaseHTTPRequestHandler):
        def respond(
            self,
            status: int,
            body: bytes,
            content_type: str = "application/json; charset=utf-8",
        ) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def send_json(self, status: int, value: object) -> None:
            self.respond(
                status, json.dumps(value, ensure_ascii=False, allow_nan=False).encode()
            )

        def do_GET(self) -> None:
            parsed = urlsplit(self.path)
            try:
                if parsed.path == "/":
                    self.respond(200, static.read_bytes(), "text/html; charset=utf-8")
                elif parsed.path in ("/api/catalog", "/api/report"):
                    self.send_json(200, catalog_report(project))
                elif parsed.path == "/api/report.csv":
                    self.respond(
                        200,
                        report_csv(catalog_report(project)).encode("utf-8-sig"),
                        "text/csv; charset=utf-8",
                    )
                elif parsed.path == "/api/status":
                    self.send_json(200, catalog_report(project)["project_status"])
                elif parsed.path == "/api/health":
                    self.send_json(
                        200,
                        {
                            "healthy": True,
                            "mode": "offline_workbench",
                            "physical_bindings": 0,
                        },
                    )
                elif parsed.path == "/api/example":
                    self.respond(
                        200, (project / "examples/p01_program.json").read_bytes()
                    )
                elif parsed.path == "/evidence":
                    reference = parse_qs(parsed.query).get("ref", [""])[0]
                    path = evidence_path(project, reference)
                    content_type = mimetypes.guess_type(path)[0] or "text/plain"
                    self.respond(200, path.read_bytes(), content_type)
                elif parsed.path == "/artifact":
                    reference = parse_qs(parsed.query).get("ref", [""])[0]
                    path = artifact_path(project, reference)
                    content_type = (
                        mimetypes.guess_type(path)[0] or "application/octet-stream"
                    )
                    self.respond(200, path.read_bytes(), content_type)
                else:
                    self.send_json(404, {"error": "Resource not found"})
            except (OSError, ValueError, TypeError, KeyError) as exc:
                self.send_json(400, {"error": str(exc)})

        def do_POST(self) -> None:
            try:
                origin = self.headers.get("Origin")
                expected = f"http://{self.headers.get('Host')}"
                if origin is not None and origin != expected:
                    raise ValueError("Cross-origin requests are not accepted")
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 262144:
                    raise ValueError("Request body must contain at most 256 KiB")
                payload = json.loads(self.rfile.read(length))
                if not isinstance(payload, dict):
                    raise ValueError("Request body must be an object")
                if self.path == "/api/program/validate":
                    self.send_json(200, validate_program(project, payload))
                elif self.path == "/api/trace/summary":
                    from .replay import summarize_trace

                    self.send_json(
                        200, summarize_trace(evidence_path(project, payload["ref"]))
                    )
                elif self.path == "/api/demo-state":
                    from .demo import run_state_demo

                    destination = output_root / f"demo-{uuid4().hex[:12]}"
                    self.send_json(200, run_state_demo(project, destination))
                else:
                    self.send_json(404, {"error": "Operation not found"})
            except (OSError, ValueError, TypeError, KeyError, ImportError) as exc:
                self.send_json(400, {"error": str(exc)})

        def log_message(self, format: str, *args: object) -> None:
            # Log the status without recording uploaded program content.
            print(format % args, flush=True)

    with HTTPServer(("127.0.0.1", port), Handler) as server:
        print(f"Atomic skill software: http://127.0.0.1:{port}", flush=True)
        server.serve_forever()

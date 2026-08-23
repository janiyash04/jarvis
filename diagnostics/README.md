# Diagnostics and self-check

The self-check is read-only unless the user separately confirms a local export.
It checks provider configuration, the live Voice Manager, camera-manager state,
plugin health, SQLite integrity through a read-only connection, and bounded Tool
Registry history. Every result includes status, reason, remediation, evidence,
and duration; a failed or timed-out check cannot stop the others.

`run_jarvis_self_check` presents the report in the Diagnostics widget and returns
plain-language explanations. `export_diagnostic_report` asks for confirmation,
redacts secret-like values and secret-named fields, bounds exported collections,
and writes atomically under the fixed `diagnostic_exports/` directory. It never
uploads a report.

Camera health deliberately does not activate a camera. A closed manager means
the manager is ready but the physical device was not probed. Likewise, an
unattached Voice Manager in a standalone diagnostic process is reported as
unavailable rather than pretending microphone/audio hardware works. Running the
normal application attaches both managers and surfaces their latest errors.

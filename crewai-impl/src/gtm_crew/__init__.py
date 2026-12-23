"""Implementation B: CrewAI multi-agent market research and GTM planning."""
import os

# Privacy: no telemetry. Must be set before crewai is imported anywhere.
os.environ.setdefault("CREWAI_DISABLE_TELEMETRY", "true")
os.environ.setdefault("OTEL_SDK_DISABLED", "true")
os.environ.setdefault("CREWAI_TRACING_ENABLED", "false")

__version__ = "0.1.0"

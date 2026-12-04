"""Diagnostic : lecture des journaux, chronologie des incidents, rapports."""

from .journal import Finding, JournalScanner
from .report import build_report_data, collect_profile, generate_report, render_html
from .timeline import (
    BootRecord,
    Timeline,
    TimelineEntry,
    audit_shutdowns,
    build_timeline,
    detect_boots,
    record_crash_events,
)

__all__ = [
    "Finding",
    "JournalScanner",
    "build_report_data",
    "collect_profile",
    "generate_report",
    "render_html",
    "BootRecord",
    "Timeline",
    "TimelineEntry",
    "audit_shutdowns",
    "build_timeline",
    "detect_boots",
    "record_crash_events",
]

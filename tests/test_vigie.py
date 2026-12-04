"""Tests unitaires de Vigie (aucune modification du système réel)."""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
import unittest
import wave
from pathlib import Path
from unittest import mock

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from vigie.analysis import TrendTracker, linear_slope  # noqa: E402
from vigie.analysis.rules import Alert, RuleEngine  # noqa: E402
from vigie.config import FALLBACK, Config, _deep_merge, load_config  # noqa: E402
from vigie.database import Database, Event, Sample  # noqa: E402
from vigie.diagnostics.journal import JournalScanner  # noqa: E402
from vigie.diagnostics.report import render_html  # noqa: E402
from vigie.monitoring.cpu import CpuSnapshot  # noqa: E402
from vigie.monitoring.disk import DiskSnapshot  # noqa: E402
from vigie.monitoring.displays import Display, DisplaysSnapshot  # noqa: E402
from vigie.monitoring.engine import Snapshot  # noqa: E402
from vigie.monitoring.gpu import GpuSnapshot  # noqa: E402
from vigie.monitoring.memory import MemorySnapshot  # noqa: E402
from vigie.monitoring.processes import AppGroup  # noqa: E402
from vigie.recovery import actions  # noqa: E402
from vigie.util import anonymize, human_mb  # noqa: E402


# --- fabriques de données synthétiques --------------------------------------
def make_memory(**overrides) -> MemorySnapshot:
    base = dict(
        total_mb=15535,
        used_mb=8000,
        available_mb=7500,
        percent=51.0,
        free_mb=2000,
        cached_mb=1500,
        buffers_mb=200,
        shared_mb=200,
        reclaimable_mb=1700,
        swap_total_mb=1956,
        swap_used_mb=200,
        swap_percent=10.0,
        swap_in_kbs=0.0,
        swap_out_kbs=0.0,
        pressure_some_avg10=0.5,
        pressure_full_avg10=0.1,
        pressure_available=True,
        oom_kills=0,
    )
    base.update(overrides)
    return MemorySnapshot(**base)


def make_cpu(**overrides) -> CpuSnapshot:
    base = dict(
        percent=20.0,
        percpu=[20.0] * 8,
        load1=1.0,
        load5=1.0,
        load15=1.0,
        freq_current_mhz=2400.0,
        freq_min_mhz=400.0,
        freq_max_mhz=4500.0,
        package_temp_c=50.0,
        core_temps_c={"Core 0": 50.0},
        fan_rpm=2000,
        throttled=False,
        throttle_reason="",
        cores=8,
    )
    base.update(overrides)
    return CpuSnapshot(**base)


def make_gpu(**overrides) -> GpuSnapshot:
    base = dict(
        model="Intel Arc 130V (Xe2, Lunar Lake)",
        pci_id="8086:64a0",
        driver="xe",
        mesa_version="25.2.8",
        cur_freq_mhz=400,
        act_freq_mhz=0,
        max_freq_mhz=1850,
        min_freq_mhz=400,
        idle=True,
        temperature_c=45.0,
        error_count=0,
        recent_errors=[],
        resets=0,
        available=True,
        notes=[],
    )
    base.update(overrides)
    return GpuSnapshot(**base)


def make_displays(count_enabled: int = 3, count_connected: int = 3, issues=None) -> DisplaysSnapshot:
    displays = []
    for index in range(count_connected):
        displays.append(
            Display(
                connector=f"DP-{index + 1}",
                status="connected",
                enabled=index < count_enabled,
                resolution="1920x1080",
                refresh_hz=60.0,
                internal=False,
            )
        )
    return DisplaysSnapshot(
        session_type="wayland",
        desktop="zorin:GNOME",
        displays=displays,
        issues=list(issues or []),
    )


def make_disk(**overrides) -> DiskSnapshot:
    base = dict(
        mount="/",
        total_gb=465.0,
        used_gb=200.0,
        free_gb=250.0,
        free_percent=52.0,
        read_mbs=0.5,
        write_mbs=0.2,
        read_iops=10.0,
        write_iops=5.0,
        busy_percent=2.0,
        io_pressure_some=1.0,
        io_pressure_full=0.5,
        nvme_temp_c=48.0,
        nvme_wear_percent=1.2,
        io_errors=0,
        notes=[],
    )
    base.update(overrides)
    return DiskSnapshot(**base)


def make_snapshot(**overrides) -> Snapshot:
    base = dict(
        ts=time.time(),
        memory=make_memory(),
        cpu=make_cpu(),
        gpu=make_gpu(),
        displays=make_displays(),
        disk=make_disk(),
        processes=[],
        groups=[
            AppGroup(app="Opera", pids=[100], rss_mb=1200, cpu_percent=5.0, processes=10, probe="non mesurable"),
        ],
        health_score=90,
        health_label="Bon",
        health_reasons=[],
    )
    base.update(overrides)
    return Snapshot(**base)


# --- configuration ---------------------------------------------------------
class ConfigTests(unittest.TestCase):
    def test_fallback_contains_required_sections(self) -> None:
        for section in ("general", "protection", "thresholds", "watchlist", "recovery", "diagnostics"):
            self.assertIn(section, FALLBACK)

    def test_deep_merge_preserves_defaults(self) -> None:
        merged = _deep_merge({"a": {"b": 1, "c": 2}}, {"a": {"b": 5}})
        self.assertEqual(merged["a"], {"b": 5, "c": 2})

    def test_inverted_thresholds_are_corrected(self) -> None:
        config = Config(data=_deep_merge(FALLBACK, {"thresholds": {"memory": {"warn_percent": 95, "critical_percent": 80}}}))
        from vigie.config import _validate

        _validate(config)
        self.assertLess(
            config.threshold("memory", "warn_percent", 0),
            config.threshold("memory", "critical_percent", 100),
        )
        self.assertTrue(config.warnings)

    def test_interval_bounds(self) -> None:
        config = Config(data=_deep_merge(FALLBACK, {"general": {"interval_seconds": 0}}))
        from vigie.config import _validate

        _validate(config)
        self.assertGreaterEqual(config.normal_interval, 1.0)

    def test_corrections_disabled_by_flag_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            flag = Path(tmp) / "CORRECTIONS_DISABLED"
            with mock.patch.object(actions.paths, "corrections_flag", return_value=flag):
                config = load_config()
                self.assertTrue(config.corrections_allowed)
                flag.write_text("stop", encoding="utf-8")
                self.assertFalse(config.corrections_allowed)


# --- base de données -------------------------------------------------------
class DatabaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "test.db")

    def tearDown(self) -> None:
        self.db.close()
        self.tmp.cleanup()

    def test_event_roundtrip(self) -> None:
        self.db.add_event(
            Event(ts=time.time(), category="memory", severity="warning", message="test", values={"a": 1})
        )
        events = self.db.recent_events(limit=5)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].values, {"a": 1})

    def test_sample_and_stats(self) -> None:
        self.db.add_sample(
            Sample(
                ts=time.time(),
                mem_percent=90.0,
                mem_used_mb=14000,
                mem_avail_mb=1500,
                swap_percent=80.0,
                swap_used_mb=1500,
                swap_in_kbs=10.0,
                swap_out_kbs=20.0,
                cpu_percent=30.0,
                load1=2.0,
            )
        )
        self.assertEqual(self.db.count("samples"), 1)
        self.assertIsNotNone(self.db.last_sample())

    def test_prune_removes_old_rows(self) -> None:
        old = time.time() - 40 * 86400
        self.db.add_event(Event(ts=old, category="memory", severity="info", message="vieux"))
        self.db.add_event(Event(ts=time.time(), category="memory", severity="info", message="récent"))
        removed = self.db.prune(retention_days=14)
        self.assertEqual(removed, 1)
        self.assertEqual(self.db.count("events"), 1)

    def test_meta_roundtrip(self) -> None:
        self.db.set_meta("clé", {"valeur": 42})
        self.assertEqual(self.db.get_meta("clé"), {"valeur": 42})


# --- analyse de tendance ---------------------------------------------------
class TrendTests(unittest.TestCase):
    def test_linear_slope_simple(self) -> None:
        slope = linear_slope([(0, 0), (1, 10), (2, 20), (3, 30)])
        self.assertAlmostEqual(slope, 10.0, places=6)

    def test_tracker_detects_growth(self) -> None:
        tracker = TrendTracker(window_minutes=120)
        start = time.time() - 15 * 60
        for minute in range(16):
            tracker.add("Drift", start + minute * 60, 500 + minute * 60)
        result = tracker.analyse("Drift")
        self.assertIsNotNone(result)
        assert result is not None
        self.assertGreater(result.slope_mb_per_min, 50)
        self.assertTrue(result.growing)

    def test_tracker_ignores_stable_app(self) -> None:
        tracker = TrendTracker(window_minutes=120)
        start = time.time() - 10 * 60
        for minute in range(11):
            tracker.add("Firefox", start + minute * 60, 800)
        result = tracker.analyse("Firefox")
        assert result is not None
        self.assertLess(abs(result.slope_mb_per_min), 1.0)


# --- règles ---------------------------------------------------------------
class RuleTests(unittest.TestCase):
    def test_memory_critical_alert(self) -> None:
        config = Config(data=FALLBACK)
        snapshot = make_snapshot(
            memory=make_memory(percent=96.0, available_mb=400, used_mb=15000, pressure_some_avg10=40.0)
        )
        alerts = RuleEngine(config).evaluate(snapshot)
        severities = {alert.category: alert.severity for alert in alerts}
        self.assertEqual(severities.get("memory"), "critical")

    def test_swap_saturation_alert(self) -> None:
        config = Config(data=FALLBACK)
        snapshot = make_snapshot(memory=make_memory(swap_percent=99.0, swap_used_mb=1950, swap_out_kbs=20000))
        alerts = RuleEngine(config).evaluate(snapshot)
        categories = {alert.category for alert in alerts}
        self.assertIn("swap", categories)
        self.assertTrue(any(alert.severity == "critical" for alert in alerts if alert.category == "swap"))

    def test_no_alert_on_healthy_system(self) -> None:
        config = Config(data=FALLBACK)
        snapshot = make_snapshot()
        alerts = RuleEngine(config).evaluate(snapshot)
        self.assertEqual([alert for alert in alerts if alert.severity == "critical"], [])

    def test_leak_rule_requires_window(self) -> None:
        from vigie.analysis import TrendResult

        config = Config(data=FALLBACK)
        snapshot = make_snapshot()
        assert snapshot.groups
        trend = TrendResult(
            slope_mb_per_min=120.0,
            first_mb=600.0,
            last_mb=1400.0,
            window_minutes=20.0,
            samples=20,
            growing=True,
            projected_mb_30min=5000.0,
        )
        alerts = RuleEngine(config).evaluate(snapshot, {"Opera": trend})
        self.assertTrue(any(alert.category == "leak" for alert in alerts))

    def test_unresponsive_alert_only_when_measured(self) -> None:
        config = Config(data=FALLBACK)
        group = AppGroup(app="Opera", pids=[1], rss_mb=1000, processes=5, unresponsive=True, probe="figée")
        alerts = RuleEngine(config).evaluate(make_snapshot(groups=[group]))
        self.assertTrue(any(alert.category == "unresponsive" for alert in alerts))

    def test_cooldown_prevents_duplicates(self) -> None:
        config = Config(data=FALLBACK)
        engine = RuleEngine(config, cooldown_seconds=600)
        snapshot = make_snapshot(memory=make_memory(percent=99.0, available_mb=100))
        first = engine.evaluate(snapshot)
        second = engine.evaluate(snapshot)
        self.assertTrue(first)
        self.assertEqual(second, [])

    def test_critical_display_mismatch(self) -> None:
        config = Config(data=FALLBACK)
        snapshot = make_snapshot(displays=make_displays(count_enabled=2, count_connected=2))
        alerts = RuleEngine(config).evaluate(snapshot)
        self.assertTrue(any(alert.category == "display" for alert in alerts))

    def test_blocked_process_alert(self) -> None:
        config = Config(data=FALLBACK)
        group = AppGroup(app="Drift", pids=[9], blocking=True, blocking_seconds=75.0, processes=1)
        alerts = RuleEngine(config).evaluate(make_snapshot(groups=[group]))
        self.assertTrue(any(alert.category == "blocked" for alert in alerts))


# --- protections de récupération ------------------------------------------
class RecoverySafetyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = load_config()
        self.context = actions.ActionContext(config=self.config, dry_run=True)

    def test_drift_is_never_restarted(self) -> None:
        reason = actions._refuse_app("Drift", self.config, confirmed=True)
        self.assertIsNotNone(reason)
        self.assertIn("protégée", reason or "")

    def test_gnome_shell_is_protected(self) -> None:
        self.assertIsNotNone(actions._refuse_app("GNOME Shell", self.config, confirmed=True))

    def test_application_requires_confirmation(self) -> None:
        reason = actions._refuse_app("Opera", self.config, confirmed=False)
        self.assertIn("confirmation", reason or "")

    def test_confirmed_application_stop_is_allowed(self) -> None:
        self.assertIsNone(actions._refuse_app("Opera", self.config, confirmed=True))

    def test_restart_not_configured_is_refused(self) -> None:
        outcome = actions.restart_app("Opera", [1], self.config, dry_run=False, confirmed=False)
        self.assertFalse(outcome.success)
        self.assertFalse(outcome.executed)

    def test_graceful_stop_dry_run_sends_nothing(self) -> None:
        with mock.patch("os.kill") as kill:
            outcome = actions.graceful_stop_app("Opera", [123], self.config, dry_run=True, confirmed=True)
            kill.assert_not_called()
        self.assertTrue(outcome.success)
        self.assertTrue(outcome.dry_run)

    def test_purge_only_touches_own_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            own = Path(tmp) / "vigie"
            (own / "tmp").mkdir(parents=True)
            (own / "logs").mkdir(parents=True)
            (own / "reports").mkdir(parents=True)
            old_file = own / "tmp" / "vieux.tmp"
            old_file.write_text("x", encoding="utf-8")
            os.utime(old_file, (time.time() - 7200, time.time() - 7200))
            outside = Path(tmp) / "personnel.txt"
            outside.write_text("important", encoding="utf-8")

            with mock.patch.object(actions.paths, "tmp_dir", return_value=own / "tmp"), mock.patch.object(
                actions.paths, "log_dir", return_value=own / "logs"
            ), mock.patch.object(actions.paths, "report_dir", return_value=own / "reports"), mock.patch.object(
                actions.paths, "data_dir", return_value=own
            ), mock.patch.object(
                actions.paths, "state_dir", return_value=own
            ):
                outcome = actions.purge_own_temp(self.context)
            self.assertTrue(outcome.dry_run)
            self.assertTrue(old_file.exists(), "le mode simulation ne doit rien supprimer")
            self.assertTrue(outside.exists())

    def test_real_purge_keeps_foreign_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            own = Path(tmp) / "vigie"
            (own / "tmp").mkdir(parents=True)
            old_file = own / "tmp" / "vieux.tmp"
            old_file.write_text("x", encoding="utf-8")
            os.utime(old_file, (time.time() - 7200, time.time() - 7200))
            foreign = Path(tmp) / "projet-drift.dv"
            foreign.write_text("montage", encoding="utf-8")
            context = actions.ActionContext(config=self.config, dry_run=False)
            with mock.patch.object(actions.paths, "tmp_dir", return_value=own / "tmp"), mock.patch.object(
                actions.paths, "log_dir", return_value=own / "logs"
            ), mock.patch.object(actions.paths, "report_dir", return_value=own / "reports"), mock.patch.object(
                actions.paths, "data_dir", return_value=own
            ), mock.patch.object(
                actions.paths, "state_dir", return_value=own
            ):
                actions.purge_own_temp(context)
            self.assertFalse(old_file.exists())
            self.assertTrue(foreign.exists())

    def test_gc_self_is_harmless(self) -> None:
        outcome = actions.gc_self(self.context)
        self.assertTrue(outcome.success)


# --- journaux, rapports, utilitaires --------------------------------------
class JournalTests(unittest.TestCase):
    def test_parse_classifies_lines(self) -> None:
        scanner = JournalScanner()
        output = "\n".join(
            [
                "2026-12-03T14:06:22+0100 florian kernel: oom-kill:constraint=CONSTRAINT_NONE",
                "2026-12-03T14:07:00+0100 florian kernel: xe 0000:00:02.0: [drm] *ERROR* [CRTC:150:pipe A] DSB 0 poll error",
                "2026-12-03T14:08:00+0100 florian gnome-shell[2951]: assertion 'window->stack_position' failed",
                "2026-12-03T14:09:00+0100 florian kernel: I/O error, dev nvme0n1, sector 12345",
                "2026-12-03T14:10:00+0100 florian kernel: bruit sans intérêt",
            ]
        )
        findings = scanner._parse(output, "kernel")
        categories = {finding.category for finding in findings}
        self.assertIn("oom", categories)
        self.assertIn("gpu", categories)
        self.assertIn("wayland", categories)
        self.assertIn("disk", categories)
        self.assertNotIn("bruit", " ".join(f.message for f in findings).lower())

    def test_deduplicate_groups_identical_messages(self) -> None:
        scanner = JournalScanner()
        line = "2026-12-03T14:06:22+0100 florian kernel: oom-kill:constraint=CONSTRAINT_NONE"
        findings = scanner._deduplicate(scanner._parse("\n".join([line, line, line]), "kernel"))
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].occurrences, 3)


class UtilTests(unittest.TestCase):
    def test_anonymize_removes_urls_and_paths(self) -> None:
        text = "Voir https://exemple.fr/page et /home/florian/secret avec moi@exemple.fr"
        result = anonymize(text)
        self.assertNotIn("http", result)
        self.assertNotIn("florian", result)
        self.assertNotIn("moi@exemple.fr", result)

    def test_human_mb(self) -> None:
        self.assertEqual(human_mb(512), "512 Mio")
        self.assertEqual(human_mb(2048), "2.0 Gio")


class ReportTests(unittest.TestCase):
    def test_html_contains_sections(self) -> None:
        data = {
            "generated_at": "2026-12-04 10:00:00",
            "period_hours": 24,
            "profile": {
                "distribution": "Zorin OS 18.2",
                "kernel": "7.0.0-44-generic",
                "session": "wayland",
                "desktop": "zorin:GNOME",
                "cpu": "Intel Core Ultra 5 226V",
                "memory_total_gb": 15.5,
                "swap_total_gb": 1.9,
                "gpu": "Intel Arc 130V",
                "driver": "xe",
                "mesa": "25.2.8",
                "screens": ["DP-5 1920x1080 (actif)"],
            },
            "counts": {"samples": 10, "events": 2, "incidents": 1, "actions": 3},
            "events": [
                {
                    "date": "2026-12-03 19:43:51",
                    "severity": "critical",
                    "category": "memory",
                    "message": "Mémoire critique",
                    "recommendation": "Fermer des applications",
                }
            ],
            "samples": [],
            "incidents": [],
            "actions": [],
            "boots": [],
            "journal_findings": [],
            "recommendations": ["Réduire la charge mémoire"],
            "privacy_note": "Aucune donnée personnelle.",
            "generator": "Vigie 1.0.0",
        }
        html = render_html(data)
        self.assertIn("Rapport de diagnostic Vigie", html)
        self.assertIn("Zorin OS 18.2", html)
        self.assertIn("Actions recommandées", html)
        self.assertIn("Mémoire critique", html)

    def test_html_escapes_content(self) -> None:
        data = {
            "generated_at": "x",
            "profile": {},
            "counts": {},
            "events": [{"date": "x", "severity": "info", "category": "test", "message": "<script>alert(1)</script>"}],
            "recommendations": [],
            "boots": [],
            "journal_findings": [],
        }
        html = render_html(data)
        self.assertNotIn("<script>alert(1)</script>", html)


class BootAuditTests(unittest.TestCase):
    def test_parse_list_boots_line(self) -> None:
        from vigie.diagnostics.timeline import _parse_boot_line

        line = " -1 f5a240b8af8841a992d345db03d4efa7 Thu 2026-12-03 08:56:49 CET Thu 2026-12-03 20:17:09 CET"
        record = _parse_boot_line(line)
        self.assertIsNotNone(record)
        assert record is not None
        self.assertEqual(record.index, -1)
        self.assertAlmostEqual(record.duration_seconds, 11 * 3600 + 20 * 60 + 20, delta=1)

    def test_running_boot_is_never_suspicious(self) -> None:
        from vigie.diagnostics.timeline import BootRecord

        record = BootRecord(
            index=0,
            boot_id="a" * 32,
            first_ts=time.time() - 60,
            last_ts=time.time(),
            clean_shutdown=True,
            duration_seconds=60,
            running=True,
        )
        self.assertFalse(record.suspicious)

    def test_short_or_dirty_boot_is_suspicious(self) -> None:
        from vigie.diagnostics.timeline import BootRecord

        crash = BootRecord(
            index=-5,
            boot_id="b" * 32,
            first_ts=time.time() - 7200,
            last_ts=time.time() - 7000,
            clean_shutdown=False,
            duration_seconds=1.0,
        )
        self.assertTrue(crash.suspicious)


class ProcessControlTests(unittest.TestCase):
    """Arrêt manuel de processus : garde-fous et journalisation."""

    def _spawn_sleep(self, ignore_term: bool = False):
        import subprocess

        command = ["bash", "-c", 'trap "" TERM; sleep 30'] if ignore_term else ["sleep", "30"]
        process = subprocess.Popen(command)

        def _cleanup() -> None:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=5)

        self.addCleanup(_cleanup)
        time.sleep(0.2)
        return process

    def test_pid_1_is_refused(self) -> None:
        from vigie.process_control import can_terminate, terminate

        allowed, reason = can_terminate(1)
        self.assertFalse(allowed)
        self.assertIn("vital", reason)
        self.assertFalse(terminate(1, dry_run=True).ok)

    def test_self_is_refused(self) -> None:
        from vigie.process_control import can_terminate

        allowed, reason = can_terminate(os.getpid())
        self.assertFalse(allowed)
        self.assertIn("lui-même", reason)

    def test_protected_app_is_refused(self) -> None:
        from vigie.process_control import can_terminate

        allowed, reason = can_terminate(os.getpid() + 1, app="Drift")
        self.assertFalse(allowed)
        self.assertIn("charte", reason)

    def test_compositor_is_protected(self) -> None:
        from vigie import process_control

        self.assertIn("gnome-shell", process_control.PROTECTED_NAMES)
        self.assertIn("mutter", process_control.PROTECTED_NAMES)
        self.assertIn("xorg", process_control.PROTECTED_NAMES)

    def test_dry_run_sends_nothing(self) -> None:
        from vigie.process_control import terminate

        process = self._spawn_sleep()
        result = terminate(process.pid, dry_run=True)
        self.assertTrue(result.ok)
        self.assertTrue(result.dry_run)
        self.assertIn("simulation", result.detail)
        self.assertIsNone(process.poll(), "la simulation ne doit pas arrêter le processus")

    def test_terminate_stops_process(self) -> None:
        from vigie.process_control import terminate

        process = self._spawn_sleep()
        result = terminate(process.pid, wait_seconds=5)
        self.assertTrue(result.ok, result.detail)
        self.assertEqual(result.signal_used, "SIGTERM")
        process.wait(timeout=5)
        self.assertIsNotNone(process.poll())

    def test_force_uses_sigkill(self) -> None:
        from vigie.process_control import terminate

        process = self._spawn_sleep(ignore_term=True)
        result = terminate(process.pid, force=True)
        self.assertTrue(result.ok, result.detail)
        self.assertEqual(result.signal_used, "SIGKILL")
        process.wait(timeout=5)
        self.assertIsNotNone(process.poll())

    def test_unterminable_process_is_reported(self) -> None:
        from vigie.process_control import terminate

        result = terminate(999999, dry_run=True)
        self.assertFalse(result.ok)
        self.assertIn("introuvable", result.detail)


class UpdatesTests(unittest.TestCase):
    """Lecture seule des mises à jour : aucune installation."""

    APT = """En train de lister… Effectuez « apt list --upgradable » pour voir les paquets qui peuvent être mis à jour.
libnftables1/noble-updates 1.0.9-1ubuntu0.2 amd64 [pouvant être mis à jour depuis : 1.0.9-1ubuntu0.1]
nftables/noble-updates 1.0.9-1ubuntu0.2 amd64 [pouvant être mis à jour depuis : 1.0.9-1ubuntu0.1]
"""

    def test_apt_parsing(self) -> None:
        from vigie import updates

        completed = mock.Mock(returncode=0, stdout=self.APT, stderr="")
        with mock.patch.object(updates, "run", return_value=completed) as runner:
            entries, error = updates.check_apt()
        self.assertIsNone(error)
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0].name, "libnftables1")
        self.assertEqual(entries[0].current, "1.0.9-1ubuntu0.1")
        command = runner.call_args[0][0]
        self.assertEqual(command[:3], ["apt", "list", "--upgradable"])
        self.assertFalse(any("install" in part or "upgrade" in part for part in command))

    def test_flatpak_parsing(self) -> None:
        from vigie import updates

        completed = mock.Mock(returncode=0, stdout="org.winehq.Wine.gecko\tstable-25.08\n", stderr="")
        with mock.patch.object(updates, "run", return_value=completed):
            entries, error = updates.check_flatpak()
        self.assertIsNone(error)
        self.assertEqual(entries[0].name, "org.winehq.Wine.gecko")

    def test_snap_parsing(self) -> None:
        from vigie import updates

        output = "Name  Version  Rev  Size  Publisher  Notes\ncore22  20261106  3177  77.6MB  canonical**  base\n"
        completed = mock.Mock(returncode=0, stdout=output, stderr="")
        with mock.patch.object(updates, "run", return_value=completed):
            entries, error = updates.check_snap()
        self.assertIsNone(error)
        self.assertEqual(entries[0].name, "core22")
        self.assertEqual(entries[0].version, "20261106")

    def test_errors_are_captured_not_raised(self) -> None:
        from vigie import updates

        with mock.patch.object(updates, "run", side_effect=RuntimeError("panne")), mock.patch.object(
            updates, "check_apt", side_effect=RuntimeError("panne")
        ):
            report = updates.check_updates()
        self.assertTrue(report.errors)

    def test_hints_are_never_executed(self) -> None:
        from vigie import updates

        for source in ("apt", "flatpak", "snap"):
            hint = updates.update_hint(source)
            self.assertTrue(hint)
            self.assertIn(source if source != "snap" else "snap", hint)
        self.assertEqual(updates.update_hint("inconnu"), "")

    def test_counts_by_source(self) -> None:
        from vigie.updates import UpdateEntry, UpdatesReport

        report = UpdatesReport(
            entries=[
                UpdateEntry("apt", "a"),
                UpdateEntry("apt", "b"),
                UpdateEntry("flatpak", "c"),
            ]
        )
        self.assertEqual(report.count, 3)
        self.assertEqual(report.by_source(), {"apt": 2, "flatpak": 1})


class DictationTests(unittest.TestCase):
    """Dictée vocale : détection honnête des moteurs disponibles."""

    def test_engine_detection_uses_binaries(self) -> None:
        from vigie.dictation import ENGINES

        whisper = next(engine for engine in ENGINES if engine.name == "whisper.cpp")
        with mock.patch("vigie.dictation.shutil.which", return_value="/usr/bin/whisper-cli"):
            self.assertTrue(whisper.available())
        with mock.patch("vigie.dictation.shutil.which", return_value=None):
            self.assertFalse(whisper.available())

    def test_describe_state_when_nothing_installed(self) -> None:
        from vigie import dictation

        with mock.patch.object(dictation, "detect_capture", return_value="pw-record"), mock.patch.object(
            dictation, "detect_engines", return_value=[]
        ):
            state = dictation.describe_state()
        self.assertFalse(state["ready"])
        self.assertIn("Aucun moteur", state["hint"])

    def test_dictate_without_engine_explains_install(self) -> None:
        from vigie import dictation

        with mock.patch.object(dictation, "detect_engines", return_value=[]):
            result = dictation.dictate()
        self.assertFalse(result.ok)
        self.assertIn("whisper.cpp", result.detail)

    def test_record_without_backend_fails_cleanly(self) -> None:
        from vigie import dictation

        with mock.patch.object(dictation, "detect_capture", return_value=None):
            audio, detail = dictation.record(1)
        self.assertIsNone(audio)
        self.assertIn("capture", detail)

    def test_unknown_engine_is_reported(self) -> None:
        from vigie.dictation import Engine, transcribe

        audio = Path(tempfile.mkdtemp()) / "x.wav"
        audio.write_bytes(b"RIFF")
        text, error = transcribe(audio, Engine(name="inconnu", label="?", kind="python", module="x"))
        self.assertEqual(text, "")
        self.assertIn("inconnu", error)


class SilenceRecordingTests(unittest.TestCase):
    """Dictée sans durée imposée : l'écoute s'arrête sur le silence."""

    def _stream(self, quiet: int, loud: int = 0, tail: int = 0, amplitude: int = 9000):
        import io
        import struct

        from vigie import dictation

        silence = b"\x00" * dictation.FRAME_BYTES
        voices = struct.pack(f"<{dictation.FRAME_BYTES // 2}h", *[amplitude] * (dictation.FRAME_BYTES // 2))
        return io.BytesIO(silence * quiet + voices * loud + silence * tail)

    def test_speech_then_silence_stops(self) -> None:
        from vigie import dictation

        audio, detail, seconds = dictation.record_until_silence(
            stream=self._stream(quiet=5, loud=5, tail=40),
            silence_seconds=1.2,
            start_timeout=8,
            max_seconds=120,
        )
        self.assertIsNotNone(audio)
        self.assertEqual(detail, "silence détecté")
        # 5 trames de voix + un demi-silence final : aucune durée fixe imposée.
        self.assertLess(seconds, 3.0)
        with wave.open(str(audio), "rb") as opened:
            self.assertEqual(opened.getnchannels(), 1)
            self.assertEqual(opened.getframerate(), dictation.SAMPLE_RATE)
            self.assertGreater(opened.getnframes(), 0)
        audio.unlink()

    def test_silence_only_gives_up(self) -> None:
        from vigie import dictation

        audio, detail, seconds = dictation.record_until_silence(
            stream=self._stream(quiet=40), start_timeout=0.5, max_seconds=120
        )
        self.assertEqual(detail, "aucune parole détectée")
        self.assertAlmostEqual(seconds, 0.5, places=1)
        if audio is not None:
            audio.unlink()

    def test_ceiling_is_respected(self) -> None:
        from vigie import dictation

        audio, detail, seconds = dictation.record_until_silence(
            stream=self._stream(quiet=0, loud=200, amplitude=9000),
            threshold=500,
            start_timeout=8,
            max_seconds=1.0,
        )
        self.assertEqual(detail, "plafond d'enregistrement atteint")
        self.assertAlmostEqual(seconds, 1.0, places=1)
        if audio is not None:
            audio.unlink()

    def test_tick_reports_progress(self) -> None:
        from vigie import dictation

        seen: list[tuple[float, bool]] = []
        audio, _detail, _seconds = dictation.record_until_silence(
            stream=self._stream(quiet=5, loud=5, tail=40),
            on_tick=lambda elapsed, speech: seen.append((elapsed, speech)),
        )
        self.assertTrue(seen)
        self.assertTrue(any(speech for _elapsed, speech in seen))
        if audio is not None:
            audio.unlink()


class KeymapTests(unittest.TestCase):
    """Disposition réelle traduite pour `ydotool type` (table américaine)."""

    def setUp(self) -> None:
        from vigie import keymap

        self.keymap = keymap
        self.layout = keymap.Layout(
            chars={
                "a": (16, 0),   # touche « q » américaine
                "b": (48, 0),
                "é": (3, 0),    # touche « 2 » américaine
                "A": (16, 1),   # Maj + « q »
                "?": (50, 1),   # Maj + « m » sur un clavier français
                "€": (18, 4),   # AltGr : hors de portée de `ydotool type`
                "B": (48, 1),
                " ": (57, 0),
                ".": (52, 0),
            },
            dead={"dead_circumflex": (26, 0)},
            source="test",
        )

    def test_letter_maps_through_american_table(self) -> None:
        self.assertEqual(self.keymap._token("a", self.layout), "q")
        self.assertEqual(self.keymap._token("b", self.layout), "b")

    def test_accent_maps_to_its_american_key(self) -> None:
        self.assertEqual(self.keymap._token("é", self.layout), "2")

    def test_uppercase_letter_uses_shifted_american_letter(self) -> None:
        self.assertEqual(self.keymap._token("A", self.layout), "Q")

    def test_altgr_character_is_unreachable(self) -> None:
        self.assertIsNone(self.keymap._token("€", self.layout))

    def test_translate_keeps_text_readable(self) -> None:
        with mock.patch("vigie.keymap.read_layout", return_value=self.layout):
            texte, missing, _approximated = self.keymap.translate("Bé a…")
        self.assertNotIn("é", texte)          # accent remplacé par sa touche US
        self.assertIn("2", texte)
        self.assertNotIn("…", texte)          # points de suspension remplacés
        self.assertIn("...", texte)
        self.assertEqual(missing, [])

    def test_unknown_character_is_reported(self) -> None:
        with mock.patch("vigie.keymap.read_layout", return_value=self.layout):
            _texte, missing, _approx = self.keymap.translate("\U0010FFFD")
        self.assertEqual(len(missing), 1)

    def test_unavailable_without_layout(self) -> None:
        """Sans xmodmap exploitable, la frappe littérale reprend la main."""
        from vigie import keymap as keymap_module

        with mock.patch(
            "vigie.keymap.run",
            return_value=mock.Mock(returncode=1, stdout="", stderr="xmodmap: not found"),
        ):
            keymap_module.read_layout(refresh=True)
            ok, detail = keymap_module.available()
        self.assertFalse(ok)
        self.assertIn("illisible", detail)
        keymap_module.read_layout(refresh=True)


class OwnWindowTests(unittest.TestCase):
    """Le titre d'une fenêtre ne fait pas d'elle une fenêtre de Vigie."""

    def test_terminal_is_never_our_window(self) -> None:
        from vigie.typing import is_own_window

        self.assertFalse(is_own_window("gnome-terminal-server", ">> Vigie system monitor"))
        self.assertFalse(is_own_window("org.gnome.Console", "Vigie"))
        self.assertFalse(is_own_window("Alacritty", "vigie"))

    def test_browser_tab_title_is_not_our_window(self) -> None:
        from vigie.typing import is_own_window

        self.assertFalse(is_own_window("firefox", "Vigie - GitHub"))
        self.assertFalse(is_own_window("org.gnome.TextEditor", "vigie.md"))

    def test_our_own_app_is_detected(self) -> None:
        from vigie.typing import is_own_window

        self.assertTrue(is_own_window("fr.vigie.Vigie", "Vigie"))
        self.assertTrue(is_own_window("vigie", "Préférences"))


class DeliveryTests(unittest.TestCase):
    """Livraison : AT-SPI, puis clavier, puis parole — sans jamais lever."""

    def _config(self, **values):
        class _Config:
            def __init__(self, data):
                self.data = data

            def get(self, key, default=None):
                return self.data.get(key, default)

        return _Config(values)

    def test_writes_then_speaks(self) -> None:
        from vigie import delivery

        calls = []

        def fake_write(text, config=None):
            calls.append(("write", text))
            return True, "AT-SPI"

        def fake_speak(text, config=None, **kwargs):
            calls.append(("speak", text))
            return True, "12 caractères lus"

        with mock.patch("vigie.delivery.write_text", side_effect=fake_write), mock.patch(
            "vigie.notifications.voice.speak_text", side_effect=fake_speak
        ):
            result = delivery.deliver("Bonjour à tous", self._config(**{"dictation.speak_transcript": True}))
        self.assertTrue(result.ok)
        self.assertTrue(result.written and result.spoken)
        self.assertEqual([name for name, _ in calls], ["write", "speak"])

    def test_speech_disabled_by_setting(self) -> None:
        from vigie import delivery

        with mock.patch("vigie.delivery.write_text", return_value=(True, "AT-SPI")), mock.patch(
            "vigie.notifications.voice.speak_text"
        ) as speaker:
            result = delivery.deliver("Bonjour", self._config(**{"dictation.speak_transcript": False}))
        speaker.assert_not_called()
        self.assertFalse(result.spoken)
        self.assertTrue(result.written)

    def test_speaks_even_when_writing_fails(self) -> None:
        """Un éditeur qui refuse le texte ne doit pas rendre la dictée muette."""
        from vigie import delivery

        with mock.patch("vigie.delivery.write_text", return_value=(False, "champ non modifiable")), mock.patch(
            "vigie.notifications.voice.speak_text", return_value=(True, "lu")
        ):
            result = delivery.deliver("Bonjour", self._config(**{"dictation.speak_transcript": True}))
        self.assertFalse(result.written)
        self.assertTrue(result.spoken)
        self.assertIn("champ non modifiable", result.summary())

    def test_empty_text_is_not_sent(self) -> None:
        from vigie import delivery

        with mock.patch("vigie.delivery.write_text") as writer:
            result = delivery.deliver("   ", self._config())
        writer.assert_not_called()
        self.assertFalse(result.ok)

    def test_write_disabled(self) -> None:
        from vigie import delivery

        with mock.patch("vigie.delivery.write_text") as writer, mock.patch(
            "vigie.notifications.voice.speak_text", return_value=(True, "lu")
        ):
            result = delivery.deliver(
                "Bonjour", self._config(**{"dictation.speak_transcript": True}), write=False
            )
        writer.assert_not_called()
        self.assertIn("écriture désactivée", result.write_detail)
        self.assertTrue(result.spoken)


class DictationDeliveryWiringTests(unittest.TestCase):
    """`vigie dictate` écrit **et** prononce, une seule fois."""

    def _args(self, **overrides):
        base = dict(
            target=False, state=False, seconds=None, engine=None, ask=False,
            speak=False, type=False, no_type=False, notify=False,
        )
        base.update(overrides)
        return mock.Mock(**base)

    def test_dictate_writes_and_speaks(self) -> None:
        from vigie import cli, delivery

        result = mock.Mock(ok=True, text="Bonjour à tous", engine="vosk", seconds=2.0)
        delivered = delivery.Delivery(
            text="Bonjour à tous", written=True, write_detail="AT-SPI", spoken=True, speak_detail="14 caractères lus"
        )
        config = {"dictation.type_into_field": True, "dictation.speak_transcript": True,
                  "dictation.notify": False, "dictation.then_ask": False, "ai.speak": False}
        with mock.patch("vigie.dictation.describe_state", return_value={"ready": True, "engines": ["vosk"], "hint": ""}),              mock.patch("vigie.dictation.dictate", return_value=result),              mock.patch("vigie.delivery.deliver", return_value=delivered) as deliverer,              mock.patch("vigie.config.load_config", return_value=config):
            code = cli.cmd_dictate(self._args())
        self.assertEqual(code, 0)
        self.assertEqual(deliverer.call_count, 1)
        self.assertEqual(deliverer.call_args[0][0], "Bonjour à tous")
        self.assertTrue(deliverer.call_args.kwargs["write"])
        self.assertIsNone(deliverer.call_args.kwargs["speak"])

    def test_no_type_still_reads(self) -> None:
        from vigie import cli, delivery

        result = mock.Mock(ok=True, text="Bonjour", engine="vosk", seconds=1.0)
        delivered = delivery.Delivery(text="Bonjour", written=False, write_detail="écriture désactivée", spoken=True)
        config = {"dictation.type_into_field": True, "dictation.speak_transcript": True,
                  "dictation.notify": False, "dictation.then_ask": False, "ai.speak": False}
        with mock.patch("vigie.dictation.describe_state", return_value={"ready": True, "engines": ["vosk"], "hint": ""}),              mock.patch("vigie.dictation.dictate", return_value=result),              mock.patch("vigie.delivery.deliver", return_value=delivered) as deliverer,              mock.patch("vigie.config.load_config", return_value=config):
            code = cli.cmd_dictate(self._args(no_type=True))
        self.assertEqual(code, 0)
        self.assertFalse(deliverer.call_args.kwargs["write"])


class InjectionTests(unittest.TestCase):
    """Injection clavier (ydotool) : conditions vérifiées, texte passé par stdin."""

    def test_unavailable_without_ydotool(self) -> None:
        from vigie import injection

        with mock.patch("vigie.injection.shutil.which", return_value=None):
            ok, detail = injection.available()
        self.assertFalse(ok)
        self.assertIn("ydotool absent", detail)

    def test_unavailable_without_uinput_access(self) -> None:
        from vigie import injection

        with mock.patch("vigie.injection.shutil.which", return_value="/usr/bin/ydotool"), mock.patch(
            "vigie.injection.os.path.exists", return_value=True
        ), mock.patch("vigie.injection.os.access", return_value=False):
            ok, detail = injection.available()
        self.assertFalse(ok)
        self.assertIn("/dev/uinput", detail)

    def test_type_text_sends_translated_text_on_stdin(self) -> None:
        """`ydotool type` reçoit le texte traduit par stdin, jamais par le shell."""
        from vigie import injection

        with mock.patch("vigie.injection.available", return_value=(True, "prêt")), \
             mock.patch("vigie.keymap.available", return_value=(True, "disposition lue")), \
             mock.patch(
                 "vigie.keymap.translate", return_value=("Bonjour 0 tous", [], ["€"])
             ), \
             mock.patch(
                 "vigie.injection.run", return_value=mock.Mock(returncode=0, stdout="", stderr="")
             ) as runner:
            ok, detail = injection.type_text("Bonjour à tous €")
        self.assertTrue(ok, detail)
        command = runner.call_args[0][0]
        self.assertEqual(command[:2], ["ydotool", "type"])
        self.assertIn("--file", command)
        self.assertEqual(runner.call_args.kwargs["input"], "Bonjour 0 tous")
        self.assertIn("approximé", detail)

    def test_type_text_without_layout_sends_raw_text(self) -> None:
        """Sans disposition lisible, le texte part tel quel (table américaine)."""
        from vigie import injection

        with mock.patch("vigie.injection.available", return_value=(True, "prêt")), \
             mock.patch("vigie.keymap.available", return_value=(False, "xmodmap absent")), \
             mock.patch(
                 "vigie.injection.run", return_value=mock.Mock(returncode=0, stdout="", stderr="")
             ) as runner:
            ok, detail = injection.type_text("Bonjour")
        self.assertTrue(ok, detail)
        self.assertEqual(runner.call_args[0][0][:2], ["ydotool", "type"])
        self.assertEqual(runner.call_args.kwargs["input"], "Bonjour")

    def test_type_text_reports_failure(self) -> None:
        from vigie import injection

        with mock.patch("vigie.injection.available", return_value=(True, "prêt")), mock.patch(
            "vigie.injection.run",
            return_value=mock.Mock(returncode=1, stdout="", stderr="failed to open uinput"),
        ):
            ok, detail = injection.type_text("test")
        self.assertFalse(ok)
        self.assertIn("injection refusée", detail)

    def test_type_text_bounds(self) -> None:
        from vigie import injection

        self.assertFalse(injection.type_text("   ")[0])
        with mock.patch("vigie.injection.available", return_value=(True, "prêt")):
            ok, detail = injection.type_text("a" * (injection.MAX_CHARS + 1))
        self.assertFalse(ok)
        self.assertIn("trop long", detail)

    def test_settings_expose_keyboard_injection(self) -> None:
        from vigie import settings
        from vigie.config import load_config

        self.assertIn("dictation.keyboard_injection", settings.BY_KEY)
        self.assertTrue(load_config().get("dictation.keyboard_injection"))


class TypingReachTests(unittest.TestCase):
    """Recherche du champ focalisé : arbres profonds (navigateurs) et position de la bulle."""

    def _chain(self, length: int):
        """Faux arbre linéaire de `length` nœuds, sans interface éditable."""
        nodes = [mock.Mock(name=f"n{index}") for index in range(length)]
        for index, node in enumerate(nodes):
            node.get_editable_text_iface.return_value = None
            node.get_child_count.return_value = 1 if index + 1 < length else 0
            node.get_child_at_index.side_effect = lambda position, i=index: nodes[i + 1] if position == 0 else None
        return nodes

    def test_iter_nodes_reaches_nodes_beyond_the_old_limit(self) -> None:
        from vigie.typing import _iter_nodes

        nodes = self._chain(6000)
        visited = list(_iter_nodes(nodes[0], max_nodes=8000, budget_seconds=10))
        self.assertGreater(len(visited), 5000, "le parcours doit dépasser l'ancienne limite de 4 000 nœuds")

    def test_iter_nodes_stops_on_node_budget(self) -> None:
        from vigie.typing import _iter_nodes

        nodes = self._chain(500)
        visited = list(_iter_nodes(nodes[0], max_nodes=50, budget_seconds=10))
        self.assertLessEqual(len(visited), 50)

    def test_overlay_receives_the_configured_anchor(self) -> None:
        from vigie.config import FALLBACK, Config
        from vigie.hud import Hud

        process = mock.Mock()
        process.poll.return_value = None
        process.stdin = mock.Mock()
        for anchor, expected in (("bas", "bottom"), ("haut", "top")):
            config = Config(data=_deep_merge(FALLBACK, {"dictation": {"bubble_anchor": anchor}}))
            with mock.patch("vigie.hud.overlay_supported", return_value=True), mock.patch(
                "vigie.hud.subprocess.Popen", return_value=process
            ) as popen:
                Hud(overlay=True, config=config).show("t", "c")
            command = popen.call_args[0][0]
            self.assertIn("--anchor", command)
            self.assertEqual(command[command.index("--anchor") + 1], expected)


class ShortcutBindingTests(unittest.TestCase):
    """Raccourci de dictée : combinaison validée, conflits détectés, capture vérifiée."""

    def test_validate_binding_normalises(self) -> None:
        from vigie.shortcuts import validate_binding

        self.assertEqual(validate_binding("super+t"), ("<Super>t", ""))
        self.assertEqual(validate_binding("Super + H"), ("<Super>h", ""))
        self.assertEqual(validate_binding("ctrl+alt+d"), ("<Control><Alt>d", ""))
        self.assertEqual(validate_binding("<Super>F9"), ("<Super>F9", ""))
        self.assertEqual(validate_binding("Ctrl+Alt+Espace")[1], "touche inconnue : Espace")

    def test_validate_binding_requires_modifier(self) -> None:
        from vigie.shortcuts import validate_binding

        binding, error = validate_binding("t")
        self.assertEqual(binding, "")
        self.assertIn("modificateur", error)

    def test_validate_binding_rejects_unknown_key(self) -> None:
        from vigie.shortcuts import validate_binding

        binding, error = validate_binding("Super+Pizza")
        self.assertEqual(binding, "")
        self.assertIn("inconnue", error)

    def test_conflicts_match_exact_combinations_only(self) -> None:
        from vigie import shortcuts

        listing = (
            "org.gnome.desktop.wm.keybindings switch-applications ['<Super>Tab']\n"
            "org.gnome.desktop.wm.keybindings minimize ['<Super>h']\n"
        )
        with mock.patch("vigie.shortcuts.run", return_value=mock.Mock(returncode=0, stdout=listing, stderr="")):
            # Chaque schéma recevant la même sortie simulée, on vérifie la présence
            # et surtout que `<Super>t` ne soit pas confondu avec `<Super>Tab`.
            self.assertIn("keybindings:minimize", shortcuts.conflicts("<Super>h"))
            self.assertEqual(shortcuts.conflicts("<Super>t"), [])
            self.assertIn("keybindings:switch-applications", shortcuts.conflicts("<Super>Tab"))

    def test_apply_binding_refuses_conflict(self) -> None:
        from vigie import shortcuts

        with mock.patch("vigie.shortcuts.conflicts", return_value=["keybindings:minimize"]), mock.patch(
            "vigie.shortcuts.install"
        ) as installer:
            ok, detail = shortcuts.apply_binding("Super+H")
        self.assertFalse(ok)
        self.assertIn("déjà utilisé", detail)
        installer.assert_not_called()

    def test_apply_binding_installs_reloads_and_verifies(self) -> None:
        from vigie import shortcuts

        with mock.patch("vigie.shortcuts.conflicts", return_value=[]), mock.patch(
            "vigie.shortcuts.install", return_value=(True, "enregistré")
        ) as installer, mock.patch(
            "vigie.shortcuts.reload_media_keys", return_value=(True, "rechargés")
        ) as reloader, mock.patch(
            "vigie.shortcuts.grab_status", return_value=(True, "capturée")
        ):
            ok, detail = shortcuts.apply_binding("ctrl+alt+d")
        self.assertTrue(ok)
        self.assertIn("<Control><Alt>d", detail)
        installer.assert_called_once()
        self.assertEqual(installer.call_args.kwargs["binding"], "<Control><Alt>d")
        reloader.assert_called_once()

    def test_apply_binding_reports_failed_grab(self) -> None:
        from vigie import shortcuts

        with mock.patch("vigie.shortcuts.conflicts", return_value=[]), mock.patch(
            "vigie.shortcuts.install", return_value=(True, "enregistré")
        ), mock.patch("vigie.shortcuts.reload_media_keys", return_value=(True, "rechargés")), mock.patch(
            "vigie.shortcuts.grab_status", return_value=(False, "combinaison déjà prise")
        ):
            ok, detail = shortcuts.apply_binding("Super+F9")
        self.assertFalse(ok)
        self.assertIn("déjà prise", detail)


class SettingsTests(unittest.TestCase):
    """Réglages : une seule description, écriture explicite, validation stricte."""

    def _config(self):
        from vigie.config import FALLBACK, Config

        directory = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, directory, True)
        return Config(data=_deep_merge(FALLBACK, {}), path=directory / "config.toml")

    def test_every_setting_maps_to_a_real_key(self) -> None:
        from vigie import settings
        from vigie.config import load_config

        config = load_config()
        missing = [
            setting.key for setting in settings.SETTINGS if config.get(setting.key, "ABSENT") == "ABSENT"
        ]
        self.assertEqual(missing, [], f"clés absentes de la configuration : {missing}")

    def test_groups_cover_all_settings(self) -> None:
        from vigie import settings

        groups = [code for code, _label in settings.GROUPS]
        self.assertEqual({setting.group for setting in settings.SETTINGS} - set(groups), set())
        self.assertTrue(all(settings.for_group(code) for code in groups))

    def test_apply_writes_and_can_be_reloaded(self) -> None:
        from vigie import settings
        from vigie.config import load_config

        config = self._config()
        modified, errors, path = settings.apply({"voice.enabled": True, "dictation.silence_seconds": 2.5}, config)
        self.assertEqual(errors, [])
        self.assertIsNotNone(path)
        self.assertEqual(modified["voice.enabled"], (False, True))
        reloaded = load_config(path)
        self.assertTrue(reloaded.get("voice.enabled"))
        self.assertAlmostEqual(float(reloaded.get("dictation.silence_seconds")), 2.5)

    def test_out_of_range_is_clamped_without_error(self) -> None:
        from vigie import settings

        config = self._config()
        modified, errors, _path = settings.apply({"voice.rate": 500}, config)
        self.assertEqual(errors, [])
        self.assertEqual(modified["voice.rate"][1], 50)

    def test_unknown_key_is_refused(self) -> None:
        from vigie import settings

        config = self._config()
        modified, errors, path = settings.apply({"voice.inconnu": True}, config)
        self.assertEqual(modified, {})
        self.assertIn("inconnu", errors[0])
        self.assertIsNone(path)

    def test_incoherent_thresholds_are_refused(self) -> None:
        from vigie import settings

        config = self._config()
        _modified, errors, path = settings.apply(
            {"thresholds.memory.warn_percent": 98, "thresholds.memory.critical_percent": 90}, config
        )
        self.assertTrue(errors)
        self.assertIn("inférieur", errors[0])
        self.assertIsNone(path)
        self.assertFalse(config.path.exists())

    def test_french_booleans_are_accepted(self) -> None:
        from vigie import settings

        config = self._config()
        modified, errors, _path = settings.apply({"voice.enabled": "oui"}, config)
        self.assertEqual(errors, [])
        self.assertTrue(modified["voice.enabled"][1])

    def test_no_change_writes_nothing(self) -> None:
        from vigie import settings

        config = self._config()
        before = settings.current(config)
        modified, errors, path = settings.apply(before, config)
        self.assertEqual((modified, errors, path), ({}, [], None))
        self.assertFalse(config.path.exists())

    def test_restart_reports_inactive_service(self) -> None:
        from vigie import settings

        with mock.patch("vigie.settings.run", return_value=mock.Mock(returncode=1, stdout="", stderr="")):
            ok, detail = settings.restart_daemon()
        self.assertFalse(ok)
        self.assertIn("non actif", detail)

    def test_parse_assignments(self) -> None:
        from vigie import settings

        values, errors = settings.parse_assignments(["voice.rate=-10", "dictation.bubble=false"])
        self.assertEqual(values, {"voice.rate": "-10", "dictation.bubble": "false"})
        self.assertEqual(errors, [])
        _values, errors = settings.parse_assignments(["sans_egal"])
        self.assertTrue(errors)

    def test_every_page_has_at_least_one_control(self) -> None:
        from vigie import settings

        for code, label in settings.GROUPS:
            with self.subTest(page=label):
                controlling = [s for s in settings.for_group(code) if s.kind in (settings.BOOL, settings.INT, settings.FLOAT, settings.CHOICE)]
                self.assertTrue(controlling)


class SwapTests(unittest.TestCase):
    """Swap : diagnostic honnête et vidage conditionnel, jamais automatique."""

    def _status(self, used_mb: float, available_mb: float, devices=(), zram: bool = False):
        from vigie.swap import SwapDevice, SwapStatus

        if not devices:
            devices = (
                SwapDevice(
                    filename="/dev/zram0" if zram else "/dev/dm-2",
                    kind="partition",
                    size_mb=2048,
                    used_mb=used_mb,
                    priority=-1,
                ),
            )
        return SwapStatus(
            total_mb=2048,
            used_mb=used_mb,
            free_mb=2048 - used_mb,
            percent=used_mb / 2048 * 100,
            devices=devices,
            swappiness=60,
            ram_total_mb=15500,
            ram_available_mb=available_mb,
        )

    def test_drain_refused_without_enough_ram(self) -> None:
        from vigie.swap import plan_drain

        plan = plan_drain(self._status(used_mb=1940, available_mb=1800))
        self.assertFalse(plan.allowed)
        self.assertIn("Gio", plan.reason)
        self.assertEqual(plan.commands, ())

    def test_drain_allowed_when_ram_is_free(self) -> None:
        from vigie.swap import plan_drain

        plan = plan_drain(self._status(used_mb=1000, available_mb=8000))
        self.assertTrue(plan.allowed)
        self.assertEqual(plan.commands[0], ("swapoff", "/dev/dm-2"))
        self.assertEqual(plan.commands[1], ("swapon", "/dev/dm-2"))

    def test_drain_refused_on_zram(self) -> None:
        from vigie.swap import plan_drain

        plan = plan_drain(self._status(used_mb=1000, available_mb=8000, zram=True))
        self.assertFalse(plan.allowed)
        self.assertIn("zram", plan.reason)

    def test_drain_refused_when_almost_empty(self) -> None:
        from vigie.swap import plan_drain

        plan = plan_drain(self._status(used_mb=10, available_mb=8000))
        self.assertFalse(plan.allowed)
        self.assertIn("presque vide", plan.reason)

    def test_drain_simulation_runs_nothing(self) -> None:
        from vigie.swap import drain, plan_drain

        plan = plan_drain(self._status(used_mb=1000, available_mb=8000))
        with mock.patch("vigie.swap.run") as runner:
            result = drain(plan, dry_run=True)
        self.assertTrue(result.dry_run)
        self.assertIn("swapoff", result.detail)
        runner.assert_not_called()

    def test_drain_requires_confirmation(self) -> None:
        from vigie.swap import drain, plan_drain

        plan = plan_drain(self._status(used_mb=1000, available_mb=8000))
        with mock.patch("vigie.swap.run") as runner:
            result = drain(plan, confirmed=False, dry_run=False)
        self.assertTrue(result.dry_run)
        runner.assert_not_called()

    def test_drain_requires_root(self) -> None:
        from vigie.swap import drain, plan_drain

        plan = plan_drain(self._status(used_mb=1000, available_mb=8000))
        with mock.patch("vigie.swap.os.geteuid", return_value=1000), mock.patch("vigie.swap.run") as runner:
            result = drain(plan, confirmed=True, dry_run=False)
        self.assertFalse(result.ok)
        self.assertIn("sudo", result.detail)
        runner.assert_not_called()

    def test_drain_executes_when_allowed_and_root(self) -> None:
        from vigie.swap import drain, plan_drain

        plan = plan_drain(self._status(used_mb=1000, available_mb=8000))
        ok = mock.Mock(returncode=0, stdout="", stderr="")
        with mock.patch("vigie.swap.os.geteuid", return_value=0), mock.patch(
            "vigie.swap.run", return_value=ok
        ) as runner:
            result = drain(plan, confirmed=True, dry_run=False)
        self.assertTrue(result.ok)
        self.assertEqual(runner.call_count, 2)
        self.assertEqual(runner.call_args_list[0][0][0], ["swapoff", "/dev/dm-2"])

    def test_consumers_groups_proc_entries(self) -> None:
        from vigie.swap import consumers

        root = Path(tempfile.mkdtemp())
        try:
            for pid, name, swap in ((101, "opera", 512000), (102, "opera", 262144), (103, "bash", 0)):
                entry = root / str(pid)
                entry.mkdir()
                (entry / "comm").write_text(name + "\n", encoding="utf-8")
                (entry / "status").write_text(f"Name:\t{name}\nVmSwap:\t{swap} kB\n", encoding="utf-8")
            top = consumers(limit=5, proc_root=root, cache=False)
        finally:
            shutil.rmtree(root, ignore_errors=True)
        self.assertEqual(top[0].name, "opera")
        # VmSwap est en kio : (512000 + 262144) / 1024 = 756 Mio
        self.assertAlmostEqual(top[0].swap_mb, 756.0, delta=1)
        self.assertEqual(top[0].pids, 2)

    def test_read_status_reads_proc_swaps(self) -> None:
        from vigie.swap import read_status

        swaps = Path(tempfile.mkdtemp()) / "swaps"
        swaps.write_text(
            "Filename\t\t\t\tType\t\tSize\t\tUsed\t\tPriority\n"
            "/dev/dm-2                               partition\t2002940\t\t1000000\t\t-1\n",
            encoding="utf-8",
        )
        swappiness = swaps.parent / "swappiness"
        swappiness.write_text("10\n", encoding="utf-8")
        try:
            status = read_status(swaps=swaps, swappiness=swappiness, cache=False)
        finally:
            shutil.rmtree(swaps.parent, ignore_errors=True)
        self.assertEqual(status.devices[0].filename, "/dev/dm-2")
        self.assertAlmostEqual(status.devices[0].used_mb, 1000000 / 1024, delta=1)
        self.assertEqual(status.swappiness, 10)
        self.assertFalse(status.zram)


class OverlayBubbleTests(unittest.TestCase):
    """Bulle flottante XWayland : visible même quand les notifications sont muettes."""

    def test_overlay_is_used_when_available(self) -> None:
        from vigie.hud import Hud, OverlayBubble

        process = mock.Mock()
        process.poll.return_value = None
        process.stdin = mock.Mock()
        with mock.patch("vigie.hud.overlay_supported", return_value=True), mock.patch(
            "vigie.hud.subprocess.Popen", return_value=process
        ) as popen:
            bubble = Hud(overlay=True).show("🎤 Dictée", "Parlez", timeout_ms=4000)
        self.assertIsInstance(bubble, OverlayBubble)
        command = popen.call_args[0][0]
        self.assertIn("vigie.bubble_overlay", command)
        self.assertEqual(popen.call_args[1]["env"]["GDK_BACKEND"], "x11")
        payload = process.stdin.write.call_args[0][0]
        self.assertIn("Dictée", payload)
        self.assertIn("4000", payload)

    def test_overlay_failure_falls_back_to_notification(self) -> None:
        from vigie.hud import Bubble, Hud

        with mock.patch("vigie.hud.overlay_supported", return_value=True), mock.patch(
            "vigie.hud.subprocess.Popen", side_effect=OSError("absent")
        ), mock.patch("vigie.hud.run", return_value=mock.Mock(returncode=0, stdout="11", stderr="")):
            bubble = Hud(overlay=True).show("t", "c")
        self.assertIsInstance(bubble, Bubble)
        self.assertEqual(bubble.identifier, 11)

    def test_describe_explains_invisible_notifications(self) -> None:
        from vigie import hud

        with mock.patch.object(hud, "overlay_supported", return_value=False), mock.patch.object(
            hud, "banners_enabled", return_value=False
        ), mock.patch.object(hud.shutil, "which", return_value="/usr/bin/notify-send"):
            state = hud.describe(None)
        self.assertIn("invisible", str(state["mode"]))

    def test_describe_prefers_overlay(self) -> None:
        from vigie import hud

        with mock.patch.object(hud, "overlay_supported", return_value=True):
            state = hud.describe(None)
        self.assertIn("fenêtre flottante", str(state["mode"]))


class HudTests(unittest.TestCase):
    """Bulle d'état : notification remplaçable, jamais bloquante."""

    def test_show_returns_identifier(self) -> None:
        from vigie.hud import Hud

        with mock.patch.object(Hud, "_available", True), mock.patch(
            "vigie.hud.run", return_value=mock.Mock(returncode=0, stdout="42\n", stderr="")
        ) as runner:
            bubble = Hud().show("🎤 Dictée", "Parlez", timeout_ms=5000)
        self.assertEqual(bubble.identifier, 42)
        self.assertTrue(bubble.visible)
        command = runner.call_args[0][0]
        self.assertIn("--print-id", command)
        self.assertIn("--transient", command)
        self.assertIn("5000", command)

    def test_update_replaces_same_notification(self) -> None:
        from vigie.hud import Hud

        with mock.patch.object(Hud, "_available", True), mock.patch(
            "vigie.hud.run", return_value=mock.Mock(returncode=0, stdout="7", stderr="")
        ) as runner:
            hud = Hud()
            bubble = hud.show("t", "corps")
            bubble.update("nouveau corps")
        command = runner.call_args[0][0]
        self.assertIn("--replace-id", command)
        self.assertIn("7", command)

    def test_close_uses_gdbus(self) -> None:
        from vigie.hud import Hud

        with mock.patch.object(Hud, "_available", True), mock.patch(
            "vigie.hud.run", return_value=mock.Mock(returncode=0, stdout="9", stderr="")
        ) as runner:
            bubble = Hud().show("t", "c")
            bubble.close()
        last = runner.call_args[0][0]
        self.assertTrue(any("CloseNotification" in part for part in last))
        self.assertEqual(last[-1], "9")
        self.assertIsNone(bubble.identifier)

    def test_disabled_hud_does_nothing(self) -> None:
        from vigie.hud import Hud

        with mock.patch("vigie.hud.run") as runner:
            bubble = Hud(enabled=False).show("t", "c")
            self.assertFalse(bubble.update("x"))
            self.assertFalse(bubble.close())
        runner.assert_not_called()

    def test_invalid_identifier_is_ignored(self) -> None:
        from vigie.hud import Hud

        with mock.patch.object(Hud, "_available", True), mock.patch(
            "vigie.hud.run", return_value=mock.Mock(returncode=0, stdout="pas un nombre", stderr="")
        ):
            bubble = Hud().show("t", "c")
        self.assertIsNone(bubble.identifier)
        self.assertFalse(bubble.visible)

    def test_build_hud_reads_configuration(self) -> None:
        from vigie.hud import build_hud

        config = Config(data=_deep_merge(FALLBACK, {"dictation": {"bubble": False}}))
        self.assertFalse(build_hud(config).enabled)
        config.set("dictation.bubble", True)
        self.assertTrue(build_hud(config).enabled)


class TypingTests(unittest.TestCase):
    """Écriture dans le champ actif : ciblage strict, aucun repli hasardeux."""

    class _FakeState:
        def __init__(self, focused: bool) -> None:
            self.focused = focused

        def contains(self, _state) -> bool:
            return self.focused

    class _FakeNode:
        def __init__(self, editable: bool, focused: bool, role: str = "text") -> None:
            self._editable = editable
            self._state = TypingTests._FakeState(focused)
            self._role = role
            self.inserted: list[str] = []

        def get_editable_text_iface(self):
            return self if self._editable else None

        def get_state_set(self):
            return self._state

        def get_role_name(self):
            return self._role

        def get_name(self):
            return self._role

        def get_child_count(self):
            return 0

        def get_child_at_index(self, _index):
            return None

        def get_text_iface(self):
            return None

        def insert_text(self, _position, text, _length):
            self.inserted.append(text)
            return True

    def test_disabled_accessibility_refuses(self) -> None:
        from vigie import typing

        with mock.patch.object(typing, "accessibility_active", return_value=False):
            target, node = typing.find_target()
        self.assertFalse(target.found)
        self.assertIsNone(node)
        self.assertIn("accessibilité", target.detail)

    def test_vigie_window_is_refused(self) -> None:
        from vigie import typing

        frame = self._FakeNode(editable=True, focused=True)
        with mock.patch.object(typing, "accessibility_active", return_value=True), mock.patch.object(
            typing, "_active_frame", return_value=(frame, "Vigie", "Vigie")
        ):
            target, node = typing.find_target()
        self.assertFalse(target.found)
        self.assertIn("refusée", target.detail)

    def test_field_without_focus_is_ignored(self) -> None:
        from vigie import typing

        frame = self._FakeNode(editable=True, focused=False)
        with mock.patch.object(typing, "accessibility_active", return_value=True), mock.patch.object(
            typing, "_active_frame", return_value=(frame, "Editeur", "document")
        ):
            target, node = typing.find_target()
        self.assertFalse(target.found)
        self.assertIn("focus", target.detail)

    def test_focused_field_receives_text(self) -> None:
        from vigie import typing

        frame = self._FakeNode(editable=True, focused=True)
        with mock.patch.object(typing, "accessibility_active", return_value=True), mock.patch.object(
            typing, "_active_frame", return_value=(frame, "Editeur", "document")
        ):
            target, node = typing.find_target()
            self.assertTrue(target.found, target.detail)
            ok, detail = typing.insert_text("Bonjour")
        self.assertTrue(ok, detail)
        self.assertEqual(frame.inserted, ["Bonjour"])

    def test_empty_text_is_refused(self) -> None:
        from vigie import typing

        ok, detail = typing.insert_text("   ")
        self.assertFalse(ok)
        self.assertIn("vide", detail)


class ShortcutTargetTests(unittest.TestCase):
    """Rechargement par la cible, capture vérifiée avant de conclure."""

    def test_reload_uses_target_and_never_kills(self) -> None:
        from vigie import shortcuts

        calls: list[list[str]] = []

        def fake_run(command, timeout=5, **kwargs):
            calls.append(list(command))
            if "is-active" in command:
                return mock.Mock(returncode=0, stdout="active", stderr="")
            return mock.Mock(returncode=0, stdout="", stderr="")

        with mock.patch.object(shortcuts, "run", side_effect=fake_run):
            ok, detail = shortcuts.reload_media_keys()
        self.assertTrue(ok, detail)
        self.assertTrue(any("restart" in call and shortcuts.MEDIA_KEYS_TARGET in call for call in calls))
        self.assertFalse([call for call in calls if call and call[0] in ("killall", "pkill")])

    def test_grab_status_reads_journal_after_reload_mark(self) -> None:
        from vigie import shortcuts

        seen: dict[str, object] = {}

        def fake_run(command, timeout=5, **kwargs):
            if "is-active" in command:
                return mock.Mock(returncode=0, stdout="active", stderr="")
            seen["command"] = list(command)
            return mock.Mock(
                returncode=0,
                stdout="Failed to grab accelerator for keybinding custom:…/vigie-dictation/\n",
                stderr="",
            )

        with mock.patch.object(shortcuts, "run", side_effect=fake_run):
            grabbed, detail = shortcuts.grab_status(mark="2026-12-04 12:30:00", wait_seconds=0)
        self.assertFalse(grabbed)
        self.assertIn("déjà prise", detail)
        self.assertIn("--since", seen["command"])
        self.assertIn("2026-12-04 12:30:00", seen["command"])

    def test_grab_status_refuses_when_service_is_stopped(self) -> None:
        from vigie import shortcuts

        with mock.patch.object(
            shortcuts, "run", return_value=mock.Mock(returncode=3, stdout="inactive", stderr="")
        ):
            grabbed, detail = shortcuts.grab_status(wait_seconds=0)
        self.assertFalse(grabbed)
        self.assertIn("arrêté", detail)

    def test_apply_binding_takes_mark_before_reload(self) -> None:
        from vigie import shortcuts

        order: list[str] = []

        with mock.patch("vigie.shortcuts.conflicts", return_value=[]), mock.patch(
            "vigie.shortcuts.install", return_value=(True, "ok")
        ), mock.patch(
            "vigie.shortcuts.reload_media_keys",
            side_effect=lambda: (order.append("reload"), (True, "rechargés"))[1],
        ), mock.patch(
            "vigie.shortcuts.grab_status",
            side_effect=lambda mark="", wait_seconds=0: (
                order.append("grab"),
                (True, "capturée"),
            )[1],
        ):
            ok, _detail = shortcuts.apply_binding("Ctrl+Alt+H")
        self.assertTrue(ok)
        self.assertEqual(order, ["reload", "grab"])

    def test_pick_available_skips_a_failing_combination(self) -> None:
        from vigie import shortcuts

        def fake_apply(binding: str, extra: str = "") -> tuple[bool, str]:
            if binding == "<Super>t":
                return False, "déjà prise par une autre application"
            return True, f"{binding} actif"

        with mock.patch("vigie.shortcuts.conflicts", return_value=[]), mock.patch(
            "vigie.shortcuts.apply_binding", side_effect=fake_apply
        ):
            binding, detail = shortcuts.pick_available()
        self.assertEqual(binding, shortcuts.SUGGESTIONS[1][0])
        self.assertIn("actif", detail)


class ShortcutTests(unittest.TestCase):
    """Raccourci clavier : enregistrement et retrait sans toucher aux autres."""

    def test_install_registers_binding_and_appends_path(self) -> None:
        from vigie import shortcuts

        calls: list[list[str]] = []

        def fake_run(command, timeout=5, **kwargs):
            calls.append(list(command))
            if "get" in command:
                return mock.Mock(returncode=0, stdout="['/autre/raccourci/']", stderr="")
            return mock.Mock(returncode=0, stdout="", stderr="")

        with mock.patch.object(shortcuts, "run", side_effect=fake_run):
            ok, detail = shortcuts.install(binding="<Super>t")
        self.assertTrue(ok, detail)
        bindings = [call for call in calls if "binding" in call]
        self.assertTrue(bindings)
        self.assertIn("<Super>t", bindings[-1])
        final_set = [call for call in calls if call[:2] == ["gsettings", "set"] and "custom-keybindings" in call]
        self.assertTrue(final_set)
        self.assertIn("vigie-dictation", final_set[-1][-1])
        self.assertIn("/autre/raccourci/", final_set[-1][-1])

    def test_command_points_to_dictation(self) -> None:
        from vigie import shortcuts

        command = shortcuts.dictation_command()
        self.assertIn("dictate", command)
        self.assertIn("--type", command)
        self.assertTrue(command.startswith("/"))

    def test_remove_keeps_other_shortcuts(self) -> None:
        from vigie import shortcuts

        captured: list[str] = []

        def fake_run(command, timeout=5, **kwargs):
            if "get" in command:
                return mock.Mock(
                    returncode=0,
                    stdout=f"['/autre/', '{shortcuts.KEY_PATH}']",
                    stderr="",
                )
            captured.append(command[-1])
            return mock.Mock(returncode=0, stdout="", stderr="")

        with mock.patch.object(shortcuts, "run", side_effect=fake_run):
            ok, detail = shortcuts.remove()
        self.assertTrue(ok, detail)
        self.assertTrue(captured)
        self.assertIn("/autre/", captured[-1])
        self.assertNotIn(shortcuts.ENTRY_NAME, captured[-1])


class TranscriptTests(unittest.TestCase):
    def test_capitalise_et_point_final(self) -> None:
        from vigie.dictation import clean_transcript

        self.assertEqual(clean_transcript("  bonjour   le monde "), "Bonjour le monde.")
        self.assertEqual(clean_transcript("déjà ponctué."), "Déjà ponctué.")

    def test_ponctuation_dictee_devient_des_signes(self) -> None:
        from vigie.dictation import clean_transcript

        self.assertEqual(
            clean_transcript("bonjour virgule comment vas-tu point d interrogation"),
            "Bonjour, comment vas-tu\u00a0?",
        )
        self.assertEqual(clean_transcript("c'est fini point"), "C'est fini.")
        self.assertEqual(
            clean_transcript("attention deux points danger"), "Attention\u00a0: danger."
        )

    def test_ponctuation_dictee_epargne_les_expressions(self) -> None:
        from vigie.dictation import clean_transcript

        self.assertEqual(clean_transcript("c'est un point de vue"), "C'est un point de vue.")
        self.assertEqual(clean_transcript("il reste un point à voir"), "Il reste un point à voir.")

    def test_ponctuation_dictee_desactivable(self) -> None:
        from vigie.dictation import clean_transcript

        self.assertEqual(
            clean_transcript("bonjour virgule", spoken_punctuation=False), "Bonjour virgule."
        )

    def test_ponctuation_desactivable(self) -> None:
        from vigie.dictation import clean_transcript

        self.assertEqual(clean_transcript("bonjour", punctuate=False), "bonjour")
        self.assertEqual(clean_transcript("   "), "")


class AiTests(unittest.TestCase):
    """Pont vers les assistants en ligne de commande (aucun appel réseau réel)."""

    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.config = load_config()
        self.config.set("ai.timeout_seconds", 5)

    def _provider(self, name: str, output: str, code: int = 0, stdin: bool = True):
        from vigie.ai import Provider

        script = Path(self.tmp) / f"{name}.sh"
        script.write_text(f"#!/usr/bin/env bash\ncat >/dev/null\nprintf '%s\\n' \"{output}\"\nexit {code}\n", encoding="utf-8")
        script.chmod(0o755)
        return Provider(name=name, label=name, binary=str(script), stdin_prompt=stdin)

    def test_detect_cli_error_on_quota(self) -> None:
        from vigie.ai import detect_cli_error

        self.assertIn("quota", detect_cli_error("You've hit your weekly limit · resets Dec 6, 1pm") or "")
        self.assertIsNone(detect_cli_error("Résumé : la swap est saturée."))

    def test_build_command_uses_flags_without_shell(self) -> None:
        from vigie.ai import PROVIDERS, build_command

        vibe = next(item for item in PROVIDERS if item.name == "vibe")
        command = build_command(vibe, Path("/tmp/p.txt"), self.config, 60)
        self.assertEqual(command[0], "vibe")
        self.assertIn("--prompt-file", command)
        self.assertIn("--max-price", command, "le coût doit être borné")
        self.assertIn("--time-limit", command)
        self.assertNotIn("/bin/sh", command)

    def test_ollama_uses_configured_model(self) -> None:
        from vigie.ai import PROVIDERS, build_command

        ollama = next(item for item in PROVIDERS if item.name == "ollama")
        self.config.set("ai.local_model", "mistral:7b")
        self.assertIn("mistral:7b", build_command(ollama, Path("/tmp/p"), self.config, 30))

    def test_prompt_is_anonymised(self) -> None:
        from vigie.ai import build_prompt

        context = {
            "profil": {"distribution": "Zorin OS 18.2"},
            "evenements_recents": [
                {"message": "accès https://secret.example/x depuis /home/florian/projet et moi@exemple.fr"}
            ],
        }
        prompt = build_prompt(context, "Que faire ?")
        self.assertNotIn("/home/florian", prompt)
        self.assertNotIn("https://secret", prompt)
        self.assertNotIn("moi@exemple.fr", prompt)
        self.assertIn("Résumé :", prompt, "les consignes de sortie doivent être présentes")

    def test_print_prompt_sends_nothing(self) -> None:
        from vigie import ai

        with mock.patch.object(ai, "run") as runner:
            result = ai.ask("test", self.config, provider_name=None, hours=1, print_prompt=True)
            runner.assert_not_called()
        self.assertTrue(result.ok)
        self.assertTrue(result.prompt)
        self.assertEqual(result.text, "")

    def test_ask_returns_output_and_cleans_prompt_file(self) -> None:
        from vigie import ai, paths

        provider = self._provider("ok", "Résumé : tout va bien.\nActions sûres : aucune.")
        with mock.patch.object(ai, "PROVIDERS", (provider,)), mock.patch.object(
            paths, "tmp_dir", return_value=Path(self.tmp)
        ):
            result = ai.ask("question", self.config, provider_name="ok", hours=1)
        self.assertTrue(result.ok, result.error)
        self.assertIn("tout va bien", result.text)
        self.assertEqual(list(Path(self.tmp).glob("prompt-*.txt")), [], "le prompt doit être effacé")

    def test_fallback_to_next_provider(self) -> None:
        from vigie import ai

        failing = self._provider("limite", "You've hit your weekly limit · resets soon")
        working = self._provider("secours", "Résumé : analyse de secours.")
        with mock.patch.object(ai, "PROVIDERS", (failing, working)):
            result = ai.ask("question", self.config, hours=1)
        self.assertTrue(result.ok, result.error)
        self.assertEqual(result.provider, "secours")
        self.assertIn("limite", result.error, "l'échec précédent doit être signalé")

    def test_explicit_provider_does_not_fallback(self) -> None:
        from vigie import ai

        failing = self._provider("limite2", "rate limit exceeded")
        working = self._provider("secours2", "Résumé : ne doit pas être utilisé.")
        with mock.patch.object(ai, "PROVIDERS", (failing, working)):
            result = ai.ask("question", self.config, provider_name="limite2", hours=1)
        self.assertFalse(result.ok)
        self.assertEqual(result.provider, "limite2")

    def test_output_is_truncated(self) -> None:
        from vigie import ai

        provider = self._provider("long", "x" * 5000)
        self.config.set("ai.max_output_chars", 500)
        with mock.patch.object(ai, "PROVIDERS", (provider,)):
            result = ai.ask("question", self.config, provider_name="long", hours=1)
        self.assertTrue(result.ok)
        self.assertEqual(len(result.text), 500)

    def test_summary_keeps_first_line(self) -> None:
        from vigie.ai import AiResult

        result = AiResult(True, "vibe", "Résumé : swap saturée.\nCauses probables : trop d'onglets.", "", 1.0)
        self.assertEqual(result.summary(), "swap saturée.")

    def test_unknown_provider_is_reported(self) -> None:
        from vigie import ai

        result = ai.ask("question", self.config, provider_name="inexistant", hours=1)
        self.assertFalse(result.ok)
        self.assertIn("aucun assistant", result.error)


class VoiceTests(unittest.TestCase):
    def setUp(self) -> None:
        from vigie.notifications.voice import Speaker

        # Aucun fichier d'état réel ne doit influencer les tests.
        state = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, state, ignore_errors=True)
        for name, target in (("voice_flag_enabled", "VOICE_ENABLED"), ("voice_flag_disabled", "VOICE_DISABLED")):
            patcher = mock.patch(f"vigie.notifications.voice.{name}", return_value=state / target)
            patcher.start()
            self.addCleanup(patcher.stop)

        self.speaker = Speaker(enabled=True, min_severity="critical", cooldown_seconds=0.0)
        self.speaker._available = True

    def test_disabled_speaker_never_calls_spd_say(self) -> None:
        self.speaker.enabled = False
        with mock.patch("vigie.notifications.voice.run", return_value=mock.Mock(returncode=0)) as runner:
            self.assertFalse(self.speaker.announce("Alerte critique", "critical"))
            runner.assert_not_called()

    def test_severity_threshold_is_respected(self) -> None:
        with mock.patch("vigie.notifications.voice.run", return_value=mock.Mock(returncode=0)) as runner:
            self.assertFalse(self.speaker.announce("Simple avertissement", "warning"))
            runner.assert_not_called()
            self.assertTrue(self.speaker.announce("Mémoire critique", "critical"))
            runner.assert_called_once()

    def test_cooldown_prevents_repetition(self) -> None:
        self.speaker.cooldown_seconds = 600.0
        with mock.patch("vigie.notifications.voice.run", return_value=mock.Mock(returncode=0)):
            self.assertTrue(self.speaker.announce("Mémoire critique", "critical"))
            self.assertFalse(self.speaker.announce("Mémoire critique encore", "critical"))

    def test_hourly_quota(self) -> None:
        self.speaker.max_per_hour = 2
        with mock.patch("vigie.notifications.voice.run", return_value=mock.Mock(returncode=0)):
            self.assertTrue(self.speaker.announce("A", "critical"))
            self.speaker._last_spoken = 0.0
            self.assertTrue(self.speaker.announce("B", "critical"))
            self.speaker._last_spoken = 0.0
            self.assertFalse(self.speaker.announce("C", "critical"))

    def test_sanitisation_removes_sensitive_and_unpronounceable_parts(self) -> None:
        text = "Voir https://exemple.fr/login et /home/florian/secret — moi@exemple.fr ⛔ 96 % de 1500 Mio"
        cleaned = self.speaker.sanitize(text)
        self.assertNotIn("http", cleaned)
        self.assertNotIn("florian", cleaned)
        self.assertNotIn("moi@exemple.fr", cleaned)
        self.assertNotIn("⛔", cleaned)
        self.assertIn("pour cent", cleaned)
        self.assertIn("mégaoctets", cleaned)

    def test_compose_is_short_and_pronounceable(self) -> None:
        long_message = "Mémoire critique. " + "Détail inutile. " * 40
        text = self.speaker.compose(long_message, title="Mémoire sous tension")
        self.assertLessEqual(len(text), 200)
        self.assertTrue(text.startswith("Mémoire sous tension"))
        self.assertTrue(text.endswith("."))

    def test_flags_override_configuration(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            enabled_flag = state / "VOICE_ENABLED"
            disabled_flag = state / "VOICE_DISABLED"
            with mock.patch("vigie.notifications.voice.voice_flag_enabled", return_value=enabled_flag), mock.patch(
                "vigie.notifications.voice.voice_flag_disabled", return_value=disabled_flag
            ):
                self.speaker.enabled = False
                self.assertFalse(self.speaker.active)
                enabled_flag.write_text("on", encoding="utf-8")
                self.assertTrue(self.speaker.active)
                disabled_flag.write_text("off", encoding="utf-8")
                self.assertFalse(self.speaker.active, "la coupure doit être prioritaire")

    def test_speaker_reads_configuration(self) -> None:
        from vigie.notifications import build_speaker

        config = Config(data=_deep_merge(FALLBACK, {"voice": {"enabled": True, "min_severity": "warning"}}))
        speaker = build_speaker(config)
        self.assertTrue(speaker.enabled)
        self.assertEqual(speaker.min_severity, "warning")


class CliTests(unittest.TestCase):
    def test_all_commands_registered(self) -> None:
        from vigie.cli import COMMANDS, build_parser

        parser = build_parser()
        parsed = parser.parse_args(["status"])
        self.assertEqual(parsed.command, "status")
        for name in (
            "status",
            "check",
            "watch",
            "dashboard",
            "events",
            "timeline",
            "report",
            "simulate",
            "disable-corrections",
            "enable-corrections",
            "voice-test",
            "voice-on",
            "voice-off",
            "ask",
            "ai-providers",
            "processes",
            "kill",
            "updates",
            "free",
            "dictate",
            "shortcut",
        ):
            self.assertIn(name, COMMANDS)


class SnapshotSerialisationTests(unittest.TestCase):
    def test_snapshot_is_json_serialisable(self) -> None:
        payload = make_snapshot().as_dict()
        text = json.dumps(payload, ensure_ascii=False)
        self.assertIn("memory", text)
        self.assertIn("health", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)


class BlackboxTests(unittest.TestCase):
    """Boîte noire anti-gel : instantanés, rotation, trous et rapport."""

    def setUp(self) -> None:
        state = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, state, ignore_errors=True)
        self.state = state
        patcher = mock.patch("vigie.paths.state_dir", return_value=state)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_snapshot_has_only_system_data(self) -> None:
        from vigie import blackbox

        record = blackbox.snapshot()
        for key in ("t", "mem_pct", "avail_mb", "swap_pct", "psi_mem", "load", "top"):
            self.assertIn(key, record)
        # Aucun contenu personnel : ni URL, ni titre de fenêtre, ni chemin.
        dumped = json.dumps(record, ensure_ascii=False)
        for forbidden in ("http", "/home/", "Document", "password"):
            self.assertNotIn(forbidden, dumped)

    def test_record_respects_interval(self) -> None:
        from vigie import blackbox

        self.assertTrue(blackbox.record(interval_seconds=1))
        self.assertFalse(blackbox.record(interval_seconds=60))
        self.assertEqual(len(blackbox.read_records()), 1)

    def test_disabled_writes_nothing(self) -> None:
        from vigie import blackbox

        config = {"blackbox.enabled": False}
        self.assertFalse(blackbox.record(config=config))
        self.assertEqual(blackbox.read_records(), [])

    def test_rotation_keeps_two_files(self) -> None:
        from vigie import blackbox

        path = blackbox.blackbox_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x" * 2048 + "\n", encoding="utf-8")
        self.assertTrue(blackbox.rotate(max_megabytes=0.001))
        self.assertTrue((self.state / "blackbox.1.jsonl").exists())
        self.assertFalse(path.exists())

    def test_gap_detection_and_report(self) -> None:
        from vigie import blackbox

        base = 1_700_000_000.0
        records = [
            {"t": base, "mem_pct": 91.0, "avail_mb": 300, "swap_pct": 88.0, "psi_mem": 42.0,
             "psi_io": 30.0, "load": [12.0, 8.0, 4.0], "top": [["opera", 5200.0]]},
            {"t": base + 5, "mem_pct": 93.0, "avail_mb": 120, "swap_pct": 96.0, "psi_mem": 61.0,
             "psi_io": 44.0, "load": [18.0, 12.0, 7.0], "top": [["opera", 6100.0], ["drift", 1800.0]]},
            {"t": base + 600, "mem_pct": 40.0, "avail_mb": 6000, "swap_pct": 30.0, "psi_mem": 0.0,
             "psi_io": 0.0, "load": [1.0, 1.0, 1.0], "top": []},
        ]
        gaps = blackbox.find_gaps(records, gap_seconds=90)
        self.assertEqual(len(gaps), 1)
        self.assertAlmostEqual(gaps[0]["seconds"], 595.0)

        with mock.patch("vigie.blackbox.read_records", return_value=records):
            rapport = blackbox.freeze_report(gap_seconds=90)
        self.assertIsNotNone(rapport)
        self.assertEqual(rapport["gel"]["état_au_moment_du_gel"]["swap_pct"], 96.0)
        self.assertEqual(rapport["minutes_avant"]["swap_max_%"], 96.0)
        self.assertIn("opera", " ".join(rapport["minutes_avant"]["applications"]))

    def test_no_freeze_when_journal_is_continuous(self) -> None:
        from vigie import blackbox

        records = [{"t": 1000.0 + index * 5} for index in range(10)]
        self.assertIsNone(blackbox.find_gaps(records, gap_seconds=90) or None)

    def test_status_reports_file(self) -> None:
        from vigie import blackbox

        blackbox.record(interval_seconds=1)
        etat = blackbox.status()
        self.assertEqual(etat["activé"], True)
        self.assertEqual(etat["instantanés"], 1)
        self.assertIn("blackbox.jsonl", etat["fichier"])


class FreezeRiskTests(unittest.TestCase):
    """Alerte « risque de gel » : plusieurs signaux faibles valent un signal fort."""

    def _snapshot(self, io_pressure: float = 52.0, **overrides):
        from vigie.monitoring.engine import Snapshot
        from vigie.monitoring.memory import MemorySnapshot

        memory = MemorySnapshot(
            total_mb=16000, used_mb=15400, available_mb=600, percent=96.0, free_mb=200,
            cached_mb=800, buffers_mb=100, shared_mb=300, reclaimable_mb=500,
            swap_total_mb=9500, swap_used_mb=8600, swap_percent=90.0,
            pressure_some_avg10=38.0, pressure_full_avg10=9.0, pressure_available=True,
        )
        for key, value in overrides.items():
            setattr(memory, key, value)
        return Snapshot(
            ts=1.0, memory=memory, cpu=mock.Mock(), gpu=mock.Mock(), displays=mock.Mock(),
            disk=mock.Mock(io_pressure_some=io_pressure, io_pressure_full=io_pressure / 4),
            processes=[], groups=[mock.Mock(app="opera", rss_mb=5200.0)],
            health_score=40, health_label="dégradé",
        )

    def _alerts(self, snapshot):
        from vigie.analysis.rules import RuleEngine
        from vigie.config import load_config

        # La règle est testée seule : les autres règles demandent un relevé complet.
        return RuleEngine(load_config())._freeze_risk(snapshot)

    def test_freezes_are_flagged_before_the_freeze(self) -> None:
        alerts = self._alerts(self._snapshot())
        self.assertTrue(alerts, "le risque de gel doit être signalé")
        alert = alerts[0]
        self.assertEqual(alert.severity, "critical")
        self.assertIn("swap", alert.message)
        self.assertIn("opera", alert.message)
        self.assertIn("Drift", alert.recommendation)

    def test_single_signal_is_not_a_freeze(self) -> None:
        # Swap haut, mais mémoire, disque et disponibilité corrects : pas d'alerte.
        alerts = self._alerts(
            self._snapshot(
                io_pressure=0.0,
                pressure_some_avg10=0.0,
                pressure_full_avg10=0.0,
                available_mb=5000,
            )
        )
        self.assertEqual(alerts, [])

    def test_two_signals_are_a_warning(self) -> None:
        """Swap saturé + disque lent, mais de la mémoire libre : avertissement."""
        alerts = self._alerts(
            self._snapshot(pressure_some_avg10=0.0, pressure_full_avg10=0.0, available_mb=5000)
        )
        self.assertTrue(alerts)
        self.assertEqual(alerts[0].severity, "warning")

"""Tests unitaires de Linux Guardian (aucune modification du système réel)."""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from guardian.analysis import TrendTracker, linear_slope  # noqa: E402
from guardian.analysis.rules import Alert, RuleEngine  # noqa: E402
from guardian.config import FALLBACK, Config, _deep_merge, load_config  # noqa: E402
from guardian.database import Database, Event, Sample  # noqa: E402
from guardian.diagnostics.journal import JournalScanner  # noqa: E402
from guardian.diagnostics.report import render_html  # noqa: E402
from guardian.monitoring.cpu import CpuSnapshot  # noqa: E402
from guardian.monitoring.disk import DiskSnapshot  # noqa: E402
from guardian.monitoring.displays import Display, DisplaysSnapshot  # noqa: E402
from guardian.monitoring.engine import Snapshot  # noqa: E402
from guardian.monitoring.gpu import GpuSnapshot  # noqa: E402
from guardian.monitoring.memory import MemorySnapshot  # noqa: E402
from guardian.monitoring.processes import AppGroup  # noqa: E402
from guardian.recovery import actions  # noqa: E402
from guardian.util import anonymize, human_mb  # noqa: E402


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
        from guardian.config import _validate

        _validate(config)
        self.assertLess(
            config.threshold("memory", "warn_percent", 0),
            config.threshold("memory", "critical_percent", 100),
        )
        self.assertTrue(config.warnings)

    def test_interval_bounds(self) -> None:
        config = Config(data=_deep_merge(FALLBACK, {"general": {"interval_seconds": 0}}))
        from guardian.config import _validate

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
        from guardian.analysis import TrendResult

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
            own = Path(tmp) / "linux-guardian"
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
            own = Path(tmp) / "linux-guardian"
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
            "generator": "Linux Guardian 1.0.0",
        }
        html = render_html(data)
        self.assertIn("Rapport de diagnostic Linux Guardian", html)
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
        from guardian.diagnostics.timeline import _parse_boot_line

        line = " -1 f5a240b8af8841a992d345db03d4efa7 Thu 2026-12-03 08:56:49 CET Thu 2026-12-03 20:17:09 CET"
        record = _parse_boot_line(line)
        self.assertIsNotNone(record)
        assert record is not None
        self.assertEqual(record.index, -1)
        self.assertAlmostEqual(record.duration_seconds, 11 * 3600 + 20 * 60 + 20, delta=1)

    def test_running_boot_is_never_suspicious(self) -> None:
        from guardian.diagnostics.timeline import BootRecord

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
        from guardian.diagnostics.timeline import BootRecord

        crash = BootRecord(
            index=-5,
            boot_id="b" * 32,
            first_ts=time.time() - 7200,
            last_ts=time.time() - 7000,
            clean_shutdown=False,
            duration_seconds=1.0,
        )
        self.assertTrue(crash.suspicious)


class AiTests(unittest.TestCase):
    """Pont vers les assistants en ligne de commande (aucun appel réseau réel)."""

    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.config = load_config()
        self.config.set("ai.timeout_seconds", 5)

    def _provider(self, name: str, output: str, code: int = 0, stdin: bool = True):
        from guardian.ai import Provider

        script = Path(self.tmp) / f"{name}.sh"
        script.write_text(f"#!/usr/bin/env bash\ncat >/dev/null\nprintf '%s\\n' \"{output}\"\nexit {code}\n", encoding="utf-8")
        script.chmod(0o755)
        return Provider(name=name, label=name, binary=str(script), stdin_prompt=stdin)

    def test_detect_cli_error_on_quota(self) -> None:
        from guardian.ai import detect_cli_error

        self.assertIn("quota", detect_cli_error("You've hit your weekly limit · resets Dec 6, 1pm") or "")
        self.assertIsNone(detect_cli_error("Résumé : la swap est saturée."))

    def test_build_command_uses_flags_without_shell(self) -> None:
        from guardian.ai import PROVIDERS, build_command

        vibe = next(item for item in PROVIDERS if item.name == "vibe")
        command = build_command(vibe, Path("/tmp/p.txt"), self.config, 60)
        self.assertEqual(command[0], "vibe")
        self.assertIn("--prompt-file", command)
        self.assertIn("--max-price", command, "le coût doit être borné")
        self.assertIn("--time-limit", command)
        self.assertNotIn("/bin/sh", command)

    def test_ollama_uses_configured_model(self) -> None:
        from guardian.ai import PROVIDERS, build_command

        ollama = next(item for item in PROVIDERS if item.name == "ollama")
        self.config.set("ai.local_model", "mistral:7b")
        self.assertIn("mistral:7b", build_command(ollama, Path("/tmp/p"), self.config, 30))

    def test_prompt_is_anonymised(self) -> None:
        from guardian.ai import build_prompt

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
        from guardian import ai

        with mock.patch.object(ai, "run") as runner:
            result = ai.ask("test", self.config, provider_name=None, hours=1, print_prompt=True)
            runner.assert_not_called()
        self.assertTrue(result.ok)
        self.assertTrue(result.prompt)
        self.assertEqual(result.text, "")

    def test_ask_returns_output_and_cleans_prompt_file(self) -> None:
        from guardian import ai, paths

        provider = self._provider("ok", "Résumé : tout va bien.\nActions sûres : aucune.")
        with mock.patch.object(ai, "PROVIDERS", (provider,)), mock.patch.object(
            paths, "tmp_dir", return_value=Path(self.tmp)
        ):
            result = ai.ask("question", self.config, provider_name="ok", hours=1)
        self.assertTrue(result.ok, result.error)
        self.assertIn("tout va bien", result.text)
        self.assertEqual(list(Path(self.tmp).glob("prompt-*.txt")), [], "le prompt doit être effacé")

    def test_fallback_to_next_provider(self) -> None:
        from guardian import ai

        failing = self._provider("limite", "You've hit your weekly limit · resets soon")
        working = self._provider("secours", "Résumé : analyse de secours.")
        with mock.patch.object(ai, "PROVIDERS", (failing, working)):
            result = ai.ask("question", self.config, hours=1)
        self.assertTrue(result.ok, result.error)
        self.assertEqual(result.provider, "secours")
        self.assertIn("limite", result.error, "l'échec précédent doit être signalé")

    def test_explicit_provider_does_not_fallback(self) -> None:
        from guardian import ai

        failing = self._provider("limite2", "rate limit exceeded")
        working = self._provider("secours2", "Résumé : ne doit pas être utilisé.")
        with mock.patch.object(ai, "PROVIDERS", (failing, working)):
            result = ai.ask("question", self.config, provider_name="limite2", hours=1)
        self.assertFalse(result.ok)
        self.assertEqual(result.provider, "limite2")

    def test_output_is_truncated(self) -> None:
        from guardian import ai

        provider = self._provider("long", "x" * 5000)
        self.config.set("ai.max_output_chars", 500)
        with mock.patch.object(ai, "PROVIDERS", (provider,)):
            result = ai.ask("question", self.config, provider_name="long", hours=1)
        self.assertTrue(result.ok)
        self.assertEqual(len(result.text), 500)

    def test_summary_keeps_first_line(self) -> None:
        from guardian.ai import AiResult

        result = AiResult(True, "vibe", "Résumé : swap saturée.\nCauses probables : trop d'onglets.", "", 1.0)
        self.assertEqual(result.summary(), "swap saturée.")

    def test_unknown_provider_is_reported(self) -> None:
        from guardian import ai

        result = ai.ask("question", self.config, provider_name="inexistant", hours=1)
        self.assertFalse(result.ok)
        self.assertIn("aucun assistant", result.error)


class VoiceTests(unittest.TestCase):
    def setUp(self) -> None:
        from guardian.notifications.voice import Speaker

        # Aucun fichier d'état réel ne doit influencer les tests.
        state = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, state, ignore_errors=True)
        for name, target in (("voice_flag_enabled", "VOICE_ENABLED"), ("voice_flag_disabled", "VOICE_DISABLED")):
            patcher = mock.patch(f"guardian.notifications.voice.{name}", return_value=state / target)
            patcher.start()
            self.addCleanup(patcher.stop)

        self.speaker = Speaker(enabled=True, min_severity="critical", cooldown_seconds=0.0)
        self.speaker._available = True

    def test_disabled_speaker_never_calls_spd_say(self) -> None:
        self.speaker.enabled = False
        with mock.patch("guardian.notifications.voice.run", return_value=mock.Mock(returncode=0)) as runner:
            self.assertFalse(self.speaker.announce("Alerte critique", "critical"))
            runner.assert_not_called()

    def test_severity_threshold_is_respected(self) -> None:
        with mock.patch("guardian.notifications.voice.run", return_value=mock.Mock(returncode=0)) as runner:
            self.assertFalse(self.speaker.announce("Simple avertissement", "warning"))
            runner.assert_not_called()
            self.assertTrue(self.speaker.announce("Mémoire critique", "critical"))
            runner.assert_called_once()

    def test_cooldown_prevents_repetition(self) -> None:
        self.speaker.cooldown_seconds = 600.0
        with mock.patch("guardian.notifications.voice.run", return_value=mock.Mock(returncode=0)):
            self.assertTrue(self.speaker.announce("Mémoire critique", "critical"))
            self.assertFalse(self.speaker.announce("Mémoire critique encore", "critical"))

    def test_hourly_quota(self) -> None:
        self.speaker.max_per_hour = 2
        with mock.patch("guardian.notifications.voice.run", return_value=mock.Mock(returncode=0)):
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
            with mock.patch("guardian.notifications.voice.voice_flag_enabled", return_value=enabled_flag), mock.patch(
                "guardian.notifications.voice.voice_flag_disabled", return_value=disabled_flag
            ):
                self.speaker.enabled = False
                self.assertFalse(self.speaker.active)
                enabled_flag.write_text("on", encoding="utf-8")
                self.assertTrue(self.speaker.active)
                disabled_flag.write_text("off", encoding="utf-8")
                self.assertFalse(self.speaker.active, "la coupure doit être prioritaire")

    def test_speaker_reads_configuration(self) -> None:
        from guardian.notifications import build_speaker

        config = Config(data=_deep_merge(FALLBACK, {"voice": {"enabled": True, "min_severity": "warning"}}))
        speaker = build_speaker(config)
        self.assertTrue(speaker.enabled)
        self.assertEqual(speaker.min_severity, "warning")


class CliTests(unittest.TestCase):
    def test_all_commands_registered(self) -> None:
        from guardian.cli import COMMANDS, build_parser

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

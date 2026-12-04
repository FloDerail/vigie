"""Surveillance des ressources : mémoire, CPU, GPU, écrans, disque, applications."""

from .cpu import CpuSnapshot, CpuWatcher
from .displays import Display, DisplaysSnapshot, DisplaysWatcher
from .disk import DiskSnapshot, DiskWatcher
from .gpu import GpuSnapshot, GpuWatcher
from .memory import MemorySnapshot, MemoryWatcher
from .processes import AppGroup, ProcessInfo, ProcessWatcher
from .engine import Snapshot, MonitorEngine

__all__ = [
    "CpuSnapshot",
    "CpuWatcher",
    "Display",
    "DisplaysSnapshot",
    "DisplaysWatcher",
    "DiskSnapshot",
    "DiskWatcher",
    "GpuSnapshot",
    "GpuWatcher",
    "MemorySnapshot",
    "MemoryWatcher",
    "AppGroup",
    "ProcessInfo",
    "ProcessWatcher",
    "Snapshot",
    "MonitorEngine",
]

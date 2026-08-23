"""Hash-verified Windows packaging, installation, backup, and recovery."""

from .backup import BackupManager
from .configuration import ConfigurationResult, ConfigurationWizard
from .crash_recovery import CrashRecoveryManager, LaunchState
from .installer import InstallResult, ReleaseInstaller
from .manifest import ReleaseManifestBuilder
from .models import InstallRecord, ReleaseFile, ReleaseManifest, parse_version
from .package import ReleasePackage, ReleasePackageBuilder
from .startup import StartupManager, StartupStatus
from .validation import ReleaseValidation, ReleaseValidator

__all__ = [
    "BackupManager",
    "ConfigurationResult",
    "ConfigurationWizard",
    "CrashRecoveryManager",
    "InstallRecord",
    "InstallResult",
    "LaunchState",
    "ReleaseFile",
    "ReleaseInstaller",
    "ReleaseManifest",
    "ReleaseManifestBuilder",
    "ReleasePackage",
    "ReleasePackageBuilder",
    "ReleaseValidation",
    "ReleaseValidator",
    "StartupManager",
    "StartupStatus",
    "parse_version",
]

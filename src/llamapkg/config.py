# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""XDG paths and TOML configuration management for LlamaPkg."""

from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import sys
import tomllib
from typing import Any

from llamapkg import __cli_name__, __version__

VALID_DEPLOY_MODES = ("symlink", "hardlink", "copy")
VALID_GUI_TOOLKITS = ("auto", "qt", "gtk")
VALID_UI_THEMES = ("dark", "light", "system", "high-contrast")
VALID_UPDATE_CHANNELS = ("stable", "nightly")
VALID_UI_LANGUAGES = ("auto", "en", "es", "pt_BR", "fr", "de", "pl", "ko", "ja")
DEFAULT_CURSEFORGE_BASE_URL = "https://api.curseforge.com"
DEFAULT_CURSEFORGE_GAME_ID = 78062  # The Sims 4
DEFAULT_PATREON_BASE_URL = "https://www.patreon.com"
DEFAULT_USER_AGENT = f"LlamaPkg/{__version__} (+https://github.com/toastloop/llamapkg)"


def default_deploy_mode(platform: str | None = None) -> str:
    """Return the safest zero-privilege default deploy mode for the host OS."""
    plat = (platform or sys.platform).lower()
    if plat.startswith("win"):
        return "hardlink"
    return "symlink"


@dataclass(slots=True)
class AppPaths:
    """Resolved OS-native directory layout for LlamaPkg (XDG / macOS Library / Windows AppData)."""

    config_dir: Path
    data_dir: Path
    cache_dir: Path

    @classmethod
    def resolve(
        cls,
        env: dict[str, str] | None = None,
        *,
        platform: str | None = None,
    ) -> AppPaths:
        environ = os.environ if env is None else env
        plat = (platform or sys.platform).lower()

        if plat.startswith("win"):
            home = Path(
                environ.get("USERPROFILE") or environ.get("HOME") or str(Path.home())
            ).expanduser()
            roaming = Path(environ.get("APPDATA") or (home / "AppData" / "Roaming")).expanduser()
            local = Path(environ.get("LOCALAPPDATA") or (home / "AppData" / "Local")).expanduser()
            default_config = roaming / "LlamaPkg"
            default_data = local / "LlamaPkg"
            default_cache = local / "LlamaPkg" / "Cache"
        elif plat == "darwin":
            home = Path(environ.get("HOME", str(Path.home()))).expanduser()
            app_support = home / "Library" / "Application Support" / "LlamaPkg"
            default_config = (
                Path(environ["XDG_CONFIG_HOME"]).expanduser() / __cli_name__
                if environ.get("XDG_CONFIG_HOME")
                else app_support
            )
            default_data = (
                Path(environ["XDG_DATA_HOME"]).expanduser() / __cli_name__
                if environ.get("XDG_DATA_HOME")
                else app_support
            )
            default_cache = (
                Path(environ["XDG_CACHE_HOME"]).expanduser() / __cli_name__
                if environ.get("XDG_CACHE_HOME")
                else (home / "Library" / "Caches" / "LlamaPkg")
            )
        else:
            home = Path(environ.get("HOME", str(Path.home()))).expanduser()
            xdg_config = Path(environ.get("XDG_CONFIG_HOME") or (home / ".config")).expanduser()
            xdg_data = Path(
                environ.get("XDG_DATA_HOME") or (home / ".local" / "share")
            ).expanduser()
            xdg_cache = Path(environ.get("XDG_CACHE_HOME") or (home / ".cache")).expanduser()
            default_config = xdg_config / __cli_name__
            default_data = xdg_data / __cli_name__
            default_cache = xdg_cache / __cli_name__

        if environ.get("LLAMAPKG_CONFIG_DIR"):
            config_dir = Path(environ["LLAMAPKG_CONFIG_DIR"]).expanduser()
        else:
            config_dir = default_config

        if environ.get("LLAMAPKG_DATA_DIR"):
            data_dir = Path(environ["LLAMAPKG_DATA_DIR"]).expanduser()
        else:
            data_dir = default_data

        if environ.get("LLAMAPKG_CACHE_DIR"):
            cache_dir = Path(environ["LLAMAPKG_CACHE_DIR"]).expanduser()
        else:
            cache_dir = default_cache

        return cls(config_dir=config_dir, data_dir=data_dir, cache_dir=cache_dir)

    @property
    def config_file(self) -> Path:
        return self.config_dir / "config.toml"

    @property
    def db_file(self) -> Path:
        return self.data_dir / "llamapkg.db"

    @property
    def staging_dir(self) -> Path:
        return self.data_dir / "staging"

    @property
    def downloads_dir(self) -> Path:
        return self.data_dir / "downloads"

    @property
    def profiles_dir(self) -> Path:
        return self.data_dir / "profiles"

    @property
    def trash_dir(self) -> Path:
        return self.data_dir / "trash"

    @property
    def bundles_dir(self) -> Path:
        return self.data_dir / "bundles"

    @property
    def rollbacks_dir(self) -> Path:
        return self.data_dir / "rollbacks"

    def ensure_dirs(self) -> None:
        self.config_dir.mkdir(parents=True, exist_ok=True)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.staging_dir.mkdir(parents=True, exist_ok=True)
        self.downloads_dir.mkdir(parents=True, exist_ok=True)
        self.profiles_dir.mkdir(parents=True, exist_ok=True)
        self.trash_dir.mkdir(parents=True, exist_ok=True)
        self.bundles_dir.mkdir(parents=True, exist_ok=True)
        self.rollbacks_dir.mkdir(parents=True, exist_ok=True)
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    def to_dict(self) -> dict[str, str]:
        return {
            "config_dir": str(self.config_dir),
            "config_file": str(self.config_file),
            "data_dir": str(self.data_dir),
            "db_file": str(self.db_file),
            "staging_dir": str(self.staging_dir),
            "downloads_dir": str(self.downloads_dir),
            "profiles_dir": str(self.profiles_dir),
            "bundles_dir": str(self.bundles_dir),
            "trash_dir": str(self.trash_dir),
            "cache_dir": str(self.cache_dir),
        }


@dataclass(slots=True)
class CurseForgeConfig:
    """Configuration for the CurseForge Core API v1 provider."""

    api_key: str | None = None
    base_url: str = DEFAULT_CURSEFORGE_BASE_URL
    game_id: int = DEFAULT_CURSEFORGE_GAME_ID
    user_agent: str = DEFAULT_USER_AGENT
    timeout_seconds: float = 20.0

    def to_safe_dict(self) -> dict[str, Any]:
        return {
            "api_key": mask_secret(self.api_key),
            "api_key_configured": bool(self.api_key),
            "base_url": self.base_url,
            "game_id": self.game_id,
            "user_agent": self.user_agent,
            "timeout_seconds": self.timeout_seconds,
        }


@dataclass(slots=True)
class PatreonConfig:
    """Configuration for the Patreon provider (optional OAuth2 v2 token & RSS/handoff)."""

    access_token: str | None = None
    base_url: str = DEFAULT_PATREON_BASE_URL
    user_agent: str = DEFAULT_USER_AGENT
    timeout_seconds: float = 20.0

    def to_safe_dict(self) -> dict[str, Any]:
        return {
            "access_token": mask_secret(self.access_token),
            "access_token_configured": bool(self.access_token),
            "base_url": self.base_url,
            "user_agent": self.user_agent,
            "timeout_seconds": self.timeout_seconds,
        }


@dataclass(slots=True)
class WebConfig:
    """Configuration for the custom website (`web`) provider."""

    user_agent: str = DEFAULT_USER_AGENT
    timeout_seconds: float = 20.0

    def to_safe_dict(self) -> dict[str, Any]:
        return {
            "user_agent": self.user_agent,
            "timeout_seconds": self.timeout_seconds,
        }


DEFAULT_VIRUSTOTAL_BASE_URL = "https://www.virustotal.com/api/v3"
DEFAULT_ITCH_API_BASE_URL = "https://itch.io/api/1"


@dataclass(slots=True)
class ItchConfig:
    """Configuration for the itch.io (`itch`) provider."""

    api_key: str | None = None
    api_base_url: str = DEFAULT_ITCH_API_BASE_URL
    user_agent: str = DEFAULT_USER_AGENT
    timeout_seconds: float = 20.0

    def to_safe_dict(self) -> dict[str, Any]:
        return {
            "api_key": mask_secret(self.api_key),
            "api_key_configured": bool(self.api_key),
            "api_base_url": self.api_base_url,
            "user_agent": self.user_agent,
            "timeout_seconds": self.timeout_seconds,
        }


@dataclass(slots=True)
class UiConfig:
    """Configuration for LlamaPkg GUI/TUI frontends."""

    toolkit: str = "auto"  # "auto" | "qt" | "gtk"
    theme: str = "dark"  # "dark" | "light" | "system" | "high-contrast"
    language: str = "auto"  # "auto" | "en" | "es" | "pt_BR" | "fr" | "de" | "pl" | "ko" | "ja"
    check_updates: bool = False  # Strictly opt-in GitHub Releases self-update check
    update_channel: str = "stable"  # "stable" | "nightly"

    def to_safe_dict(self) -> dict[str, Any]:
        return {
            "toolkit": self.toolkit,
            "theme": self.theme,
            "language": self.language,
            "check_updates": self.check_updates,
            "update_channel": self.update_channel,
        }


def normalize_security_exclusions(values: list[str] | str | None) -> list[str]:
    """Normalize mod slugs/names excluded from the 3-Layer Mod Security Scanner."""
    if values is None:
        return []
    raw_items = [values] if isinstance(values, str) else list(values)
    out: list[str] = []
    seen: set[str] = set()
    for item in raw_items:
        for piece in str(item).replace("\n", ",").split(","):
            cleaned = piece.strip().lower()
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                out.append(cleaned)
    out.sort()
    return out


def normalize_compat_feed_urls(values: list[str] | str | None) -> list[str]:
    """Normalize Patch Compatibility feed URLs or local JSON file paths."""
    if values is None:
        return []
    raw_items = [values] if isinstance(values, str) else list(values)
    out: list[str] = []
    seen: set[str] = set()
    for item in raw_items:
        for piece in str(item).replace("\n", ",").split(","):
            cleaned = piece.strip()
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                out.append(cleaned)
    return out


@dataclass(slots=True)
class CompatConfig:
    """Configuration for the Patch Compatibility Status Checker (community broken-mod feeds)."""

    feed_urls: list[str] = field(default_factory=list)
    timeout_seconds: float = 15.0
    auto_check_on_patch: bool = True

    def to_safe_dict(self) -> dict[str, Any]:
        return {
            "feed_urls": list(self.feed_urls),
            "timeout_seconds": self.timeout_seconds,
            "auto_check_on_patch": self.auto_check_on_patch,
        }


@dataclass(slots=True)
class SecurityConfig:
    """Configuration for the 3-Layer Mod Security Scanner."""

    scan_on_install: bool = True
    virustotal_api_key: str | None = None
    virustotal_base_url: str = DEFAULT_VIRUSTOTAL_BASE_URL
    virustotal_timeout_seconds: float = 15.0
    excluded_slugs: list[str] = field(default_factory=list)

    def to_safe_dict(self) -> dict[str, Any]:
        return {
            "scan_on_install": self.scan_on_install,
            "virustotal_api_key": mask_secret(self.virustotal_api_key),
            "virustotal_api_key_configured": bool(self.virustotal_api_key),
            "virustotal_base_url": self.virustotal_base_url,
            "virustotal_timeout_seconds": self.virustotal_timeout_seconds,
            "excluded_slugs": list(self.excluded_slugs),
        }


@dataclass(slots=True)
class AppConfig:
    """Top-level LlamaPkg runtime configuration."""

    mods_dir: Path | None = None
    tray_dir: Path | None = None
    deploy_mode: str = field(default_factory=default_deploy_mode)
    browser_downloads_dir: Path | None = None
    curseforge: CurseForgeConfig = field(default_factory=CurseForgeConfig)
    patreon: PatreonConfig = field(default_factory=PatreonConfig)
    itch: ItchConfig = field(default_factory=ItchConfig)
    web: WebConfig = field(default_factory=WebConfig)
    ui: UiConfig = field(default_factory=UiConfig)
    security: SecurityConfig = field(default_factory=SecurityConfig)
    compat: CompatConfig = field(default_factory=CompatConfig)

    def to_safe_dict(self) -> dict[str, Any]:
        return {
            "mods_dir": str(self.mods_dir) if self.mods_dir else None,
            "tray_dir": str(self.tray_dir) if self.tray_dir else None,
            "deploy_mode": self.deploy_mode,
            "browser_downloads_dir": (
                str(self.browser_downloads_dir) if self.browser_downloads_dir else None
            ),
            "curseforge": self.curseforge.to_safe_dict(),
            "patreon": self.patreon.to_safe_dict(),
            "itch": self.itch.to_safe_dict(),
            "web": self.web.to_safe_dict(),
            "ui": self.ui.to_safe_dict(),
            "security": self.security.to_safe_dict(),
            "compat": self.compat.to_safe_dict(),
        }


def mask_secret(value: str | None) -> str | None:
    """Return a non-sensitive summary of an API key without exposing any key characters."""
    if not value:
        return None
    return f"<configured, len={len(value)}>"


def _toml_escape(value: str) -> str:
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )
    return f'"{escaped}"'


def load_config(paths: AppPaths, env: dict[str, str] | None = None) -> AppConfig:
    """Load config.toml if present and apply environment variable overrides."""
    environ = os.environ if env is None else env
    raw: dict[str, Any] = {}
    if paths.config_file.is_file():
        with paths.config_file.open("rb") as fh:
            raw = tomllib.load(fh)

    mods_dir_raw = raw.get("mods_dir")
    mods_dir = Path(mods_dir_raw).expanduser() if mods_dir_raw else None

    tray_dir_raw = raw.get("tray_dir")
    tray_dir = Path(tray_dir_raw).expanduser() if tray_dir_raw else None

    browser_dl_raw = raw.get("browser_downloads_dir")
    browser_downloads_dir = Path(browser_dl_raw).expanduser() if browser_dl_raw else None

    deploy_mode = str(raw.get("deploy_mode") or "symlink").strip().lower()
    if deploy_mode not in VALID_DEPLOY_MODES:
        raise ValueError(
            f"Invalid deploy_mode {deploy_mode!r} in {paths.config_file}; "
            f"expected one of {', '.join(VALID_DEPLOY_MODES)}"
        )

    cf_raw = raw.get("curseforge") if isinstance(raw.get("curseforge"), dict) else {}
    cf = CurseForgeConfig(
        api_key=cf_raw.get("api_key") or None,
        base_url=str(cf_raw.get("base_url") or DEFAULT_CURSEFORGE_BASE_URL).rstrip("/"),
        game_id=int(cf_raw.get("game_id") or DEFAULT_CURSEFORGE_GAME_ID),
        user_agent=str(cf_raw.get("user_agent") or DEFAULT_USER_AGENT),
        timeout_seconds=float(cf_raw.get("timeout_seconds") or 20.0),
    )

    pt_raw = raw.get("patreon") if isinstance(raw.get("patreon"), dict) else {}
    pt = PatreonConfig(
        access_token=pt_raw.get("access_token") or None,
        base_url=str(pt_raw.get("base_url") or DEFAULT_PATREON_BASE_URL).rstrip("/"),
        user_agent=str(pt_raw.get("user_agent") or DEFAULT_USER_AGENT),
        timeout_seconds=float(pt_raw.get("timeout_seconds") or 20.0),
    )

    itch_raw = raw.get("itch") if isinstance(raw.get("itch"), dict) else {}
    itch = ItchConfig(
        api_key=itch_raw.get("api_key") or None,
        api_base_url=str(itch_raw.get("api_base_url") or DEFAULT_ITCH_API_BASE_URL).rstrip("/"),
        user_agent=str(itch_raw.get("user_agent") or DEFAULT_USER_AGENT),
        timeout_seconds=float(itch_raw.get("timeout_seconds") or 20.0),
    )

    web_raw = raw.get("web") if isinstance(raw.get("web"), dict) else {}
    web = WebConfig(
        user_agent=str(web_raw.get("user_agent") or DEFAULT_USER_AGENT),
        timeout_seconds=float(web_raw.get("timeout_seconds") or 20.0),
    )

    ui_raw = raw.get("ui") if isinstance(raw.get("ui"), dict) else {}
    ui_toolkit = str(ui_raw.get("toolkit") or "auto").strip().lower()
    if ui_toolkit not in VALID_GUI_TOOLKITS:
        raise ValueError(
            f"Invalid ui.toolkit {ui_toolkit!r} in {paths.config_file}; "
            f"expected one of {', '.join(VALID_GUI_TOOLKITS)}"
        )
    ui_theme = str(ui_raw.get("theme") or "dark").strip().lower()
    if ui_theme not in VALID_UI_THEMES:
        raise ValueError(
            f"Invalid ui.theme {ui_theme!r} in {paths.config_file}; "
            f"expected one of {', '.join(VALID_UI_THEMES)}"
        )
    ui_lang = str(ui_raw.get("language") or "auto").strip()
    if ui_lang not in VALID_UI_LANGUAGES:
        ui_lang = "auto"
    ui_check_updates = bool(ui_raw.get("check_updates", False))
    ui_channel = str(ui_raw.get("update_channel") or "stable").strip().lower()
    if ui_channel not in VALID_UPDATE_CHANNELS:
        raise ValueError(
            f"Invalid ui.update_channel {ui_channel!r} in {paths.config_file}; "
            f"expected one of {', '.join(VALID_UPDATE_CHANNELS)}"
        )
    ui = UiConfig(
        toolkit=ui_toolkit,
        theme=ui_theme,
        language=ui_lang,
        check_updates=ui_check_updates,
        update_channel=ui_channel,
    )

    sec_raw = raw.get("security") if isinstance(raw.get("security"), dict) else {}
    raw_excl = sec_raw.get("excluded_slugs")
    security = SecurityConfig(
        scan_on_install=bool(sec_raw.get("scan_on_install", True)),
        virustotal_api_key=sec_raw.get("virustotal_api_key") or None,
        virustotal_base_url=str(
            sec_raw.get("virustotal_base_url") or DEFAULT_VIRUSTOTAL_BASE_URL
        ).rstrip("/"),
        virustotal_timeout_seconds=float(sec_raw.get("virustotal_timeout_seconds") or 15.0),
        excluded_slugs=normalize_security_exclusions(
            raw_excl if isinstance(raw_excl, (list, str)) else None
        ),
    )

    compat_raw = raw.get("compat") if isinstance(raw.get("compat"), dict) else {}
    raw_feeds = compat_raw.get("feed_urls")
    compat = CompatConfig(
        feed_urls=normalize_compat_feed_urls(
            raw_feeds if isinstance(raw_feeds, (list, str)) else None
        ),
        timeout_seconds=float(compat_raw.get("timeout_seconds") or 15.0),
        auto_check_on_patch=bool(compat_raw.get("auto_check_on_patch", True)),
    )

    # Environment overrides take precedence over config.toml.
    if environ.get("LLAMAPKG_MODS_DIR"):
        mods_dir = Path(environ["LLAMAPKG_MODS_DIR"]).expanduser()
    if environ.get("LLAMAPKG_TRAY_DIR"):
        tray_dir = Path(environ["LLAMAPKG_TRAY_DIR"]).expanduser()
    if environ.get("LLAMAPKG_BROWSER_DOWNLOADS_DIR"):
        browser_downloads_dir = Path(environ["LLAMAPKG_BROWSER_DOWNLOADS_DIR"]).expanduser()
    if environ.get("LLAMAPKG_DEPLOY_MODE"):
        env_mode = environ["LLAMAPKG_DEPLOY_MODE"].strip().lower()
        if env_mode not in VALID_DEPLOY_MODES:
            raise ValueError(
                f"Invalid LLAMAPKG_DEPLOY_MODE {env_mode!r}; "
                f"expected one of {', '.join(VALID_DEPLOY_MODES)}"
            )
        deploy_mode = env_mode

    env_cf_key = environ.get("LLAMAPKG_CURSEFORGE_API_KEY") or environ.get("CURSEFORGE_API_KEY")
    if env_cf_key:
        cf.api_key = env_cf_key.strip()
    if environ.get("LLAMAPKG_CURSEFORGE_BASE_URL"):
        cf.base_url = environ["LLAMAPKG_CURSEFORGE_BASE_URL"].strip().rstrip("/")
    if environ.get("LLAMAPKG_CURSEFORGE_USER_AGENT"):
        cf.user_agent = environ["LLAMAPKG_CURSEFORGE_USER_AGENT"].strip()

    env_pt_token = environ.get("LLAMAPKG_PATREON_ACCESS_TOKEN") or environ.get("PATREON_ACCESS_TOKEN")
    if env_pt_token:
        pt.access_token = env_pt_token.strip()
    if environ.get("LLAMAPKG_PATREON_BASE_URL"):
        pt.base_url = environ["LLAMAPKG_PATREON_BASE_URL"].strip().rstrip("/")

    env_itch_key = environ.get("LLAMAPKG_ITCH_API_KEY") or environ.get("ITCH_API_KEY")
    if env_itch_key:
        itch.api_key = env_itch_key.strip()
    if environ.get("LLAMAPKG_ITCH_API_BASE_URL"):
        itch.api_base_url = environ["LLAMAPKG_ITCH_API_BASE_URL"].strip().rstrip("/")
    if environ.get("LLAMAPKG_GUI_TOOLKIT"):
        env_tk = environ["LLAMAPKG_GUI_TOOLKIT"].strip().lower()
        if env_tk not in VALID_GUI_TOOLKITS:
            raise ValueError(
                f"Invalid LLAMAPKG_GUI_TOOLKIT {env_tk!r}; "
                f"expected one of {', '.join(VALID_GUI_TOOLKITS)}"
            )
        ui.toolkit = env_tk
    if environ.get("LLAMAPKG_UI_THEME"):
        env_theme = environ["LLAMAPKG_UI_THEME"].strip().lower()
        if env_theme not in VALID_UI_THEMES:
            raise ValueError(
                f"Invalid LLAMAPKG_UI_THEME {env_theme!r}; "
                f"expected one of {', '.join(VALID_UI_THEMES)}"
            )
        ui.theme = env_theme
    if environ.get("LLAMAPKG_LANG"):
        env_lang = environ["LLAMAPKG_LANG"].strip()
        if env_lang in VALID_UI_LANGUAGES:
            ui.language = env_lang
    if environ.get("LLAMAPKG_UPDATE_CHANNEL"):
        env_ch = environ["LLAMAPKG_UPDATE_CHANNEL"].strip().lower()
        if env_ch in VALID_UPDATE_CHANNELS:
            ui.update_channel = env_ch

    env_vt_key = environ.get("LLAMAPKG_VIRUSTOTAL_API_KEY") or environ.get("VIRUSTOTAL_API_KEY")
    if env_vt_key:
        security.virustotal_api_key = env_vt_key.strip()
    if environ.get("LLAMAPKG_VIRUSTOTAL_BASE_URL"):
        security.virustotal_base_url = environ["LLAMAPKG_VIRUSTOTAL_BASE_URL"].strip().rstrip("/")
    if environ.get("LLAMAPKG_COMPAT_FEED_URLS"):
        compat.feed_urls = normalize_compat_feed_urls(environ["LLAMAPKG_COMPAT_FEED_URLS"])

    return AppConfig(
        mods_dir=mods_dir,
        tray_dir=tray_dir,
        deploy_mode=deploy_mode,
        browser_downloads_dir=browser_downloads_dir,
        curseforge=cf,
        patreon=pt,
        itch=itch,
        web=web,
        ui=ui,
        security=security,
        compat=compat,
    )


def save_config(config: AppConfig, paths: AppPaths) -> Path:
    """Persist AppConfig to `~/.config/llamapkg/config.toml`."""
    paths.config_dir.mkdir(parents=True, exist_ok=True)
    lines: list[str] = [
        "# LlamaPkg configuration",
        "# Unofficial, fan-made Linux package manager for The Sims 4.",
        "",
    ]
    if config.mods_dir is not None:
        lines.append(f"mods_dir = {_toml_escape(str(config.mods_dir))}")
    if config.tray_dir is not None:
        lines.append(f"tray_dir = {_toml_escape(str(config.tray_dir))}")
    lines.append(f"deploy_mode = {_toml_escape(config.deploy_mode)}")
    if config.browser_downloads_dir is not None:
        lines.append(
            f"browser_downloads_dir = {_toml_escape(str(config.browser_downloads_dir))}"
        )
    lines.append("")
    lines.append("[curseforge]")
    if config.curseforge.api_key:
        lines.append(f"api_key = {_toml_escape(config.curseforge.api_key)}")
    lines.append(f"base_url = {_toml_escape(config.curseforge.base_url)}")
    lines.append(f"game_id = {int(config.curseforge.game_id)}")
    lines.append(f"user_agent = {_toml_escape(config.curseforge.user_agent)}")
    lines.append(f"timeout_seconds = {float(config.curseforge.timeout_seconds):g}")
    lines.append("")
    lines.append("[patreon]")
    if config.patreon.access_token:
        lines.append(f"access_token = {_toml_escape(config.patreon.access_token)}")
    lines.append(f"base_url = {_toml_escape(config.patreon.base_url)}")
    lines.append(f"user_agent = {_toml_escape(config.patreon.user_agent)}")
    lines.append(f"timeout_seconds = {float(config.patreon.timeout_seconds):g}")
    lines.append("")
    lines.append("[itch]")
    if config.itch.api_key:
        lines.append(f"api_key = {_toml_escape(config.itch.api_key)}")
    lines.append(f"api_base_url = {_toml_escape(config.itch.api_base_url)}")
    lines.append(f"user_agent = {_toml_escape(config.itch.user_agent)}")
    lines.append(f"timeout_seconds = {float(config.itch.timeout_seconds):g}")
    lines.append("")
    lines.append("[ui]")
    lines.append(f"toolkit = {_toml_escape(config.ui.toolkit)}")
    lines.append(f"theme = {_toml_escape(config.ui.theme)}")
    lines.append(f"language = {_toml_escape(config.ui.language)}")
    lines.append(f"check_updates = {'true' if config.ui.check_updates else 'false'}")
    lines.append(f"update_channel = {_toml_escape(config.ui.update_channel)}")
    lines.append("")
    lines.append("[security]")
    lines.append(f"scan_on_install = {'true' if config.security.scan_on_install else 'false'}")
    if config.security.virustotal_api_key:
        lines.append(f"virustotal_api_key = {_toml_escape(config.security.virustotal_api_key)}")
    lines.append(f"virustotal_base_url = {_toml_escape(config.security.virustotal_base_url)}")
    lines.append(f"virustotal_timeout_seconds = {float(config.security.virustotal_timeout_seconds):g}")
    excl = normalize_security_exclusions(config.security.excluded_slugs)
    if excl:
        formatted = ", ".join(_toml_escape(s) for s in excl)
        lines.append(f"excluded_slugs = [{formatted}]")
    lines.append("")
    lines.append("[compat]")
    compat_feeds = normalize_compat_feed_urls(config.compat.feed_urls)
    if compat_feeds:
        formatted_feeds = ", ".join(_toml_escape(u) for u in compat_feeds)
        lines.append(f"feed_urls = [{formatted_feeds}]")
    lines.append(f"timeout_seconds = {float(config.compat.timeout_seconds):g}")
    lines.append(f"auto_check_on_patch = {'true' if config.compat.auto_check_on_patch else 'false'}")
    lines.append("")

    content = "\n".join(lines)
    paths.config_file.write_text(content, encoding="utf-8")
    if (
        config.curseforge.api_key
        or config.patreon.access_token
        or config.itch.api_key
        or config.security.virustotal_api_key
    ):
        try:
            os.chmod(paths.config_file, 0o600)
        except OSError:
            pass
    return paths.config_file


def set_config_value(key: str, value: str, paths: AppPaths) -> AppConfig:
    """Update a single configuration key in config.toml and return the updated config."""
    # Load without env overrides so we persist the file's own state cleanly.
    config = load_config(paths, env={})
    normalized = key.strip().lower()

    if normalized == "mods_dir":
        config.mods_dir = Path(value).expanduser() if value.strip() else None
    elif normalized == "tray_dir":
        config.tray_dir = Path(value).expanduser() if value.strip() else None
    elif normalized == "browser_downloads_dir":
        config.browser_downloads_dir = Path(value).expanduser() if value.strip() else None
    elif normalized == "deploy_mode":
        mode = value.strip().lower()
        if mode not in VALID_DEPLOY_MODES:
            raise ValueError(
                f"Invalid deploy_mode {mode!r}; expected one of {', '.join(VALID_DEPLOY_MODES)}"
            )
        config.deploy_mode = mode
    elif normalized == "curseforge.api_key":
        config.curseforge.api_key = value.strip() or None
    elif normalized == "curseforge.base_url":
        config.curseforge.base_url = value.strip().rstrip("/") or DEFAULT_CURSEFORGE_BASE_URL
    elif normalized == "curseforge.game_id":
        config.curseforge.game_id = int(value)
    elif normalized == "curseforge.user_agent":
        config.curseforge.user_agent = value.strip() or DEFAULT_USER_AGENT
    elif normalized == "curseforge.timeout_seconds":
        config.curseforge.timeout_seconds = float(value)
    elif normalized == "patreon.access_token":
        config.patreon.access_token = value.strip() or None
    elif normalized == "patreon.base_url":
        config.patreon.base_url = value.strip().rstrip("/") or DEFAULT_PATREON_BASE_URL
    elif normalized == "patreon.user_agent":
        config.patreon.user_agent = value.strip() or DEFAULT_USER_AGENT
    elif normalized == "patreon.timeout_seconds":
        config.patreon.timeout_seconds = float(value)
    elif normalized == "itch.api_key":
        config.itch.api_key = value.strip() or None
    elif normalized == "itch.api_base_url":
        config.itch.api_base_url = value.strip().rstrip("/") or DEFAULT_ITCH_API_BASE_URL
    elif normalized == "itch.user_agent":
        config.itch.user_agent = value.strip() or DEFAULT_USER_AGENT
    elif normalized == "itch.timeout_seconds":
        config.itch.timeout_seconds = float(value)
    elif normalized == "ui.toolkit":
        tk = value.strip().lower()
        if tk not in VALID_GUI_TOOLKITS:
            raise ValueError(
                f"Invalid ui.toolkit {tk!r}; expected one of {', '.join(VALID_GUI_TOOLKITS)}"
            )
        config.ui.toolkit = tk
    elif normalized in {"ui.theme", "theme"}:
        theme = value.strip().lower()
        if theme not in VALID_UI_THEMES:
            raise ValueError(
                f"Invalid ui.theme {theme!r}; expected one of {', '.join(VALID_UI_THEMES)}"
            )
        config.ui.theme = theme
    elif normalized in {"ui.language", "language"}:
        lang = value.strip()
        if lang not in VALID_UI_LANGUAGES:
            raise ValueError(
                f"Invalid ui.language {lang!r}; expected one of {', '.join(VALID_UI_LANGUAGES)}"
            )
        config.ui.language = lang
    elif normalized == "ui.check_updates":
        config.ui.check_updates = value.strip().lower() in {"1", "true", "yes", "on"}
    elif normalized == "ui.update_channel":
        ch = value.strip().lower()
        if ch not in VALID_UPDATE_CHANNELS:
            raise ValueError(
                f"Invalid ui.update_channel {ch!r}; expected one of {', '.join(VALID_UPDATE_CHANNELS)}"
            )
        config.ui.update_channel = ch
    elif normalized == "security.scan_on_install":
        config.security.scan_on_install = value.strip().lower() in {"1", "true", "yes", "on"}
    elif normalized == "security.virustotal_api_key":
        config.security.virustotal_api_key = value.strip() or None
    elif normalized == "security.virustotal_base_url":
        config.security.virustotal_base_url = (
            value.strip().rstrip("/") or DEFAULT_VIRUSTOTAL_BASE_URL
        )
    elif normalized == "security.virustotal_timeout_seconds":
        config.security.virustotal_timeout_seconds = float(value)
    elif normalized == "security.excluded_slugs":
        config.security.excluded_slugs = normalize_security_exclusions(value)
    elif normalized == "compat.feed_urls":
        config.compat.feed_urls = normalize_compat_feed_urls(value)
    elif normalized == "compat.timeout_seconds":
        config.compat.timeout_seconds = float(value)
    elif normalized == "compat.auto_check_on_patch":
        config.compat.auto_check_on_patch = value.strip().lower() in {"1", "true", "yes", "on"}
    else:
        supported = (
            "mods_dir, tray_dir, deploy_mode, browser_downloads_dir, ui.toolkit, "
            "security.scan_on_install, security.virustotal_api_key, security.virustotal_base_url, "
            "security.virustotal_timeout_seconds, security.excluded_slugs, "
            "compat.feed_urls, compat.timeout_seconds, compat.auto_check_on_patch, "
            "curseforge.api_key, curseforge.base_url, curseforge.game_id, "
            "curseforge.user_agent, curseforge.timeout_seconds, "
            "patreon.access_token, patreon.base_url, patreon.user_agent, patreon.timeout_seconds, "
            "itch.api_key, itch.api_base_url, itch.user_agent, itch.timeout_seconds"
        )
        raise KeyError(f"Unknown config key {key!r}. Supported keys: {supported}")

    save_config(config, paths)
    return config


def add_compat_feed(feed_url: str, paths: AppPaths) -> list[str]:
    """Add a Patch Compatibility feed URL or local JSON path to `[compat] feed_urls`."""
    config = load_config(paths, env={})
    merged = normalize_compat_feed_urls([*config.compat.feed_urls, feed_url])
    config.compat.feed_urls = merged
    save_config(config, paths)
    return merged


def remove_compat_feed(feed_url: str, paths: AppPaths) -> list[str]:
    """Remove a Patch Compatibility feed URL or local JSON path from `[compat] feed_urls`."""
    config = load_config(paths, env={})
    target = feed_url.strip()
    remaining = [u for u in normalize_compat_feed_urls(config.compat.feed_urls) if u != target]
    config.compat.feed_urls = remaining
    save_config(config, paths)
    return remaining


def add_security_exclusion(slug: str, paths: AppPaths) -> list[str]:
    """Add a trusted mod slug/pattern to `[security] excluded_slugs` in config.toml."""
    config = load_config(paths, env={})
    merged = normalize_security_exclusions([*config.security.excluded_slugs, slug])
    config.security.excluded_slugs = merged
    save_config(config, paths)
    return merged


def remove_security_exclusion(slug: str, paths: AppPaths) -> list[str]:
    """Remove a mod slug/pattern from `[security] excluded_slugs` in config.toml."""
    config = load_config(paths, env={})
    target = slug.strip().lower()
    remaining = [s for s in normalize_security_exclusions(config.security.excluded_slugs) if s != target]
    config.security.excluded_slugs = remaining
    save_config(config, paths)
    return remaining

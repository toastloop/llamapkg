# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Provider registry enabling CurseForge in v1 and clean plug-ins (Patreon, GitHub, URLs)."""

from __future__ import annotations

from collections.abc import Callable

from llamapkg.config import AppConfig
from llamapkg.providers.base import ModProvider
from llamapkg.providers.curseforge import CurseForgeProvider
from llamapkg.providers.itch import ItchProvider
from llamapkg.providers.patreon import PatreonProvider
from llamapkg.providers.web import WebProvider

ProviderFactory = Callable[[AppConfig], ModProvider]


class ProviderRegistry:
    """Registry mapping provider names to factory callables."""

    def __init__(self) -> None:
        self._factories: dict[str, ProviderFactory] = {}

    def register(self, name: str, factory: ProviderFactory) -> None:
        self._factories[name.strip().lower()] = factory

    def available(self) -> list[str]:
        return sorted(self._factories.keys())

    def create(self, name: str, config: AppConfig) -> ModProvider:
        key = name.strip().lower()
        if key not in self._factories:
            known = ", ".join(self.available()) or "(none)"
            raise KeyError(
                f"Unknown provider {name!r}. Registered providers: {known}."
            )
        return self._factories[key](config)


def build_default_registry() -> ProviderRegistry:
    """Return the default provider registry (CurseForge, Patreon, itch.io, and custom websites)."""
    registry = ProviderRegistry()
    registry.register("curseforge", lambda cfg: CurseForgeProvider(cfg.curseforge))
    registry.register("patreon", lambda cfg: PatreonProvider(cfg.patreon))
    registry.register("itch", lambda cfg: ItchProvider(cfg.itch))
    registry.register("web", lambda cfg: WebProvider(cfg.web))
    return registry

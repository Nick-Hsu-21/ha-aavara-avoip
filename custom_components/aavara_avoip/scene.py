"""Scene platform exposing PB9700 Master scene presets."""

from __future__ import annotations

from typing import Any

from homeassistant.components.scene import Scene
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .coordinator import AavaraDataUpdateCoordinator
from .entity import AavaraMasterEntity, bind_dynamic_entity_discovery


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up PB9700 scenes."""
    coordinator: AavaraDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]
    bind_dynamic_entity_discovery(
        coordinator,
        async_add_entities,
        lambda: coordinator.data.scenes.keys(),
        lambda scene_id: [AavaraSceneEntity(coordinator, scene_id)],
    )


class AavaraSceneEntity(AavaraMasterEntity, Scene):
    """Represents a saved scene on the PB9700 Master controller."""

    _attr_icon = "mdi:palette-outline"

    def __init__(self, coordinator: AavaraDataUpdateCoordinator, scene_id: str) -> None:
        super().__init__(coordinator)
        self.scene_id = scene_id
        self._attr_unique_id = f"{coordinator.entry.entry_id}_scene_{scene_id}"

    @property
    def name(self) -> str:
        scene = self.coordinator.data.scenes.get(self.scene_id)
        return scene.name if scene else f"Scene {self.scene_id}"

    @property
    def available(self) -> bool:
        return super().available and self.scene_id in self.coordinator.data.scenes

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        scene = self.coordinator.data.scenes.get(self.scene_id)
        if not scene:
            return {}
        return {
            "aavara_role": "scene",
            "scene_id": scene.scene_id,
            "color": scene.color,
            "steps_count": scene.steps_count,
        }

    async def async_activate(self, **kwargs: Any) -> None:
        await self.coordinator.client.async_recall_scene(self.scene_id)
        self.coordinator.data.last_scene_id = self.scene_id
        self.coordinator.async_set_updated_data(self.coordinator.data)

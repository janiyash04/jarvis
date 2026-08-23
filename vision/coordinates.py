"""Explicit coordinate conversions for cropped and resized vision frames."""

from dataclasses import dataclass

from .models import CoordinateSpace, Region


@dataclass(frozen=True)
class CoordinateTransform:
    source_space: CoordinateSpace
    target_space: CoordinateSpace
    scale_x: float
    scale_y: float
    offset_x: float = 0.0
    offset_y: float = 0.0

    def point(self, x: float, y: float) -> tuple[float, float]:
        return (
            x * self.scale_x + self.offset_x,
            y * self.scale_y + self.offset_y,
        )

    def region(self, region: Region) -> Region:
        left, top = self.point(region.x, region.y)
        right, bottom = self.point(
            region.x + region.width,
            region.y + region.height,
        )
        return Region(
            round(left),
            round(top),
            max(1, round(right - left)),
            max(1, round(bottom - top)),
        )

    @classmethod
    def between_frames(
        cls,
        *,
        source_size: tuple[int, int],
        target_size: tuple[int, int],
        source_space: CoordinateSpace = CoordinateSpace.MODEL_IMAGE,
        target_space: CoordinateSpace = CoordinateSpace.PHYSICAL_SCREEN,
        target_origin: tuple[float, float] = (0.0, 0.0),
    ) -> "CoordinateTransform":
        source_width, source_height = source_size
        target_width, target_height = target_size
        if source_width <= 0 or source_height <= 0:
            raise ValueError("source dimensions must be positive")
        if target_width <= 0 or target_height <= 0:
            raise ValueError("target dimensions must be positive")
        return cls(
            source_space=source_space,
            target_space=target_space,
            scale_x=target_width / source_width,
            scale_y=target_height / source_height,
            offset_x=target_origin[0],
            offset_y=target_origin[1],
        )

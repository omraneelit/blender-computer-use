"""Map coordinates between the latest screenshot and the Blender window."""
from dataclasses import dataclass

MIN_SCREENSHOT_SIZE = 200


def fit_scale(width: int, height: int, max_size: int) -> float:
    """Scale that fits the longest window side into max_size, never enlarging."""
    if max_size < MIN_SCREENSHOT_SIZE:
        raise ValueError(f"max_size must be at least {MIN_SCREENSHOT_SIZE}.")
    return min(1.0, max_size / max(width, height))


@dataclass(frozen=True)
class Frame:
    """Size of the latest screenshot; screenshot pixels = window pixels × scale."""

    width: int
    height: int
    window_width: int
    window_height: int
    scale: float

    @classmethod
    def for_window(cls, window_width: int, window_height: int, scale: float) -> "Frame":
        return cls(
            max(1, round(window_width * scale)),
            max(1, round(window_height * scale)),
            window_width,
            window_height,
            scale,
        )

    def to_window(self, x: int, y: int) -> tuple[int, int]:
        if not (0 <= x < self.width and 0 <= y < self.height):
            raise ValueError(
                f"Point ({x}, {y}) is outside the {self.width} × {self.height} screenshot."
            )
        return (
            min(self.window_width - 1, round(x / self.scale)),
            min(self.window_height - 1, round(y / self.scale)),
        )

    def from_window(self, x: int, y: int) -> tuple[int, int]:
        return round(x * self.scale), round(y * self.scale)

    def region_to_window(self, x0: int, y0: int, x1: int, y1: int) -> tuple[int, int, int, int]:
        """Window-space (left, top, width, height) of a screenshot rectangle."""
        left, right = sorted((x0, x1))
        top, bottom = sorted((y0, y1))
        if right - left < 1 or bottom - top < 1:
            raise ValueError("The region needs a width and a height.")
        left, top = self.to_window(left, top)
        right = min(self.window_width, round(right / self.scale))
        bottom = min(self.window_height, round(bottom / self.scale))
        return left, top, right - left, bottom - top

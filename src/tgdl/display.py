"""Live progress, sized for a phone held upright."""

from types import TracebackType

from rich.console import Group, RenderableType
from rich.live import Live
from rich.progress_bar import ProgressBar
from rich.table import Table
from rich.text import Text

from .batch import Batch
from .engine import Engine
from .pool import Meter
from .ui import console, duration, size

MOST_ROWS = 3


class Display:
    """Shows how a batch is going, redrawn in place. Use as `with Display(...)`."""

    def __init__(self, engine: Engine, batch: Batch):
        self._engine = engine
        self._batch = batch
        self._meter = Meter(span=10)
        self._received = 0
        self._live = Live(self, console=console, refresh_per_second=4, transient=True)

    def __enter__(self) -> "Display":
        if console.is_terminal:
            self._live.start()
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        if console.is_terminal:
            self._live.stop()

    def __rich__(self) -> RenderableType:
        lines: list[RenderableType] = []
        for transfer in self._batch.active[:MOST_ROWS]:
            total = transfer.media.size or 1
            bar = Table.grid(expand=True, padding=(0, 1))
            bar.add_column(ratio=1)
            bar.add_column(justify="right", no_wrap=True)
            bar.add_row(
                ProgressBar(total=total, completed=transfer.done),
                f"{transfer.done / total:.0%} of {size(total)}",
            )
            lines += [Text(transfer.media.name, no_wrap=True, overflow="ellipsis"), bar]
        return Group(*lines, self._status())

    def _status(self) -> Text:
        received = self._batch.received
        self._meter.add(received - self._received)
        self._received = received

        pools = self._engine.pools
        if pause := max((pool.window.pause_left for pool in pools), default=0):
            return Text(f"Telegram asked for a pause: {duration(pause)}", style="yellow")
        if any(pool.offline for pool in pools):
            return Text("No connection. Waiting for the network…", style="yellow")
        parts = []
        if len(self._batch.files) > 1:
            finished = len(self._batch.saved) + self._batch.failed
            parts.append(f"{finished} of {len(self._batch.files)} done")
        if rate := self._meter.rate():
            parts += [f"{size(rate)}/s", f"{duration(self._batch.left / rate)} left"]
        return Text(" · ".join(parts) or "Connecting…", style="cyan")

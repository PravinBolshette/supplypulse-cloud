"""Small, file-versioned caches for the two historical reports on Model Validation."""
from threading import Lock

from supplypulse.ingestion.common import find_file

PORTWATCH = (
    ("portwatch", "Daily_Chokepoints_Data.csv"),
    ("portwatch", "Daily_Ports_Data.csv"),
    ("gscpi", "*.xls*"),
)
OLIST = tuple(("olist", f"olist_{name}_dataset.csv") for name in ("orders", "order_items", "sellers"))


def file_version(inputs):
    stamps = []
    for directory, pattern in inputs:
        try:
            path = find_file(directory, pattern)
            stat = path.stat()
        except FileNotFoundError:
            if directory == "gscpi":  # Optional historical context.
                stamps.append(None)
                continue
            return None
        stamps.append((str(path), stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns))
    return tuple(stamps)


class HistoricalReport:
    """One completed result per report per API worker. Never cache database fallbacks."""

    def __init__(self, inputs):
        self.inputs = inputs
        self.lock = Lock()
        self.entry = None

    def read(self, calculate, saved, preview=False):
        version = file_version(self.inputs)
        entry = self.entry
        if version and entry and entry[0] == version:
            return entry[1]
        if preview:
            return {**saved(), "refresh_pending": bool(version)}
        # A second browser may have requested the same calculation while we waited.
        with self.lock:
            version = file_version(self.inputs)
            if version and self.entry and self.entry[0] == version:
                return self.entry[1]
            try:
                result = calculate()
            except FileNotFoundError:
                return saved()
            if version and file_version(self.inputs) == version:
                self.entry = (version, result)
            return result


portwatch = HistoricalReport(PORTWATCH)
olist = HistoricalReport(OLIST)

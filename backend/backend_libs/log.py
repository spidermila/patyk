import re
from datetime import datetime
from datetime import timedelta

# Legacy CAPsMAN: `MAC@iface rejected, forbidden by access-list`. The wifi-qcom
# debug wording is unverified, so any "reject"/"access-list" text qualifies.
MAC_IFACE_RE = re.compile(
    r'([0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5})@([^\s,]+) (.*)',
)
REJECT_RE = re.compile(r'reject|access[- ]?list', re.IGNORECASE)
WINDOW_MINUTES = 60  # int: how far back a rejection is still a candidate
REJECTED_PREFIX_RE = re.compile(r'^rejected,?\s*', re.IGNORECASE)


class Entry:
    def __init__(self, timestamp: datetime, message: str) -> None:
        self.timestamp = timestamp
        self.message = message


class Log:
    def __init__(self, device: str) -> None:
        self.device = device
        self.entries: list[Entry] = []

    def add_entry(self, timestamp: datetime, message: str) -> None:
        self.entries.append(Entry(timestamp, message))

    def get_recent_entries(self, minutes_back: int) -> list[Entry] | None:
        cutoff_time = datetime.now() - timedelta(minutes=minutes_back)
        result = [
            entry for entry in self.entries if
            entry.timestamp > cutoff_time
        ]
        return result or None


class Logs:
    def __init__(self):
        self.logs: dict[str, Log] = {}

    def ingest(
        self,
        device: str,
        log_list: list[tuple[datetime, str]],
    ) -> None:
        log = Log(device)
        for line in log_list:
            log.add_entry(*line)
        self.logs[device] = log

    def get_candidate_data(self) -> list[dict]:
        results: list[dict] = []
        for log in self.logs.values():
            entries = log.get_recent_entries(WINDOW_MINUTES)
            if not entries:
                continue
            for entry in entries:
                parsed = MAC_IFACE_RE.search(entry.message)
                if parsed and REJECT_RE.search(parsed.group(3)):
                    results.append(
                        {
                            'mac': parsed.group(1).upper(),
                            'interface': parsed.group(2),
                            'detail': REJECTED_PREFIX_RE.sub(
                                '', parsed.group(3), count=1,
                            ),
                            'timestamp': entry.timestamp,
                            'device': log.device,
                        },
                    )
        return results

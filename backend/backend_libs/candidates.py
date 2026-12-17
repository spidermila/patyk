class Candidates:
    def __init__(self):
        self.candidates: list[dict] = []

    def rebuild(self, data: list[dict], exclude: set[str]) -> None:
        """Replace the list with the newest entry per MAC, minus excluded."""
        latest: dict[str, dict] = {}
        for item in data:
            mac = item['mac']
            if mac in exclude:
                continue
            old = latest.get(mac)
            if old is None or item['timestamp'] > old['timestamp']:
                latest[mac] = item
        self.candidates = [
            {
                'mac': c['mac'],
                'interface': c['interface'],
                'detail': c['detail'],
                'timestamp': c['timestamp'],
                'device': c['device'],
                'comment': '',
            } for c in latest.values()
        ]

    def get_candidates(self) -> list[dict]:
        return [
            {**c, 'timestamp': str(c['timestamp'])} for c in self.candidates
        ]

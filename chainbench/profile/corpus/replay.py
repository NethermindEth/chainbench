"""
Replays a corpus of JSON-RPC requests.

The corpus is a JSONL file with one full JSON-RPC request per line, passed with --corpus-path.
Requests are sent as-is and reported per method.
"""

from locust import constant_pacing, task

from chainbench.user import CorpusUser


class CorpusReplayProfile(CorpusUser):
    wait_time = constant_pacing(1)

    @task
    def replay_task(self) -> None:
        self.replay_random_request()

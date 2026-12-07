from locust.runners import WorkerRunner

from chainbench.test_data.corpus import CorpusTestData
from chainbench.user.jsonrpc import JrpcHttpUser
from chainbench.util.rng import RNG, RNGManager

JSON_HEADERS = {"Content-Type": "application/json", "accept": "application/json"}


class CorpusUser(JrpcHttpUser):
    """Replays raw JSON-RPC requests from a JSONL corpus given with --corpus-path.

    Requests are picked at random with a fixed seed per worker, so repeated runs send the same
    sequence and results from different targets can be compared.
    """

    abstract = True
    test_data: CorpusTestData = CorpusTestData()
    rng = RNGManager()
    seed = 42

    def _corpus_rng(self) -> RNG:
        runner = self.environment.runner
        worker_index = runner.worker_index if isinstance(runner, WorkerRunner) else 0
        return self.rng.get_rng(name=f"corpus-{worker_index}", seed=self.seed + worker_index)

    def make_corpus_call(self, name: str, body: bytes, path: str = "") -> None:
        with self.client.request(
            "POST",
            self.rpc_path + path,
            data=body,  # type: ignore[arg-type]
            headers=JSON_HEADERS,
            name=name,
            catch_response=True,
        ) as response:
            self.check_http_error(response)
            self.check_json_rpc_response(response, name=name)

    def replay_random_request(self) -> None:
        name, body = self.test_data.get_random_request(self._corpus_rng())
        self.make_corpus_call(name, body)

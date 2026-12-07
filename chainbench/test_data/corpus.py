import logging
import os
import re
import typing as t
from argparse import Namespace
from pathlib import Path

import orjson as json

from chainbench.test_data.blockchain import Block, BlockchainData, Size, TestData
from chainbench.util.rng import RNG

logger = logging.getLogger(__name__)

CHUNK_SIZE = 64 * 1024 * 1024
LABEL_PREFIX_SIZE = 1024
COMPRESSED_SUFFIXES = (".bz2", ".gz", ".xz", ".zst")

_METHOD_RE = re.compile(rb'"method"\s*:\s*"([^"]+)"')
_SELECTOR_RE = re.compile(rb'"(?:data|input)"\s*:\s*"(0x[0-9a-fA-F]{8})')


class CorpusData(BlockchainData[Block]):
    """Line index of a JSONL corpus of raw JSON-RPC requests.

    Only byte offsets and request labels are kept in memory; request bodies are read
    from disk when they are sent, so the corpus can be much larger than available RAM.
    """

    def __init__(self, path: str = "") -> None:
        super().__init__(Size("corpus", 0))
        self.path = path
        self.offsets: list[int] = []
        self.lengths: list[int] = []
        self.labels: list[str] = []
        self.label_ids: list[int] = []

    def __len__(self) -> int:
        return len(self.offsets)

    def stats(self) -> str:
        return f"requests = {len(self)}, labels = {len(self.labels)}"


def _label_for(prefix: bytes) -> str:
    method_match = _METHOD_RE.search(prefix)
    if method_match is None:
        return "corpus_request"
    method = method_match.group(1).decode("utf-8", errors="replace")
    selector_match = _SELECTOR_RE.search(prefix)
    if selector_match is None:
        return method
    return f"{method} {selector_match.group(1).decode('ascii').lower()}"


def build_corpus_index(path: Path) -> CorpusData:
    """Scan a JSONL file once and record where each non-empty line starts and ends."""
    data = CorpusData(str(path))
    label_index: dict[str, int] = {}
    file_size = path.stat().st_size

    with path.open("rb") as f:
        fd = f.fileno()
        line_start = 0
        position = 0
        while True:
            chunk = f.read(CHUNK_SIZE)
            if not chunk:
                break
            search_from = 0
            while True:
                newline = chunk.find(b"\n", search_from)
                if newline == -1:
                    break
                _add_line(data, label_index, fd, line_start, position + newline)
                line_start = position + newline + 1
                search_from = newline + 1
            position += len(chunk)
            print(f"Indexing corpus: {position * 100 // max(file_size, 1)}% ({len(data)} requests)", end="\r")
        _add_line(data, label_index, fd, line_start, position)
    print()
    return data


def _add_line(data: CorpusData, label_index: dict[str, int], fd: int, start: int, end: int) -> None:
    prefix = os.pread(fd, min(LABEL_PREFIX_SIZE, end - start), start) if end > start else b""
    if not prefix.strip():
        return
    label = _label_for(prefix)
    if label not in label_index:
        label_index[label] = len(data.labels)
        data.labels.append(label)
    data.offsets.append(start)
    data.lengths.append(end - start)
    data.label_ids.append(label_index[label])


class CorpusTestData(TestData[Block]):
    """Test data backed by a JSONL corpus of JSON-RPC requests instead of chain data.

    The master indexes the corpus once and sends the index to the workers. Workers run on
    the same machine, so they read request bodies straight from the same file.
    """

    def __init__(self) -> None:
        super().__init__()
        self._fd: int | None = None

    @property
    def data(self) -> CorpusData:
        return t.cast(CorpusData, super().data)

    def init_data(self, parsed_options: Namespace) -> None:
        corpus_path = getattr(parsed_options, "corpus_path", None)
        if not corpus_path:
            raise ValueError("The corpus profile needs --corpus-path pointing to a JSONL file of JSON-RPC requests")
        path = Path(corpus_path).expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(f"Corpus file not found: {path}")
        if path.suffix in COMPRESSED_SUFFIXES:
            raise ValueError(
                f"Corpus {path} is compressed. Requests are read at random offsets, so decompress it first"
            )
        print(f"Loading corpus from {path}")
        self._data = build_corpus_index(path)
        if len(self.data) == 0:
            raise ValueError(f"Corpus {path} has no requests")
        print(f"Corpus loaded: {self.data.stats()}")
        logger.info(f"Corpus loaded from {path}: {self.data.stats()}")

    def init_data_from_json(self, json_data: str) -> None:
        raw: dict[str, t.Any] = json.loads(json_data)
        data = CorpusData(raw["path"])
        data.offsets = raw["offsets"]
        data.lengths = raw["lengths"]
        data.labels = raw["labels"]
        data.label_ids = raw["label_ids"]
        self._data = data

    def _file_descriptor(self) -> int:
        if self._fd is None:
            self._fd = os.open(self.data.path, os.O_RDONLY)
        return self._fd

    def get_request(self, index: int) -> tuple[str, bytes]:
        data = self.data
        body = os.pread(self._file_descriptor(), data.lengths[index], data.offsets[index])
        return data.labels[data.label_ids[index]], body

    def get_random_request(self, rng: RNG) -> tuple[str, bytes]:
        return self.get_request(rng.random.randrange(len(self.data)))

    def close(self) -> None:
        super().close()
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None

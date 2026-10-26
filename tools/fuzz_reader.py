"""Feed `ReplyReader` random streams and count the streams where it gets the frames wrong.

Each stream mixes text lines, good frames from every id the arm uses (1 to 6 and FF), and stray FF bytes, then
is cut into random chunks. A stream is right when the reader yields, apart from text and checksum mismatches,
exactly the typed item for each of its frames, in order.

    uv run python tools/fuzz_reader.py --streams 20000 --seed 1
"""

import argparse
import random
from collections import Counter
from collections.abc import Sequence

from odd_nexarm.protocol import ChecksumMismatch, Frame, Inbound, ReplyReader, TextLine
from odd_nexarm.protocol.replies import classify  # noqa: TID251

IDS = (1, 2, 3, 4, 5, 6, 0xFF)
TEXT = b"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 :.,()[]-_"


def random_frame(rng: random.Random) -> bytes:
    address = rng.choice(IDS)
    if address == 0xFF:
        return Frame(address=address, code=rng.randrange(256), data=rng.randbytes(rng.randint(0, 30))).to_bytes()
    code = rng.choice((0, 0, 0, rng.randrange(256)))
    size = rng.choice((0, 2, 2, 2, rng.randint(0, 8)))
    return Frame(address=address, code=code, data=rng.randbytes(size)).to_bytes()


def random_stream(rng: random.Random) -> tuple[bytes, list[bytes]]:
    stream = b""
    frames: list[bytes] = []
    for _ in range(rng.randint(1, 12)):
        kind = rng.random()
        if kind < 0.6:
            frame = random_frame(rng)
            frames.append(frame)
            stream += frame
        elif kind < 0.85:
            stream += bytes(rng.choice(TEXT) for _ in range(rng.randint(0, 30))) + rng.choice((b"\n", b"\r\n", b""))
        else:
            stream += b"\xff" * rng.randint(1, 2)
    return stream, frames


def feed_in_chunks(stream: bytes, rng: random.Random) -> list[Inbound]:
    cuts = sorted(rng.sample(range(1, len(stream)), min(rng.randint(0, 5), max(len(stream) - 1, 0))))
    reader = ReplyReader()
    items: list[Inbound] = []
    for start, end in zip([0, *cuts], [*cuts, len(stream)], strict=True):
        items += reader.feed(stream[start:end])
    return items


def is_subsequence(short: Sequence[Inbound], long: Sequence[Inbound]) -> bool:
    rest = iter(long)
    return all(any(item == other for other in rest) for item in short)


def main() -> None:
    parser = argparse.ArgumentParser(description="Count the random streams that ReplyReader gets wrong.")
    parser.add_argument("--streams", type=int, default=20000)
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    rng = random.Random(args.seed)
    outcomes: Counter[str] = Counter()
    frame_count = 0
    for _ in range(args.streams):
        stream, frames = random_stream(rng)
        frame_count += len(frames)
        expected = [classify(Frame.from_bytes(frame)) for frame in frames]
        got = [item for item in feed_in_chunks(stream, rng) if not isinstance(item, TextLine | ChecksumMismatch)]
        if got == expected:
            outcomes["right"] += 1
        elif is_subsequence(got, expected):
            outcomes["wrong: a frame is missing"] += 1
        else:
            outcomes["wrong: a frame is replaced or added"] += 1
    print(f"{args.streams} streams, {frame_count} frames, seed {args.seed}")
    for outcome, count in sorted(outcomes.items()):
        print(f"  {outcome}: {count}")


if __name__ == "__main__":
    main()

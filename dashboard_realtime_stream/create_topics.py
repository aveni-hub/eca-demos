import argparse
import time

from config import required_topics

try:
    from kafka.admin import KafkaAdminClient, NewTopic
    from kafka.errors import TopicAlreadyExistsError
except ModuleNotFoundError as exc:
    raise SystemExit(
        "missing Python package 'kafka'. Install it in your active env with "
        "`pip install kafka-python` and retry."
    ) from exc


def wait_for_broker(bootstrap_server: str, timeout_s: float, poll_interval_s: float) -> None:
    deadline = time.monotonic() + timeout_s
    last_error = None

    while time.monotonic() < deadline:
        try:
            admin = KafkaAdminClient(bootstrap_servers=bootstrap_server)
            admin.close()
            return
        except Exception as exc:  # pragma: no cover - demo helper
            last_error = exc
            time.sleep(poll_interval_s)

    raise RuntimeError(
        f"Kafka broker {bootstrap_server} was not reachable within {timeout_s:.0f}s"
    ) from last_error


def ensure_topics(
    bootstrap_server: str,
    partitions: int,
    replication_factor: int,
) -> None:
    admin = KafkaAdminClient(bootstrap_servers=bootstrap_server)
    try:
        existing = set(admin.list_topics())
        for topic in required_topics():
            if topic in existing:
                print(f"topic already exists: {topic}")
                continue
            try:
                admin.create_topics(
                    new_topics=[
                        NewTopic(
                            name=topic,
                            num_partitions=partitions,
                            replication_factor=replication_factor,
                        )
                    ],
                    validate_only=False,
                )
                print(f"created topic: {topic}")
            except TopicAlreadyExistsError:
                print(f"topic already exists: {topic}")
    finally:
        admin.close()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Create the dashboard realtime demo Kafka topics."
    )
    parser.add_argument(
        "bootstrap_server",
        nargs="?",
        default="localhost:9092",
        help="Kafka bootstrap server, e.g. localhost:9092 or host:9092",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=60.0,
        help="Seconds to wait for the broker before failing.",
    )
    parser.add_argument(
        "--poll-interval",
        type=float,
        default=2.0,
        help="Seconds between broker readiness checks.",
    )
    parser.add_argument(
        "--partitions",
        type=int,
        default=3,
        help="Partition count for created topics.",
    )
    parser.add_argument(
        "--replication-factor",
        type=int,
        default=1,
        help="Replication factor for created topics.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    wait_for_broker(args.bootstrap_server, args.timeout, args.poll_interval)
    ensure_topics(
        args.bootstrap_server,
        partitions=args.partitions,
        replication_factor=args.replication_factor,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

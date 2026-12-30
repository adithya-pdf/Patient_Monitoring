"""Optional Kafka -> Pathway -> Postgres transport for the Streamlit replay."""
import json
import os
import time
from uuid import uuid4

import pandas as pd

from monitor import classify, score

TOPIC = "case_tracking_v2"
BATCH_SIZE = 512
DATABASE = os.getenv("DATABASE_URL")
BROKER = os.getenv("KAFKA_BROKER")


def connect():
    import psycopg

    return psycopg.connect(DATABASE, autocommit=True, connect_timeout=5)


def prepare(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS replay_batches (
            run_id text NOT NULL, seq integer NOT NULL, readings jsonb NOT NULL,
            PRIMARY KEY (run_id, seq)
        )
    """)


def ingest(frame):
    """Submit an isolated replay. Expose it only when every batch has arrived."""
    if not BROKER:
        return score(frame)

    from kafka import KafkaProducer

    run = uuid4().hex
    with connect() as db:
        prepare(db)
        producer = KafkaProducer(bootstrap_servers=BROKER, acks="all", max_block_ms=15000)
        futures = []
        try:
            for offset in range(0, len(frame), BATCH_SIZE):
                batch = frame.iloc[offset:offset + BATCH_SIZE][["time", "signal", "value"]]
                event = {"run_id": run, "seq": len(futures),
                         "payload": json.dumps(batch.values.tolist(), allow_nan=False)}
                futures.append(producer.send(TOPIC, key=run.encode(), value=json.dumps(event).encode()))
            for future in futures:
                future.get(timeout=30)
        finally:
            producer.close(timeout=5)
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            count = db.execute("SELECT count(*) FROM replay_batches WHERE run_id=%s", (run,)).fetchone()[0]
            if count == len(futures):
                rows = db.execute("SELECT readings FROM replay_batches WHERE run_id=%s ORDER BY seq",
                                  (run,)).fetchall()
                return pd.DataFrame([r for (batch,) in rows for r in batch],
                                    columns=["time", "signal", "value", "state"])
            time.sleep(0.25)
        raise TimeoutError("Incomplete replay. Check the Pathway worker.")


def run_worker():
    import pathway as pw

    class Batch(pw.Schema):
        run_id: str
        seq: int
        payload: str

    @pw.udf
    def flag(payload: str) -> str:
        rows = json.loads(payload)
        return json.dumps([[t, s, v, classify(s, v)] for t, s, v in rows], allow_nan=False)

    batches = pw.io.kafka.read(
        {"bootstrap.servers": BROKER, "group.id": "replay-worker-v2", "auto.offset.reset": "earliest"},
        topic=TOPIC, format="json", schema=Batch, autocommit_duration_ms=250,
    )
    scored = batches.select(batches.run_id, batches.seq, readings=flag(batches.payload))
    with connect() as db:
        prepare(db)

        def persist(key, row, time, is_addition):
            if is_addition:
                db.execute("""
                    INSERT INTO replay_batches(run_id, seq, readings) VALUES (%s, %s, %s::jsonb)
                    ON CONFLICT (run_id, seq) DO NOTHING
                """, (row["run_id"], row["seq"], row["readings"]))

        pw.io.subscribe(scored, on_change=persist)
        pw.run()


if __name__ == "__main__":
    run_worker()

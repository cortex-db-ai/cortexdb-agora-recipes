"""Load data/northstar_card.jsonl into the shared knowledge scope. Safe to run twice."""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env.local", override=True)

from cortexdb.v1 import V1Client  # noqa: E402

from settings import Settings  # noqa: E402


def load(path: Path) -> list:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [
        {
            "text": f"{row['title']}. {row['text']}",
            "role": "system",
            "labels": ["knowledge"],
            "idempotency_key": f"knowledge-{row['id']}",
        }
        for row in rows
    ]


def main() -> None:
    settings = Settings.from_env()
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "data" / "northstar_card.jsonl"
    items = load(path)
    client = V1Client(
        api_url=settings.cortex_url, actor=settings.cortex_actor, bearer=settings.cortex_token or None, timeout=60
    )
    for start in range(0, len(items), 500):
        client.experience_bulk(settings.knowledge_scope, items[start : start + 500], wait="indexed")
    print(f"{len(items)} items are searchable in {settings.knowledge_scope}")


if __name__ == "__main__":
    main()

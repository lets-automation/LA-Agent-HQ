"""Index the documents in the repo's `knowledge/` folder into the knowledge base.

Usage:
  docker compose exec api python /app/scripts/ingest_knowledge.py            # Docker (folder mounted at /app/knowledge)
  backend/.venv/Scripts/python scripts/ingest_knowledge.py [--dir knowledge]  # local

Files already indexed with the same name and size are skipped; changed files are re-indexed.
You can also upload documents on the Knowledge page.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, "/app/backend")

from app.db.session import sessionmaker  # noqa: E402
from app.models import KnowledgeDoc  # noqa: E402
from app.rag.store import KNOWLEDGE_EXTS, ingest_doc  # noqa: E402
from app.services import files as files_svc  # noqa: E402
from sqlalchemy import select  # noqa: E402


async def main(folder: Path) -> int:
    paths = sorted(p for p in folder.rglob("*") if p.is_file() and p.suffix.lower() in KNOWLEDGE_EXTS and not p.name.startswith("."))
    if not paths:
        print(f"No documents in {folder} (supported: {', '.join(sorted(KNOWLEDGE_EXTS))}).")
        return 0
    # The repo's knowledge/ folder belongs to the founder's own (primary) company, never a client company.
    from app.db import tenancy

    async with sessionmaker()() as db:
        primary = await tenancy.primary_id(db)
    if primary is None:
        print("No company yet: start the app once so it creates your company, then run this again.")
        return 1
    tenancy.set_company(primary)
    done = 0
    for path in paths:
        data = path.read_bytes()
        async with sessionmaker()() as db:
            existing = (await db.execute(select(KnowledgeDoc).where(KnowledgeDoc.filename == path.name))).scalars().first()
            if existing is not None and existing.size == len(data) and existing.status.value == "ready":
                print(f"= {path.name} (unchanged)")
                continue
            rel = files_svc.store(path.name, data, subdir="knowledge")
            if existing is None:
                existing = KnowledgeDoc(title=path.stem.replace("_", " ").replace("-", " "), filename=path.name,
                                        mime=files_svc.guess_mime(path.name, None), path=rel, size=len(data))  # fmt: skip
                db.add(existing)
            else:
                existing.path, existing.size = rel, len(data)
            await db.commit()
            doc_id = existing.id
        await ingest_doc(doc_id)
        async with sessionmaker()() as db:
            doc = await db.get(KnowledgeDoc, doc_id)
            assert doc is not None
            print(f"{'+' if doc.status.value == 'ready' else '!'} {path.name}: {doc.status.value}, {doc.chunk_count} chunks"
                  + (f" ({doc.error})" if doc.error else ""))  # fmt: skip
            done += doc.status.value == "ready"
    print(f"Indexed {done} document(s).")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    default = Path("/app/knowledge") if Path("/app/knowledge").exists() else ROOT / "knowledge"
    parser.add_argument("--dir", type=Path, default=default)
    sys.exit(asyncio.run(main(parser.parse_args().dir)))

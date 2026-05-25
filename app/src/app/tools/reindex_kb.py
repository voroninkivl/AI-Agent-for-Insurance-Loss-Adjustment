import asyncio

from src.app.db.base import init_db
from src.app.services.db_ops import load_all_knowledge_bases
from src.app.services.rag_ingestion import RagIngestionService


async def main() -> None:
    await init_db()
    knowledge_bases = await load_all_knowledge_bases()
    RagIngestionService().ingest_all(knowledge_bases)
    print(f"Reindexed {len(knowledge_bases)} knowledge base(s)")


if __name__ == "__main__":
    asyncio.run(main())

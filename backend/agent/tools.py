"""Read-only tools. Worker concurrency remains bounded even after an async timeout."""

import asyncio
from backend.services.workers import BoundedWorkers
from backend import config
from backend.services.errors import ServiceFailure

_executor = BoundedWorkers(2, 4, "retrieval")


async def call_knowledge(operation, runtime, *args):
    timeout = min(config.TOOL_TIMEOUT_SECONDS, runtime.remaining())
    try:
        return await asyncio.wait_for(operation(*args), timeout=timeout)
    except ServiceFailure:
        raise
    except TimeoutError as exc:
        runtime.event("retrieval_failure", error_type=type(exc).__name__)
        raise ServiceFailure("retrieval_timeout") from None
    except Exception as exc:
        runtime.event("retrieval_failure", error_type=type(exc).__name__)
        raise ServiceFailure("retrieval_error") from None


class KnowledgeTools:
    async def search_knowledge(self, query, filters):
        def search():
            from backend.rag.retriever import retrieve_evidence
            return retrieve_evidence(query, filters)
        return await _executor.run(search)

    async def get_document_context(self, chunk_id):
        def context():
            from backend.rag.retriever import document_context
            return document_context(chunk_id)
        return await _executor.run(context)

"""
context_assembler.py — merges all three context layers before every LLM call.

Three-layer architecture
------------------------
Layer 1  Business Profile   OrgContextManager.inject_into_prompt()
Layer 2  Schema + RAG       AnalyticsAgent (built-in schema summary + RAG)
Layer 3  User Profile       UserProfileManager.inject_into_prompt()

The assembler is called once per request, right before AnalyticsAgent is
instantiated, and returns the enriched system prompt that the agent receives
as system_prompt_override.

Usage
-----
    from context_assembler import assemble_context

    enriched = await assemble_context(
        base_prompt=config.system_prompt,
        org_id=org.id,
        user_id=user["id"],
        conn_str=conn_str,
    )
    agent = AnalyticsAgent(..., system_prompt_override=enriched)
"""

from __future__ import annotations

import logging
from typing import Optional

logger = logging.getLogger(__name__)


async def assemble_context(
    base_prompt: str,
    org_id: int,
    user_id: int,
    conn_str: str,
    schema_summary: Optional[str] = None,
) -> str:
    """
    Build the full enriched system prompt for one query.

    Parameters
    ----------
    base_prompt     : The agent's default system prompt (from config).
    org_id          : Organisation ID — drives Layer 1 lookup.
    user_id         : Requesting user ID — drives Layer 3 lookup.
    conn_str        : DB connection string (reserved for future Layer 2 hooks).
    schema_summary  : Pre-fetched schema summary (passed through unchanged).

    Returns
    -------
    Enriched system prompt string with all available context layers appended.
    """
    prompt = base_prompt

    # ── Layer 1: Business Profile ─────────────────────────────────────────────
    try:
        from org_context_manager import OrgContextManager
        ctx_manager = OrgContextManager(org_id)
        prompt = ctx_manager.inject_into_prompt(prompt)
    except Exception as exc:
        logger.warning("[Layer1] OrgContextManager failed (non-fatal): %s", exc)

    # ── Layer 1b: business glossary + saved segments ─────────────────────────
    try:
        from knowledge import definitions_block
        block = definitions_block(org_id)
        if block:
            prompt = prompt + "\n\n" + block
    except Exception as exc:
        logger.warning("[Layer1b] business definitions failed (non-fatal): %s", exc)

    # ── Layer 2 hook: AI-generated column descriptions ────────────────────────
    # (The agent already handles schema + RAG internally; this adds human/AI
    #  column descriptions that live in the DB.)
    try:
        from column_describer import get_descriptions_for_schema, build_descriptions_block
        col_descs = get_descriptions_for_schema(org_id)
        desc_block = build_descriptions_block(col_descs)
        if desc_block:
            prompt = prompt + "\n\n" + desc_block
    except Exception as exc:
        logger.warning("[Layer2] column_describer inject failed (non-fatal): %s", exc)

    # ── Layer 3: User Profile ─────────────────────────────────────────────────
    try:
        from user_profile_manager import UserProfileManager
        upm = UserProfileManager(user_id=user_id, org_id=org_id)
        prompt = upm.inject_into_prompt(prompt)
    except Exception as exc:
        logger.warning("[Layer3] UserProfileManager failed (non-fatal): %s", exc)

    return prompt


def record_query_feedback(
    user_id: int,
    org_id: int,
    query: str,
    sql: str = "",
    visualization: Optional[dict] = None,
    response: str = "",
) -> None:
    """
    Fire-and-forget: update Layer 3 after a successful query.
    Call this in a background task so it never delays the response.
    """
    try:
        from user_profile_manager import UserProfileManager
        upm = UserProfileManager(user_id=user_id, org_id=org_id)
        upm.record_query(
            query=query,
            sql=sql,
            visualization=visualization,
            response=response,
        )
    except Exception as exc:
        logger.warning("[Layer3] record_query_feedback failed (non-fatal): %s", exc)

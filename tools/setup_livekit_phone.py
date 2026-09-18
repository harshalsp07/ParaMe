"""Configure LiveKit Cloud Build free US local phone number + SIP dispatch rule."""

from __future__ import annotations

import json
import os
from typing import Any


def build_sip_dispatch_rule(
    *,
    trunk_id: str,
    agent_name: str = "parame-twin",
    persona_handle: str = "harshal",
    max_call_seconds: int | None = None,
) -> dict[str, Any]:
    cap = (
        int(max_call_seconds)
        if max_call_seconds is not None
        else int(os.environ.get("MAX_PHONE_CALL_SECONDS", "180") or "180")
    )
    clean_handle = persona_handle.strip().lower()
    return {
        "trunk_ids": [trunk_id.strip()],
        "rule": {
            "dispatchRuleIndividual": {
                "roomPrefix": f"sip_{clean_handle}_",
            }
        },
        "room_config": {
            "agents": [
                {
                    "agent_name": agent_name,
                    "metadata": json.dumps(
                        {
                            "persona_handle": clean_handle,
                            "max_phone_call_seconds": cap,
                            "telephony": True,
                        }
                    ),
                }
            ]
        },
        "metadata": {
            "persona_handle": clean_handle,
            "max_phone_call_seconds": cap,
        },
    }


if __name__ == "__main__":
    trunk = os.environ.get("LIVEKIT_SIP_TRUNK_ID", "REPLACE_TRUNK_ID")
    print(json.dumps(build_sip_dispatch_rule(trunk_id=trunk), indent=2))

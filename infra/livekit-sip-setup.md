# LiveKit Cloud Free US Phone Number & WhatsApp Voice Setup

1. Claim **1 free US local phone number** inside **LiveKit Cloud Build** (`Telephony -> Phone Numbers`).
2. Copy its Inbound SIP Trunk ID into `.env`:
   ```bash
   LIVEKIT_MODE=cloud
   LIVEKIT_SIP_TRUNK_ID=ST_your_trunk_id
   MAX_PHONE_CALL_SECONDS=180
   ```
3. Generate the dispatch rule JSON:
   ```bash
   python3 tools/setup_livekit_phone.py
   ```
   Rooms use prefix `sip_<handle>_`, which automatically selects `noise_cancellation.BVCTelephony()` inside `agent/acoustic_shield.py` when `LIVEKIT_MODE=cloud`.
4. **Quota protection:** `MAX_PHONE_CALL_SECONDS=180` caps public dial-in calls at 3 min to preserve the 1,000 agent min/mo LiveKit Build allowance.
5. **WhatsApp Voice connector:** Point Meta Cloud API WhatsApp Calling webhooks to `/webhooks/whatsapp` and bridge inbound audio to the same `parame-twin` LiveKit room prefix.

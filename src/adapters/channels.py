"""Mock channels: messages are recorded in channel_messages (shown in the mock console), never sent."""
from __future__ import annotations

from src.adapters.base import Channels
from src.adapters.pas import AdapterError
from src.core import store, timeutil

CHANNELS = ("app", "sms", "whatsapp", "email")


class MockChannels(Channels):
    def send(self, *, claim_id, to_name, to_mobile, channel, subject, body) -> dict:
        if channel not in CHANNELS:
            raise AdapterError(f"Channel must be one of {', '.join(CHANNELS)}")
        seq = store.next_sequence("channel_msg_seq")
        message = {
            "id": f"MSG-{seq:06d}", "claim_id": claim_id, "to_name": to_name, "to_mobile": to_mobile,
            "channel": channel, "subject": subject, "body": body, "status": "delivered",
            "sent_at": timeutil.now_iso(),
        }
        store.insert_rows("channel_messages", [message])
        return message

    def messages_for(self, claim_id: str) -> list[dict]:
        return store.find_rows("channel_messages", claim_id=claim_id)

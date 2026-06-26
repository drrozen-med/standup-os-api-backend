"""
TDD test: Mattermost REST client must use Bearer token auth header.

According to Mattermost API v4 docs, personal access tokens (including bot tokens)
must use the Authorization header with "Bearer" prefix, NOT "Bot" prefix.

Reference: https://docs.mattermost.com/rest-api/
"Include your personal access token in the Authorization header:
 Authorization: Bearer <your-access-token>"

This test will FAIL until the fix is applied (rest_client.py line 102).
"""

import pytest
from chat_backend.rest_client import MattermostRESTClient


class TestMattermostAuthHeader:
    """Test that MattermostRESTClient uses correct Bearer token auth."""

    def test_auth_header_uses_bearer_prefix(self):
        """
        FAILING TEST: The client currently uses 'Bot' prefix which causes 401 errors.
        After fix, this test should pass.

        Mattermost API v4 requires: Authorization: Bearer <token>
        NOT: Authorization: Bot <token>
        """
        client = MattermostRESTClient(
            base_url="https://chat.nursebridge.app", bot_token="test-bot-token-12345"
        )

        auth_header = client.client.headers.get("Authorization", "")

        assert auth_header.startswith("Bearer "), (
            f"Authorization header must use 'Bearer' prefix for Mattermost API v4. "
            f"Got: '{auth_header}'. "
            f"Expected format: 'Bearer <token>'. "
            f"See: https://docs.mattermost.com/rest-api/"
        )
        assert (
            "Bot " not in auth_header
        ), f"Authorization header must NOT use 'Bot' prefix. Got: '{auth_header}'"
